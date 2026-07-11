#!/usr/bin/env python
"""
scripts/load_park_roof.py

BACKTEST LOADER — fills `games.roof` (open/closed/dome) for every already-
loaded game, from the free MLB Stats API live-feed weather block. No auth,
no paid feed.

ROOF -- fully implemented, verified against a live pull across a fixed dome
(Tropicana Field / a Korea-series dome game), multiple retractable-roof
parks in both states (Rangers' Globe Life Field closed on a cool April day;
Diamondbacks' Chase Field closed; Blue Jays' Rogers Centre closed), and
several plain open-air parks:

  GET /api/v1.1/game/{gamePk}/feed/live  ->  gameData.weather.condition

  condition == "Dome"          -> roof = "dome"
  condition == "Roof Closed"   -> roof = "closed"
  condition == "Roof Open"     -> roof = "open"
  any other text (a real weather description, e.g. "Sunny", "Cloudy",
    "Partly Cloudy") -> roof = "open"  -- a retractable park reports actual
    weather instead of a literal "Roof Open" string when the roof is open,
    confirmed by observing several open-roof retractable-park games return
    ordinary weather text, never "Roof Open" itself, in this era of data.
  condition missing/empty -> roof left NULL, never guessed.

PARK FACTORS (park_factor_runs / park_factor_hr) -- NOT populated by this
script. docs/INPUT_CONTRACT.md requires a STATIC prior-season or fixed
multi-year table (never current-season, even inside a multi-year blend).
The only park-factor source already in this repo (data/mlb/park_factors_all.txt,
consumed by scripts/fetch_park_factors.py) is a rolling "2025-2026" window
used for the LIVE pipeline -- applying it to a 2024 game would include
2025/2026 data that hadn't happened yet, an unambiguous leak; applying it to
a 2025 game leaks the second half of 2026 too. Every free, non-JS-rendered
source checked (Baseball-Reference, ESPN, Baseball Savant's park-factor
leaderboard) either 403'd or is a client-side-rendered page with no
reachable static/CSV export found in this session. Rather than fabricate
numbers or leak current-season data, park_factor_runs/park_factor_hr are
left NULL here -- this is a known, reported gap (see the loader's final
summary line), not a silent omission. Revisit once a genuine prior-season
static table is available (a fixed file, or owner-supplied).

Idempotent: plain UPDATE keyed on game_id, safe to re-run.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_park_roof.py --season 2024
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_park_roof.py --season 2024

Requires the docker Postgres up and `games` already loaded for the season
(scripts/load_games.py). Needs each game's MLB gamePk -- re-derived from the
schedule the same way scripts/load_bullpen_usage.py / load_lineups.py do,
since `games` doesn't store it.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).parent))
from load_games import TEAM_ABBR  # noqa: E402

MLB_API_BASE = "https://statsapi.mlb.com/api/v1"
MLB_API_V11_BASE = "https://statsapi.mlb.com/api/v1.1"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

CONDITION_TO_ROOF = {
    "dome": "dome",
    "roof closed": "closed",
    "roof open": "open",
}


def get_json(url, retries=3):
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.URLError:
            if attempt == retries - 1:
                raise
            time.sleep(2)


def fetch_schedule_games(season):
    start, end = f"{season}-03-01", f"{season}-11-15"
    data = get_json(f"{MLB_API_BASE}/schedule?sportId=1&startDate={start}&endDate={end}")
    out = []
    for day in data.get("dates", []):
        for g in day.get("games", []):
            if g.get("gameType") != "R":
                continue
            if g.get("status", {}).get("detailedState") != "Final":
                continue
            away_id = g["teams"]["away"]["team"]["id"]
            home_id = g["teams"]["home"]["team"]["id"]
            away = TEAM_ABBR.get(away_id)
            home = TEAM_ABBR.get(home_id)
            if not away or not home:
                continue
            slate = g["officialDate"]
            dh_flag = g.get("gameNumber", 1) if g.get("doubleHeader", "N") != "N" else 0
            gid = f"{slate}-{away}-{home}"
            if dh_flag == 2:
                gid = f"{gid}-G2"
            out.append({"game_id": gid, "game_pk": g["gamePk"]})
    return out


def roof_for_game(game_pk):
    """Returns 'open' / 'closed' / 'dome' / None (never fabricated)."""
    try:
        data = get_json(f"{MLB_API_V11_BASE}/game/{game_pk}/feed/live")
    except urllib.error.URLError:
        return None
    condition = (data.get("gameData", {}).get("weather", {}) or {}).get("condition")
    if not condition:
        return None
    mapped = CONDITION_TO_ROOF.get(condition.strip().lower())
    return mapped if mapped else "open"  # any real weather description -> roof open


ROOF_UPDATE = """
UPDATE games SET roof = %(roof)s WHERE game_id = %(game_id)s;
"""


def main():
    ap = argparse.ArgumentParser(description="Load per-game roof state (open/closed/dome) into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()
    season = args.season

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_park_roof] season {season}  ->  {db_url.rsplit('@',1)[-1]}")

    sched_games = fetch_schedule_games(season)
    print(f"[load_park_roof] {len(sched_games)} final regular-season games on schedule")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT game_id FROM games WHERE extract(year from slate_date) = %s AND is_final",
                (season,),
            )
            db_game_ids = {row[0] for row in cur.fetchall()}
        relevant = [g for g in sched_games if g["game_id"] in db_game_ids]
        print(f"[load_park_roof] {len(relevant)} games matched against `games` table")

        rows, missing = [], 0
        for i, g in enumerate(relevant, 1):
            roof = roof_for_game(g["game_pk"])
            if roof is None:
                missing += 1
            else:
                rows.append({"game_id": g["game_id"], "roof": roof})
            if i % 200 == 0:
                print(f"[load_park_roof] {i}/{len(relevant)} game feeds fetched")

        with conn, conn.cursor() as cur:
            execute_batch(cur, ROOF_UPDATE, rows, page_size=500)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT roof, count(*) FROM games WHERE extract(year from slate_date) = %s "
                "GROUP BY roof ORDER BY roof",
                (season,),
            )
            breakdown = cur.fetchall()
        print(f"[load_park_roof] done. {season} roof breakdown: {breakdown}")
        if missing:
            print(f"[load_park_roof] {missing} game(s) had no weather.condition in the feed -- left NULL.")
        print("[load_park_roof] park_factor_runs/park_factor_hr NOT touched by this script "
              "-- see module docstring (no verified free static prior-season source found).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
