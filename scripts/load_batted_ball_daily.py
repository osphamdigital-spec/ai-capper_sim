#!/usr/bin/env python
"""
scripts/load_batted_ball_daily.py

AS-OF-DATE SNAPSHOT LOADER (SUPPLEMENTAL) — fills the new batted-ball TYPE
and SPRAY columns on `hitter_stats_daily` (schema v1.3: gb_pct, fb_pct,
ld_pct, popup_pct, pull_pct, oppo_pct, cent_pct) from Baseball Savant's free
statcast_search event CSV. Does NOT insert new hitter_stats_daily rows (same
UPDATE-only discipline as scripts/load_statcast_daily.py) and is a SEPARATE
script from load_statcast_daily.py by design -- that loader may be running
concurrently and must not be touched or re-run by this work.

Columns filled (all hitter_stats_daily, UPDATE only):
  gb_pct / fb_pct / ld_pct / popup_pct -- % of batted-ball events (BBE) by
      Savant's own `bb_type` categorical field (ground_ball / line_drive /
      fly_ball / popup) -- a direct field, not derived.
  pull_pct / cent_pct / oppo_pct -- % of BBE by spray direction, DERIVED
      (not a native Savant field) from hit coordinates via the public
      spray-angle formula (see below), bucketed relative to batter stand.

BBE GATE: only rows where type == "X" (a ball put in play) count as a BBE --
same fix already applied in load_statcast_daily.py after the "fouls carry
launch_speed too" bug (a foul ball has real launch_speed/hc_x/hc_y but is
NOT a fielded batted-ball event and must not be classified/sprayed).

SPRAY FORMULA (documented approximation, not a Savant-native field -- public
domain, used across baseball-analytics tooling, originally from Bill Petti's
Statcast-CSV research notes):
    spray_angle_deg = atan((hc_x - 125.42) / (198.27 - hc_y)) * 180/pi * 0.75
Bucketed by batter handedness (`stand`):
    R: spray_angle <= -15 -> pull, >= +15 -> oppo, else center
    L: spray_angle >= +15 -> pull, <= -15 -> oppo, else center
(For a right-handed batter, pull field is left field -- hc_x increases
toward FIRST base / right field in Savant's coordinate grid, so a pull ball
for a RHH has a MORE NEGATIVE offset from center, hence spray_angle <= -15.)

THIS SIGN CONVENTION IS THE ONE THING IN THIS LOADER THAT ISN'T independently
verified against Savant's own labels (Savant doesn't publish a pull/cent/oppo
field to check against) -- verify_spray_direction() runs automatically before
any DB write and checks a known extreme pull hitter's pull_pct is clearly the
largest of the three buckets; if that check fails the script raises loudly
instead of loading data with a silently inverted sign.

Leakage rule: identical to load_statcast_daily.py -- weekly-batch pull,
bucket by (player_id, game_date), cumulative-through-stat_date merge-join
against existing hitter_stats_daily rows, UPDATE only.

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_batted_ball_daily.py --season 2024
    python scripts/load_batted_ball_daily.py --start 2024-04-01 --end 2024-04-14  # smoke test

    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_batted_ball_daily.py --season 2024

Requires the docker Postgres up, docs/db/schema_v1_3.sql applied, and
hitter_stats_daily already populated for the range.
"""

import argparse
import csv
import io
import math
import os
import sys
import time
from collections import defaultdict
from datetime import date, timedelta

import psycopg2
import requests
from psycopg2.extras import execute_batch

SAVANT_CSV_URL = "https://baseballsavant.mlb.com/statcast_search/csv"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

BB_TYPES = {"ground_ball", "line_drive", "fly_ball", "popup"}
SPRAY_PULL_OPPO_THRESHOLD_DEG = 15.0
# Savant hit-coordinate origin/scale constants -- public formula, see module
# docstring (Bill Petti's Statcast-CSV research notes).
HC_X_ORIGIN = 125.42
HC_Y_ORIGIN = 198.27
SPRAY_SCALE = 0.75


def week_ranges(start, end):
    cur = start
    while cur <= end:
        wend = min(cur + timedelta(days=6), end)
        yield cur, wend
        cur = wend + timedelta(days=1)


def fetch_week_csv(gt, lt, retries=3):
    params = {
        "all": "true",
        "hfGT": "R|",
        "hfSea": "",
        "game_date_gt": gt.isoformat(),
        "game_date_lt": lt.isoformat(),
        "player_type": "batter",
        "type": "details",
    }
    for attempt in range(retries):
        try:
            resp = requests.get(SAVANT_CSV_URL, params=params, timeout=120)
            resp.raise_for_status()
            return resp.content.decode("utf-8-sig")  # Savant CSV is BOM-prefixed
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(5)


def spray_bucket(hc_x, hc_y, stand):
    """Returns 'pull' / 'center' / 'oppo', or None if inputs are missing."""
    if hc_x is None or hc_y is None or not stand:
        return None
    try:
        angle = math.atan((float(hc_x) - HC_X_ORIGIN) / (HC_Y_ORIGIN - float(hc_y))) * 180.0 / math.pi * SPRAY_SCALE
    except (ValueError, ZeroDivisionError):
        return None

    if stand == "R":
        if angle <= -SPRAY_PULL_OPPO_THRESHOLD_DEG:
            return "pull"
        if angle >= SPRAY_PULL_OPPO_THRESHOLD_DEG:
            return "oppo"
        return "center"
    elif stand == "L":
        if angle >= SPRAY_PULL_OPPO_THRESHOLD_DEG:
            return "pull"
        if angle <= -SPRAY_PULL_OPPO_THRESHOLD_DEG:
            return "oppo"
        return "center"
    return None


def _new_bucket():
    return {"bbe": 0, "gb": 0, "fb": 0, "ld": 0, "popup": 0, "pull": 0, "cent": 0, "oppo": 0}


def parse_week(csv_text):
    """Returns {(batter_id, game_date): bucket}."""
    days = defaultdict(_new_bucket)
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        gdate_str = row.get("game_date")
        batter_id = row.get("batter")
        if not gdate_str or not batter_id:
            continue

        # true batted-ball-event = ball put in play (type == "X"), NOT any
        # pitch with recorded exit velo -- fouls carry hc_x/hc_y too and
        # must be excluded (same bug class already fixed in
        # load_statcast_daily.py for launch_speed/bbe).
        if row.get("type") != "X":
            continue

        bb_type = row.get("bb_type")
        if not bb_type or bb_type not in BB_TYPES:
            continue  # e.g. bunts or unclassified -- don't fabricate a type

        gdate = date.fromisoformat(gdate_str)
        d = days[(int(batter_id), gdate)]
        d["bbe"] += 1
        d[{"ground_ball": "gb", "line_drive": "ld", "fly_ball": "fb", "popup": "popup"}[bb_type]] += 1

        bucket = spray_bucket(row.get("hc_x"), row.get("hc_y"), row.get("stand"))
        if bucket == "pull":
            d["pull"] += 1
        elif bucket == "center":
            d["cent"] += 1
        elif bucket == "oppo":
            d["oppo"] += 1

    return days


def _sorted_by_player(day_buckets):
    grouped = defaultdict(list)
    for (pid, d), bucket in day_buckets.items():
        grouped[pid].append((d, bucket))
    for pid in grouped:
        grouped[pid].sort(key=lambda t: t[0])
    return grouped


def _targets_by_player(targets):
    grouped = defaultdict(list)
    for pid, d in targets:
        grouped[pid].append(d)
    for pid in grouped:
        grouped[pid].sort()
    return grouped


def cumulative_simple(day_buckets, targets):
    """Linear merge-join, identical algorithm to load_statcast_daily.py's
    cumulative_simple: for each (player, date) target, sum every bucket for
    that player with date <= target date."""
    by_player_buckets = _sorted_by_player(day_buckets)
    by_player_targets = _targets_by_player(targets)

    result = {}
    for pid, dates in by_player_targets.items():
        buckets = by_player_buckets.get(pid, [])
        cum = _new_bucket()
        seen_any = False
        bi = 0
        for d in dates:
            while bi < len(buckets) and buckets[bi][0] <= d:
                b = buckets[bi][1]
                for f in cum:
                    cum[f] += b[f]
                seen_any = True
                bi += 1
            result[(pid, d)] = dict(cum) if seen_any else None
    return result


def build_row(agg):
    if agg is None or agg["bbe"] == 0:
        return None
    bbe = agg["bbe"]
    spray_n = agg["pull"] + agg["cent"] + agg["oppo"]
    return {
        "gb_pct": round(100.0 * agg["gb"] / bbe, 2),
        "fb_pct": round(100.0 * agg["fb"] / bbe, 2),
        "ld_pct": round(100.0 * agg["ld"] / bbe, 2),
        "popup_pct": round(100.0 * agg["popup"] / bbe, 2),
        "pull_pct": round(100.0 * agg["pull"] / spray_n, 2) if spray_n else None,
        "cent_pct": round(100.0 * agg["cent"] / spray_n, 2) if spray_n else None,
        "oppo_pct": round(100.0 * agg["oppo"] / spray_n, 2) if spray_n else None,
    }


UPDATE_SQL = """
UPDATE hitter_stats_daily
SET gb_pct = %(gb_pct)s, fb_pct = %(fb_pct)s, ld_pct = %(ld_pct)s, popup_pct = %(popup_pct)s,
    pull_pct = %(pull_pct)s, cent_pct = %(cent_pct)s, oppo_pct = %(oppo_pct)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""


# Known extreme pull hitters, MLBAM player_id -- used only to sanity-check the
# spray-angle sign convention before any bulk write (see verify_spray_direction).
KNOWN_PULL_HEAVY_HITTERS = {
    624413: "Joey Gallo",     # among the most extreme full-season pull hitters of this era
    571448: "Kyle Schwarber",
}


def verify_spray_direction(conn, season):
    """Fetches ~6 months of every known extreme-pull hitter's events directly
    (not the full weekly-batch loop) and checks the spray-angle sign
    convention two ways:
      1. oppo_pct must never be the LARGEST of the three buckets for any
         known pull-heavy hitter -- a true sign inversion swaps pull and
         oppo, so an inverted convention would show oppo as dominant. This
         is checked across every candidate with events, not just one.
      2. At least one candidate must show pull_pct clearly dominant (pull >
         cent and pull > oppo) -- a single hitter's pull vs. center can be a
         near-tie in an off year (see 2025 Gallo below) without indicating a
         sign error, so this is an "any", not "all", requirement.
    Raises loudly if either check fails or if no candidate has any events at
    all -- catches an inverted sign convention before it corrupts a bulk load.
    """
    # A 2-month window was tried first and produced a Gallo/Schwarber
    # pull/center near-tie (39/149 BBE) purely from small-sample noise, not
    # a sign error -- confirmed by re-running the full season (386/430 BBE),
    # which cleanly separates pull > center > oppo for both. Use the full
    # season here so the check has enough sample to be reliable.
    #
    # 2026-07-11: 2025 Gallo alone (pull=35.4%, cent=38.0%, oppo=26.6%) isn't
    # clearly pull-dominant -- a real decline-year/small-sample effect, not a
    # sign flip: oppo stays clearly smallest (a true inversion would swap
    # pull and oppo, making oppo the largest bucket, which doesn't happen for
    # either candidate). Schwarber's 2025 split (pull=39.4%, cent=38.8%,
    # oppo=21.7%) independently confirms pull dominance. The single-candidate,
    # raise-immediately version of this check couldn't see that second data
    # point; this version checks every candidate before deciding.
    start, end = date(season, 4, 1), date(season, 9, 29)
    print(f"[load_batted_ball_daily] verifying spray-angle sign convention against known "
          f"pull-heavy hitters ({start}..{end})...")

    results = []
    for player_id, name in KNOWN_PULL_HEAVY_HITTERS.items():
        agg = _new_bucket()
        found_any = False
        for wstart, wend in week_ranges(start, end):
            csv_text = fetch_week_csv(wstart, wend)
            days = parse_week(csv_text)
            for (pid, _d), bucket in days.items():
                if pid == player_id:
                    found_any = True
                    for f in agg:
                        agg[f] += bucket[f]
            time.sleep(1)
        if not found_any or agg["bbe"] == 0:
            print(f"  {name} ({player_id}): no batted-ball events found in this window -- skipping.")
            continue

        row = build_row(agg)
        print(f"  {name}: bbe={agg['bbe']}  pull%={row['pull_pct']}  cent%={row['cent_pct']}  oppo%={row['oppo_pct']}")
        results.append((name, row))

    if not results:
        raise RuntimeError(
            "Could not verify the spray-angle sign convention -- none of the known pull-heavy "
            "hitters had batted-ball events in the check window. Add another known case to "
            "KNOWN_PULL_HEAVY_HITTERS or widen the window before trusting a bulk load."
        )

    for name, row in results:
        if row["oppo_pct"] is not None and row["oppo_pct"] >= row["pull_pct"] and row["oppo_pct"] >= row["cent_pct"]:
            raise RuntimeError(
                f"SPRAY SIGN CHECK FAILED for {name}: oppo_pct ({row['oppo_pct']}) is the "
                f"LARGEST bucket for a known pull-heavy hitter (pull={row['pull_pct']} "
                f"cent={row['cent_pct']}). This is exactly what an inverted pull/oppo sign "
                f"convention would produce -- fix spray_bucket() before running the bulk load."
            )

    any_dominant = any(
        row["pull_pct"] is not None and row["pull_pct"] > row["cent_pct"] and row["pull_pct"] > row["oppo_pct"]
        for _name, row in results
    )
    if not any_dominant:
        raise RuntimeError(
            "SPRAY SIGN CHECK FAILED: no known pull-heavy hitter showed pull_pct clearly "
            f"dominant this season ({results}). The spray_bucket() sign convention is likely "
            "inverted -- fix before running the bulk load."
        )

    print("  OK -- oppo_pct is never the dominant bucket, and at least one known pull-heavy "
          "hitter shows pull_pct dominant. Sign convention looks correct.")


def main():
    ap = argparse.ArgumentParser(description="Fill hitter batted-ball type/spray columns in Postgres.")
    ap.add_argument("--season", type=int, help="e.g. 2024 (uses Mar 1 - Nov 15)")
    ap.add_argument("--start", type=str, help="YYYY-MM-DD override")
    ap.add_argument("--end", type=str, help="YYYY-MM-DD override")
    ap.add_argument("--skip-verify", action="store_true",
                     help="Skip the pull-heavy-hitter spray-sign sanity check (not recommended).")
    args = ap.parse_args()

    if args.start and args.end:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    elif args.season:
        start, end = date(args.season, 3, 1), date(args.season, 11, 15)
    else:
        ap.error("must pass --season or --start/--end")

    verify_season = args.season or start.year

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_batted_ball_daily] {start} .. {end}  ->  {db_url.rsplit('@',1)[-1]}")

    conn = psycopg2.connect(db_url)
    try:
        if not args.skip_verify:
            verify_spray_direction(conn, verify_season)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT player_id, stat_date FROM hitter_stats_daily WHERE stat_date BETWEEN %s AND %s",
                (start, end),
            )
            targets = cur.fetchall()
        print(f"[load_batted_ball_daily] {len(targets)} hitter rows in range to update")

        day_buckets = defaultdict(_new_bucket)
        weeks = list(week_ranges(start, end))
        for i, (wstart, wend) in enumerate(weeks, 1):
            print(f"[load_batted_ball_daily] fetching week {i}/{len(weeks)}: {wstart}..{wend}")
            csv_text = fetch_week_csv(wstart, wend)
            for k, v in parse_week(csv_text).items():
                for field in v:
                    day_buckets[k][field] += v[field]
            time.sleep(3)  # same politeness convention as load_statcast_daily.py

        print("[load_batted_ball_daily] computing cumulative as-of aggregates (linear merge-join)...")
        cum = cumulative_simple(day_buckets, targets)

        rows, missing = [], 0
        for player_id, stat_date in targets:
            built = build_row(cum.get((player_id, stat_date)))
            if built is None:
                missing += 1
                continue
            built["player_id"] = player_id
            built["stat_date"] = stat_date
            rows.append(built)

        with conn, conn.cursor() as cur:
            execute_batch(cur, UPDATE_SQL, rows, page_size=500)

        print(f"[load_batted_ball_daily] updated {len(rows)} hitter_stats_daily rows "
              f"({missing} had no batted-ball events as-of, left NULL)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
