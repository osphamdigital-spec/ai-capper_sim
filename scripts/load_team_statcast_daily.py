#!/usr/bin/env python
"""
scripts/load_team_statcast_daily.py

LOADER 4 of 4 (schema_v1_4.sql backfill) -- fills `team_statcast_daily`, one
row per (team, stat_date, side): side='bat' is that team's OFFENSE batted-
ball profile as-of stat_date; side='pitch' is that team's PITCHING/fielding-
AGAINST profile as-of stat_date. Both cumulative THROUGH stat_date, same
leakage convention as every other *_daily table in this schema.

Reuses the SAME Baseball Savant statcast_search event-CSV approach as
scripts/load_statcast_daily.py (weekly batched pulls, `requests`, BOM-safe
`utf-8-sig` decode), aggregated by TEAM instead of by player:
  - batting team for a pitch event = home_team if inning_topbot == 'Bot'
    else away_team (Savant's own per-pitch home_team/away_team + inning_topbot
    columns -- the team at bat that half-inning).
  - pitching team = the other side of that same pair.
  - Team abbreviations are normalised through canon_abbr (reused from
    scripts/build_backtest_dataset.py, not re-implemented) so Savant's own
    abbreviation quirks (ARI/AZ, OAK/ATH, ...) match games.home_team/away_team.

BATTED-BALL GATE (the bbe fix already in load_statcast_daily.py, reused
unchanged here): a true batted-ball event is `type == "X"` (ball put in
play), NOT any pitch with a recorded launch_speed -- fouls also carry
launch_speed and must be excluded, or foul-heavy teams would show an inflated
BBE count and skewed barrel_pct/hardhit_pct.

COLUMNS:
  barrel_pct    -- Savant's own launch_speed_angle == 6 flag, over BBE
  hardhit_pct   -- launch_speed >= 95, over BBE
  avg_exit_velo -- mean launch_speed, over BBE
  gb_pct/fb_pct/ld_pct/popup_pct -- Savant's own categorical `bb_type` field
    (ground_ball / fly_ball / line_drive / popup), over BBE -- same direct
    categorical source as scripts/load_batted_ball_daily.py's hitter-level
    gb_pct/fb_pct/ld_pct/popup_pct columns (schema_v1_3.sql), just aggregated
    to the team level instead of per-batter.

TARGETS: unlike the player-level *_stats_daily tables (which pre-exist from
the Stats-API loaders and this repo only UPDATEs), there is no pre-existing
team-level daily table -- targets are every (team, slate_date) pair where
that team actually played, per the `games` table (games.home_team ∪
games.away_team, restricted to is_final games so the cumulative line only
ever includes completed games). One row is written per team per date it
played -- exactly the same "one row per entity per date it has activity"
granularity as hitter_stats_daily / pitcher_stats_daily.

Leakage: cumulative-through-date. Pulls happen in whole-week batches (politer
than per-team-per-day), bucket every pitch by (team, game_date, side), then
for each (team, target_date) target from `games`, sum every bucket with
game_date <= target_date -- exact same linear merge-join pattern as
scripts/load_statcast_daily.py's cumulative_simple(), reused conceptually
(re-implemented here for the team/side key shape, not imported, since the
bucket dict shapes differ).

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_team_statcast_daily.py --season 2024
    python scripts/load_team_statcast_daily.py --start 2024-06-01 --end 2024-06-07  # smoke test

    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_team_statcast_daily.py --season 2024

Requires: docs/db/schema_v1_4.sql applied, scripts/load_games.py already run
for the target range (targets come from `games`).
"""

import argparse
import csv
import io
import os
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import psycopg2
import requests
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).parent))
from build_backtest_dataset import canon_abbr  # reused, not re-implemented

SAVANT_CSV_URL = "https://baseballsavant.mlb.com/statcast_search/csv"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"
BB_TYPES = {"ground_ball", "fly_ball", "line_drive", "popup"}


def week_ranges(start, end):
    cur = start
    while cur <= end:
        wend = min(cur + timedelta(days=6), end)
        yield cur, wend
        cur = wend + timedelta(days=1)


def fetch_week_csv(gt, lt, retries=3):
    params = {
        "all": "true", "hfGT": "R|", "hfSea": "",
        "game_date_gt": gt.isoformat(), "game_date_lt": lt.isoformat(),
        "player_type": "batter", "type": "details",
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


def _new_bucket():
    return {"bbe": 0, "barrels": 0, "hh": 0, "ev_sum": 0.0, "gb": 0, "fb": 0, "ld": 0, "popup": 0}


def parse_week(csv_text):
    """Returns {(team, game_date, side): bucket}, side in {'bat', 'pitch'}."""
    day_buckets = defaultdict(_new_bucket)
    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        gdate_str = row.get("game_date")
        if not gdate_str:
            continue

        launch_speed = row.get("launch_speed")
        is_bbe = row.get("type") == "X" and bool(launch_speed)  # exclude fouls -- see module docstring
        if not is_bbe:
            continue

        home_team = row.get("home_team")
        away_team = row.get("away_team")
        topbot = row.get("inning_topbot")
        if not (home_team and away_team and topbot):
            continue

        bat_team = canon_abbr(away_team if topbot == "Top" else home_team)
        pitch_team = canon_abbr(home_team if topbot == "Top" else away_team)
        gdate = date.fromisoformat(gdate_str)

        ev = float(launch_speed)
        is_barrel = row.get("launch_speed_angle") == "6"
        is_hh = ev >= 95
        bb_type = row.get("bb_type")

        for team, side in ((bat_team, "bat"), (pitch_team, "pitch")):
            b = day_buckets[(team, gdate, side)]
            b["bbe"] += 1
            b["ev_sum"] += ev
            if is_barrel:
                b["barrels"] += 1
            if is_hh:
                b["hh"] += 1
            if bb_type == "ground_ball":
                b["gb"] += 1
            elif bb_type == "fly_ball":
                b["fb"] += 1
            elif bb_type == "line_drive":
                b["ld"] += 1
            elif bb_type == "popup":
                b["popup"] += 1

    return day_buckets


def cumulative_for_targets(day_buckets, targets):
    """targets: iterable of (team, side, date). Linear merge-join per (team,
    side), same pattern as load_statcast_daily.cumulative_simple."""
    by_key_buckets = defaultdict(list)
    for (team, d, side), b in day_buckets.items():
        by_key_buckets[(team, side)].append((d, b))
    for k in by_key_buckets:
        by_key_buckets[k].sort(key=lambda t: t[0])

    by_key_targets = defaultdict(list)
    for team, side, d in targets:
        by_key_targets[(team, side)].append(d)
    for k in by_key_targets:
        by_key_targets[k].sort()

    result = {}
    for key, dates in by_key_targets.items():
        buckets = by_key_buckets.get(key, [])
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
            result[(key[0], key[1], d)] = dict(cum) if seen_any else None
    return result


def build_row(team, stat_date, side, agg):
    if agg is None or agg["bbe"] == 0:
        return None
    bbe = agg["bbe"]
    return {
        "team": team, "stat_date": stat_date, "side": side,
        "barrel_pct": round(100.0 * agg["barrels"] / bbe, 2),
        "hardhit_pct": round(100.0 * agg["hh"] / bbe, 2),
        "avg_exit_velo": round(agg["ev_sum"] / bbe, 2),
        "gb_pct": round(100.0 * agg["gb"] / bbe, 2),
        "fb_pct": round(100.0 * agg["fb"] / bbe, 2),
        "ld_pct": round(100.0 * agg["ld"] / bbe, 2),
        "popup_pct": round(100.0 * agg["popup"] / bbe, 2),
    }


UPSERT = """
INSERT INTO team_statcast_daily (
    team, stat_date, side, barrel_pct, hardhit_pct, avg_exit_velo,
    gb_pct, fb_pct, ld_pct, popup_pct
) VALUES (
    %(team)s, %(stat_date)s, %(side)s, %(barrel_pct)s, %(hardhit_pct)s, %(avg_exit_velo)s,
    %(gb_pct)s, %(fb_pct)s, %(ld_pct)s, %(popup_pct)s
)
ON CONFLICT (team, stat_date, side) DO UPDATE SET
    barrel_pct = EXCLUDED.barrel_pct, hardhit_pct = EXCLUDED.hardhit_pct,
    avg_exit_velo = EXCLUDED.avg_exit_velo, gb_pct = EXCLUDED.gb_pct,
    fb_pct = EXCLUDED.fb_pct, ld_pct = EXCLUDED.ld_pct, popup_pct = EXCLUDED.popup_pct;
"""


def main():
    ap = argparse.ArgumentParser(description="Fill team_statcast_daily in Postgres.")
    ap.add_argument("--season", type=int, help="e.g. 2024 (uses Mar 1 - Nov 15)")
    ap.add_argument("--start", help="YYYY-MM-DD (with --end)")
    ap.add_argument("--end", help="YYYY-MM-DD (with --start)")
    args = ap.parse_args()

    if args.start and args.end:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    elif args.season:
        start, end = date(args.season, 3, 1), date(args.season, 11, 15)
    else:
        ap.error("must pass --season or --start/--end")

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_team_statcast_daily] {start}..{end}  ->  {db_url.rsplit('@', 1)[-1]}")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT home_team, away_team, slate_date FROM games "
                "WHERE is_final AND slate_date BETWEEN %s AND %s",
                (start, end),
            )
            games = cur.fetchall()
        targets = set()
        for home, away, d in games:
            targets.add((home, "bat", d)); targets.add((home, "pitch", d))
            targets.add((away, "bat", d)); targets.add((away, "pitch", d))
        print(f"[load_team_statcast_daily] {len(games)} final games -> {len(targets)} (team, side, date) targets")

        day_buckets = defaultdict(_new_bucket)
        weeks = list(week_ranges(start, end))
        for i, (wstart, wend) in enumerate(weeks, 1):
            print(f"[load_team_statcast_daily] fetching week {i}/{len(weeks)}: {wstart}..{wend}")
            csv_text = fetch_week_csv(wstart, wend)
            wk = parse_week(csv_text)
            for k, v in wk.items():
                for field in v:
                    day_buckets[k][field] += v[field]
            time.sleep(3)  # politer than per-team-per-day, matches load_statcast_daily.py's per-week pacing

        print("[load_team_statcast_daily] computing cumulative as-of aggregates (linear merge-join)...")
        cum = cumulative_for_targets(day_buckets, targets)

        rows = []
        for team, side, d in targets:
            row = build_row(team, d, side, cum.get((team, side, d)))
            if row:
                rows.append(row)

        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, rows, page_size=500)
        print(f"[load_team_statcast_daily] upserted {len(rows)}/{len(targets)} rows "
              f"({len(targets) - len(rows)} targets had zero BBE as-of that date, skipped)")

        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM team_statcast_daily;")
            (total,) = cur.fetchone()
        print(f"[load_team_statcast_daily] team_statcast_daily table now: {total} rows")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    exit(main())
