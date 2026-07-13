#!/usr/bin/env python
"""
scripts/refresh_daily_stats.py

PHASE D — pipeline-resident daily stats updater (four-layer v2 re-authoring).

Orchestrates the EXISTING loaders (does not rewrite any of them) to bring the
backtest DB current for a small trailing window of now-finalized games. Every
loader it calls is already idempotent (ON CONFLICT DO UPDATE / DO NOTHING), so
re-running this on an overlapping window never duplicates rows -- it's safe to
run daily or ad hoc.

Two loader shapes exist among the reused scripts:
  - date-ranged (--start/--end): load_games.py, load_team_statcast_daily.py,
    load_batted_ball_daily.py, load_weather.py -- called with the exact window.
  - season-only (--season): load_pitcher_stats_daily.py, load_hitter_stats_daily.py,
    load_bullpen_usage.py, load_game_starters.py, load_batter_appearances.py --
    these always pull the whole season internally (existing design, not
    rewritten here); idempotent upserts make re-running them for the whole
    season safe, if slower than a true incremental fetch.

Leakage: this script only ever refreshes PAST, now-final games -- the same
as-of-date stat rows every other loader already writes (stat_date = the date
of that game log). It does not touch or need `stats_through_date` logic
itself; that cutoff is enforced at feature-build time (scripts/feature_engine.py),
not at load time.

Timezone: default window is computed in US Eastern (canonical slate date, see
CLAUDE.md), via scripts/tz_util.ET.

Usage:
    python scripts/refresh_daily_stats.py --dry-run
    python scripts/refresh_daily_stats.py --start 2026-07-10 --end 2026-07-11 --dry-run
    python scripts/refresh_daily_stats.py --start 2026-07-10 --end 2026-07-11
"""

import argparse
import datetime
import os
import subprocess
import sys
from pathlib import Path

import psycopg2

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

from tz_util import ET  # noqa: E402

DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

# Tables touched, keyed to how their loader is invoked.
DATE_RANGED_LOADERS = [
    ("load_games.py", ["--start", "{start}", "--end", "{end}"], "games"),
    ("load_team_statcast_daily.py", ["--start", "{start}", "--end", "{end}"], "team_statcast_daily"),
    ("load_batted_ball_daily.py", ["--start", "{start}", "--end", "{end}"], "hitter_stats_daily (batted-ball cols)"),
    ("load_weather.py", ["--start", "{start}", "--end", "{end}"], "games (weather cols)"),
]
SEASON_LOADERS = [
    ("load_pitcher_stats_daily.py", ["--season", "{season}"], "pitcher_stats_daily"),
    ("load_hitter_stats_daily.py", ["--season", "{season}"], "hitter_stats_daily"),
    ("load_bullpen_usage.py", ["--season", "{season}"], "bullpen_usage"),
    ("load_game_starters.py", ["--season", "{season}"], "game_starters"),
    ("load_batter_appearances.py", ["--season", "{season}"], "batter_appearances"),
]

ROW_COUNT_QUERIES = {
    "games": "SELECT count(*) FROM games WHERE slate_date BETWEEN %s AND %s",
    "team_statcast_daily": "SELECT count(*) FROM team_statcast_daily WHERE stat_date BETWEEN %s AND %s",
    "hitter_stats_daily (batted-ball cols)":
        "SELECT count(*) FROM hitter_stats_daily WHERE stat_date BETWEEN %s AND %s AND gb_pct IS NOT NULL",
    "games (weather cols)":
        "SELECT count(*) FROM games WHERE slate_date BETWEEN %s AND %s AND temp_f IS NOT NULL",
    "pitcher_stats_daily": "SELECT count(*) FROM pitcher_stats_daily WHERE stat_date BETWEEN %s AND %s",
    "hitter_stats_daily": "SELECT count(*) FROM hitter_stats_daily WHERE stat_date BETWEEN %s AND %s",
    "bullpen_usage":
        "SELECT count(*) FROM bullpen_usage bu JOIN games g ON g.game_id = bu.game_id "
        "WHERE g.slate_date BETWEEN %s AND %s",
    "game_starters":
        "SELECT count(*) FROM game_starters gs JOIN games g ON g.game_id = gs.game_id "
        "WHERE g.slate_date BETWEEN %s AND %s",
    "batter_appearances":
        "SELECT count(*) FROM batter_appearances ba JOIN games g ON g.game_id = ba.game_id "
        "WHERE g.slate_date BETWEEN %s AND %s",
}


def today_et() -> datetime.date:
    return datetime.datetime.now(ET).date()


def _connect():
    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    return psycopg2.connect(db_url)


def table_counts(start: str, end: str) -> dict:
    conn = _connect()
    out = {}
    try:
        with conn.cursor() as cur:
            for table, q in ROW_COUNT_QUERIES.items():
                cur.execute(q, (start, end))
                out[table] = cur.fetchone()[0]
    finally:
        conn.close()
    return out


def final_game_summary(start: str, end: str) -> list:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT slate_date, count(*), count(*) FILTER (WHERE is_final) "
                "FROM games WHERE slate_date BETWEEN %s AND %s GROUP BY slate_date ORDER BY slate_date",
                (start, end),
            )
            return cur.fetchall()
    finally:
        conn.close()


def run_loader(script: str, args: list, start: str, end: str, season: int) -> int:
    resolved = [a.format(start=start, end=end, season=season) for a in args]
    cmd = [sys.executable, str(SCRIPTS_DIR / script)] + resolved
    print(f"  $ {' '.join(cmd)}")
    # Force the same DATABASE_URL into every loader subprocess -- some loaders'
    # own hardcoded DEFAULT_DB constants have drifted from the real docker
    # password (e.g. load_games.py still has an old "capper_local" default;
    # every other loader uses "something_local"). Explicit env wins over any
    # individual script's stale default without touching that script's code.
    env = dict(os.environ)
    env.setdefault("DATABASE_URL", DEFAULT_DB)
    result = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env)
    return result.returncode


def main():
    ap = argparse.ArgumentParser(description="Refresh daily backtest stat tables for a trailing window.")
    ap.add_argument("--start", default=None, help="YYYY-MM-DD (ET); default = 2 days ago")
    ap.add_argument("--end", default=None, help="YYYY-MM-DD (ET); default = 1 day ago")
    ap.add_argument("--dry-run", action="store_true", help="show what would be touched, write nothing")
    args = ap.parse_args()

    today = today_et()
    end = args.end or (today - datetime.timedelta(days=1)).isoformat()
    start = args.start or (datetime.date.fromisoformat(end) - datetime.timedelta(days=1)).isoformat()
    season = datetime.date.fromisoformat(end).year

    print(f"[refresh_daily_stats] window: {start} .. {end}  (ET today = {today}, season = {season})")
    print()

    print("Game finality in window (before refresh):")
    for slate_date, total, final in final_game_summary(start, end):
        print(f"  {slate_date}: {final}/{total} final")
    print()

    before = table_counts(start, end)
    print("Row counts touched by this window (before refresh):")
    for table, n in before.items():
        print(f"  {table:45s} {n}")
    print()

    all_loaders = DATE_RANGED_LOADERS + SEASON_LOADERS
    print("Loaders that will run:")
    for script, argspec, table in all_loaders:
        resolved = [a.format(start=start, end=end, season=season) for a in argspec]
        print(f"  {script:32s} {' '.join(resolved):30s} -> {table}")
    print()

    if args.dry_run:
        print("[DRY RUN] no loaders executed, no rows written.")
        return

    print("Running loaders...")
    failures = []
    for script, argspec, table in all_loaders:
        print(f"\n--- {script} ---")
        rc = run_loader(script, argspec, start, end, season)
        if rc != 0:
            failures.append(script)
            print(f"  [WARN] {script} exited {rc} -- continuing with remaining loaders")

    print()
    after = table_counts(start, end)
    print("Row counts touched by this window (after refresh):")
    for table, n_after in after.items():
        n_before = before[table]
        delta = n_after - n_before
        print(f"  {table:45s} {n_before} -> {n_after}  ({'+' if delta >= 0 else ''}{delta})")

    if failures:
        print(f"\n[refresh_daily_stats] {len(failures)} loader(s) failed: {failures}")
        sys.exit(1)
    print("\n[refresh_daily_stats] done.")


if __name__ == "__main__":
    main()
