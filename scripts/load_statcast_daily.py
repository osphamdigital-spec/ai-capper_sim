#!/usr/bin/env python
"""
scripts/load_statcast_daily.py

AS-OF-DATE SNAPSHOT LOADER (SUPPLEMENTAL) — fills the Statcast columns in the
already-populated `hitter_stats_daily` / `pitcher_stats_daily` tables using
Baseball Savant's free statcast_search CSV endpoint. Does NOT insert rows and
does NOT load raw per-pitch data into `pitch_data` (that is a separate, larger
pull for later) -- it pulls per-pitch CSV transiently, aggregates in memory,
and discards the raw rows.

Columns filled:
  hitter_stats_daily : xwoba, barrel_pct, hardhit_pct
  pitcher_stats_daily: velocity (avg fastball release speed), csw_pct

Deliberately NOT filled here (see docs/INPUT_CONTRACT.md / user decision
2026-07-09): sprint_speed -- Savant's sprint speed is a season-cumulative
leaderboard metric with no as-of-date reconstruction path from statcast_search;
left NULL rather than stamping a season value backward across earlier dates.

Leakage rule: same as every other loader in this repo -- a row stamped
stat_date holds the CUMULATIVE season line THROUGH that date only. We pull
Savant's per-pitch CSV in weekly batches (politer than per-player-per-day),
bucket every pitch/batted-ball event by (player_id, game_date), then for each
EXISTING (player_id, stat_date) row already in the DB (created by the
Stats-API loaders) we compute the cumulative Statcast aggregate using only
events with game_date <= stat_date and UPDATE that row. We never INSERT a new
(player_id, stat_date) row here -- if a Statcast event has no matching
Stats-API row for that date, it is logged and skipped, not invented.

Source: https://baseballsavant.mlb.com/statcast_search/csv (type=details,
one row per pitch). Barrel flag: Savant's own `launch_speed_angle == 6`.
Hard-hit: launch_speed >= 95. xwOBA: PA-weighted mean of
`estimated_woba_using_speedangle` over rows where `woba_denom` = 1 (Savant's
own PA-ending-event denominator, not raw batted-ball count). Fastball velo:
mean `release_speed` over pitch_type in (FF, SI, FT, FA). CSW%: pitches whose
`description` is a called/swinging strike, over all pitches.

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_statcast_daily.py --season 2024
    python scripts/load_statcast_daily.py --start 2024-04-01 --end 2024-04-07  # smoke test

    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_statcast_daily.py --season 2024

Requires the docker Postgres to be up and hitter_stats_daily/pitcher_stats_daily
already populated for the range (scripts/load_hitter_stats_daily.py /
load_pitcher_stats_daily.py).
"""

import argparse
import csv
import io
import os
import time
from collections import defaultdict
from datetime import date, timedelta

import psycopg2
import requests
from psycopg2.extras import execute_batch

SAVANT_CSV_URL = "https://baseballsavant.mlb.com/statcast_search/csv"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"
FASTBALL_TYPES = {"FF", "SI", "FT", "FA"}
STRIKE_DESCRIPTIONS = {"called_strike", "swinging_strike", "swinging_strike_blocked"}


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


def parse_week(csv_text):
    """Returns two dicts of day-buckets:
    hitter_days[(batter_id, game_date)] -> {"woba_sum":..,"woba_n":..,"barrels":..,"hh":..,"bbe":..}
    pitcher_days[(pitcher_id, game_date)] -> {"velo_sum":..,"velo_n":..,"strikes":..,"pitches":..}
    """
    hitter_days = defaultdict(lambda: {"woba_sum": 0.0, "woba_n": 0, "barrels": 0, "hh": 0, "bbe": 0})
    pitcher_days = defaultdict(lambda: {"velo_sum": 0.0, "velo_n": 0, "strikes": 0, "pitches": 0})

    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        gdate_str = row.get("game_date")
        if not gdate_str:
            continue
        gdate = date.fromisoformat(gdate_str)

        batter_id = row.get("batter")
        pitcher_id = row.get("pitcher")

        # --- pitcher side: every pitch counts toward velo / csw ---
        if pitcher_id:
            pid = int(pitcher_id)
            pd = pitcher_days[(pid, gdate)]
            pd["pitches"] += 1
            if row.get("description") in STRIKE_DESCRIPTIONS:
                pd["strikes"] += 1
            if row.get("pitch_type") in FASTBALL_TYPES and row.get("release_speed"):
                pd["velo_sum"] += float(row["release_speed"])
                pd["velo_n"] += 1

        # --- hitter side: only PA-ending events count toward xwoba/barrel/hardhit ---
        if batter_id and row.get("woba_denom") == "1":
            bid = int(batter_id)
            hd = hitter_days[(bid, gdate)]
            hd["woba_n"] += 1
            xwoba = row.get("estimated_woba_using_speedangle")
            if xwoba:
                hd["woba_sum"] += float(xwoba)
            launch_speed = row.get("launch_speed")
            if launch_speed:
                hd["bbe"] += 1
                if float(launch_speed) >= 95:
                    hd["hh"] += 1
                if row.get("launch_speed_angle") == "6":
                    hd["barrels"] += 1

    return hitter_days, pitcher_days


def cumulative_as_of(day_buckets, player_id, as_of_date):
    """Sum every day-bucket for player_id with date <= as_of_date."""
    keys = [k for k in day_buckets if k[0] == player_id and k[1] <= as_of_date]
    return keys


def build_hitter_row(day_buckets, player_id, as_of_date):
    keys = cumulative_as_of(day_buckets, player_id, as_of_date)
    if not keys:
        return None
    woba_sum = woba_n = barrels = hh = bbe = 0
    for k in keys:
        d = day_buckets[k]
        woba_sum += d["woba_sum"]
        woba_n += d["woba_n"]
        barrels += d["barrels"]
        hh += d["hh"]
        bbe += d["bbe"]
    xwoba = round(woba_sum / woba_n, 3) if woba_n else None
    barrel_pct = round(100.0 * barrels / bbe, 2) if bbe else None
    hardhit_pct = round(100.0 * hh / bbe, 2) if bbe else None
    return xwoba, barrel_pct, hardhit_pct


def build_pitcher_row(day_buckets, player_id, as_of_date):
    keys = cumulative_as_of(day_buckets, player_id, as_of_date)
    if not keys:
        return None
    velo_sum = velo_n = strikes = pitches = 0
    for k in keys:
        d = day_buckets[k]
        velo_sum += d["velo_sum"]
        velo_n += d["velo_n"]
        strikes += d["strikes"]
        pitches += d["pitches"]
    velocity = round(velo_sum / velo_n, 2) if velo_n else None
    csw_pct = round(100.0 * strikes / pitches, 2) if pitches else None
    return velocity, csw_pct


HITTER_UPDATE = """
UPDATE hitter_stats_daily
SET xwoba = %(xwoba)s, barrel_pct = %(barrel_pct)s, hardhit_pct = %(hardhit_pct)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""

PITCHER_UPDATE = """
UPDATE pitcher_stats_daily
SET velocity = %(velocity)s, csw_pct = %(csw_pct)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""


def main():
    ap = argparse.ArgumentParser(description="Fill Statcast columns in hitter/pitcher_stats_daily.")
    ap.add_argument("--season", type=int, help="e.g. 2024 (uses Mar 1 - Nov 15)")
    ap.add_argument("--start", type=str, help="YYYY-MM-DD override")
    ap.add_argument("--end", type=str, help="YYYY-MM-DD override")
    args = ap.parse_args()

    if args.start and args.end:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    elif args.season:
        start, end = date(args.season, 3, 1), date(args.season, 11, 15)
    else:
        ap.error("must pass --season or --start/--end")

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_statcast_daily] {start} .. {end}  ->  {db_url.rsplit('@',1)[-1]}")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT player_id, stat_date FROM hitter_stats_daily "
                "WHERE stat_date BETWEEN %s AND %s",
                (start, end),
            )
            hitter_targets = cur.fetchall()
            cur.execute(
                "SELECT player_id, stat_date FROM pitcher_stats_daily "
                "WHERE stat_date BETWEEN %s AND %s",
                (start, end),
            )
            pitcher_targets = cur.fetchall()
        print(f"[load_statcast_daily] {len(hitter_targets)} hitter rows, "
              f"{len(pitcher_targets)} pitcher rows in range to update")

        hitter_days = defaultdict(lambda: {"woba_sum": 0.0, "woba_n": 0, "barrels": 0, "hh": 0, "bbe": 0})
        pitcher_days = defaultdict(lambda: {"velo_sum": 0.0, "velo_n": 0, "strikes": 0, "pitches": 0})

        weeks = list(week_ranges(start, end))
        for i, (wstart, wend) in enumerate(weeks, 1):
            print(f"[load_statcast_daily] fetching week {i}/{len(weeks)}: {wstart}..{wend}")
            csv_text = fetch_week_csv(wstart, wend)
            hd, pd_ = parse_week(csv_text)
            for k, v in hd.items():
                for field in v:
                    hitter_days[k][field] += v[field]
            for k, v in pd_.items():
                for field in v:
                    pitcher_days[k][field] += v[field]
            time.sleep(3)  # politer than the Stats API -- rate-limit per week, not per player

        h_rows, h_missing = [], 0
        for player_id, stat_date in hitter_targets:
            built = build_hitter_row(hitter_days, player_id, stat_date)
            if built is None:
                h_missing += 1
                continue
            xwoba, barrel_pct, hardhit_pct = built
            h_rows.append({
                "player_id": player_id, "stat_date": stat_date,
                "xwoba": xwoba, "barrel_pct": barrel_pct, "hardhit_pct": hardhit_pct,
            })

        p_rows, p_missing = [], 0
        for player_id, stat_date in pitcher_targets:
            built = build_pitcher_row(pitcher_days, player_id, stat_date)
            if built is None:
                p_missing += 1
                continue
            velocity, csw_pct = built
            p_rows.append({
                "player_id": player_id, "stat_date": stat_date,
                "velocity": velocity, "csw_pct": csw_pct,
            })

        with conn, conn.cursor() as cur:
            execute_batch(cur, HITTER_UPDATE, h_rows, page_size=500)
            execute_batch(cur, PITCHER_UPDATE, p_rows, page_size=500)

        print(f"[load_statcast_daily] updated {len(h_rows)} hitter rows "
              f"({h_missing} had no Statcast events as-of, left NULL)")
        print(f"[load_statcast_daily] updated {len(p_rows)} pitcher rows "
              f"({p_missing} had no Statcast events as-of, left NULL)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
