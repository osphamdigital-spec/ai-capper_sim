#!/usr/bin/env python
"""
scripts/load_bullpen_usage.py

AS-OF-DATE SNAPSHOT LOADER — populates `bullpen_usage` from the free MLB Stats
API. No auth, no paid feed. This is the last of the backtest loaders; games,
pitcher_stats_daily and hitter_stats_daily already exist.

Leakage rule (docs/INPUT_CONTRACT.md): every row is stamped for a game whose
stats_through_date = slate_date - 1. Only relief appearances strictly BEFORE
the game's slate_date are counted — same cutoff `games.stats_through_date`
already encodes, so filtering on `date <= stats_through_date` is correct
even across a doubleheader (both games share one slate_date/cutoff, so game 1
of a same-day doubleheader never leaks into game 2's bullpen numbers).

Per (game_id, team):
  bullpen_ip_last_3d / bullpen_ip_last_7d : trailing-calendar-day relief IP
      (relievers = every pitcher in that boxscore appearance who was NOT the
      starter -- boxscore team.pitchers[0] is always the starter, same
      convention as scripts/fetch_bullpen.py's parse_relievers_from_boxscore).
  pen_era / pen_fip : the team's CUMULATIVE season-to-date relief aggregate
      through stats_through_date. FIP uses the standard formula plus the same
      static FIP_CONSTANT already established in fetch_bullpen.py (a real
      per-season league constant needs a full-league aggregate we don't
      compute here -- documented approximation, not fabricated data).
  available : False only when we have no schedule/boxscore data for that team
      at all this season (never fabricated); a legitimate zero trailing IP
      (early season) is still `available: true`.

Source calls (same MLB Stats API used by every other loader):
  Schedule : GET /api/v1/schedule?sportId=1&startDate=..&endDate=..&hydrate=venue
  Boxscore : GET /api/v1/game/{gamePk}/boxscore

Idempotent: ON CONFLICT (game_id, team) DO UPDATE, so re-running a past range
never duplicates rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_bullpen_usage.py --season 2024
    # custom DB target (default is the local docker Postgres):
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_bullpen_usage.py --season 2024

Requires the docker Postgres to be up (docker compose up -d) and `games` for
that season already loaded (scripts/load_games.py).
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).parent))
from load_games import TEAM_ABBR                                    # noqa: E402
from load_pitcher_stats_daily import innings_to_outs, outs_to_innings  # noqa: E402

MLB_API_BASE = "https://statsapi.mlb.com/api/v1"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

# Same static approximation already used in scripts/fetch_bullpen.py -- a real
# per-season league FIP constant needs a full-league aggregate we don't
# compute here.
FIP_CONSTANT = 3.10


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
    """One ranged schedule call. Yields dicts with gamePk, date, away/home
    abbr and game_id (built the exact same way as load_games.py so it joins
    cleanly against the `games` table already populated by that loader)."""
    start, end = f"{season}-03-01", f"{season}-11-15"
    data = get_json(
        f"{MLB_API_BASE}/schedule?sportId=1&startDate={start}&endDate={end}"
    )
    out = []
    for day in data.get("dates", []):
        for g in day.get("games", []):
            if g.get("gameType") != "R":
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
            if g.get("status", {}).get("detailedState") != "Final":
                continue  # no boxscore to derive relief usage from
            out.append({
                "game_id": gid,
                "game_pk": g["gamePk"],
                "date": date.fromisoformat(slate),
                "away": away,
                "home": home,
            })
    return out


def _relief_line_from_side(team_data):
    """Sum outs/er/hr/bb/so for every non-starting pitcher in one side's
    boxscore block (team.pitchers[0] is always the starter)."""
    pitcher_ids = team_data.get("pitchers", [])
    players = team_data.get("players", {})
    outs = er = hr = bb = so = 0
    for i, pid in enumerate(pitcher_ids):
        if i == 0:
            continue  # index 0 is always the starter
        player = players.get(f"ID{pid}", {})
        pitching = (player.get("stats") or {}).get("pitching") or {}
        outs += innings_to_outs(pitching.get("inningsPitched", "0.0"))
        er += pitching.get("earnedRuns", 0) or 0
        hr += pitching.get("homeRuns", 0) or 0
        bb += pitching.get("baseOnBalls", 0) or 0
        so += pitching.get("strikeOuts", 0) or 0
    return {"outs": outs, "er": er, "hr": hr, "bb": bb, "so": so}


def relief_lines_from_boxscore(game_pk):
    """One boxscore fetch -> relief line for both sides. Returns
    {"away": {...}, "home": {...}} or None on fetch failure."""
    try:
        data = get_json(f"{MLB_API_BASE}/game/{game_pk}/boxscore")
    except urllib.error.URLError:
        return None
    teams = data.get("teams", {})
    return {
        "away": _relief_line_from_side(teams.get("away", {})),
        "home": _relief_line_from_side(teams.get("home", {})),
    }


UPSERT = """
INSERT INTO bullpen_usage (
    game_id, team, bullpen_ip_last_3d, bullpen_ip_last_7d, pen_era, pen_fip, available
) VALUES (
    %(game_id)s, %(team)s, %(bullpen_ip_last_3d)s, %(bullpen_ip_last_7d)s,
    %(pen_era)s, %(pen_fip)s, %(available)s
)
ON CONFLICT (game_id, team) DO UPDATE SET
    bullpen_ip_last_3d = EXCLUDED.bullpen_ip_last_3d,
    bullpen_ip_last_7d = EXCLUDED.bullpen_ip_last_7d,
    pen_era             = EXCLUDED.pen_era,
    pen_fip              = EXCLUDED.pen_fip,
    available            = EXCLUDED.available;
"""


def main():
    ap = argparse.ArgumentParser(description="Load MLB bullpen as-of-date usage into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()
    season = args.season

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_bullpen_usage] season {season}  ->  {db_url.rsplit('@',1)[-1]}")

    sched_games = fetch_schedule_games(season)
    print(f"[load_bullpen_usage] {len(sched_games)} final regular-season games on schedule")

    # ── Step 1: per-game relief line for every (gamePk, side), keyed by team ──
    team_games = {}  # team_abbr -> list of {"date": date, "outs","er","hr","bb","so"}
    failed_teams = set()
    for i, g in enumerate(sched_games, 1):
        lines = relief_lines_from_boxscore(g["game_pk"])
        if lines is None:
            failed_teams.add(g["away"])
            failed_teams.add(g["home"])
        else:
            for side, team in (("away", g["away"]), ("home", g["home"])):
                line = lines[side]
                line["date"] = g["date"]
                team_games.setdefault(team, []).append(line)
        if i % 200 == 0:
            print(f"[load_bullpen_usage] {i}/{len(sched_games)} boxscores fetched")

    for team in team_games:
        team_games[team].sort(key=lambda r: r["date"])

    # ── Step 2: build one row per (game, team) against games already in DB ──
    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT game_id, slate_date, stats_through_date, home_team, away_team "
                "FROM games WHERE extract(year from slate_date) = %s AND is_final",
                (season,),
            )
            db_games = cur.fetchall()
        print(f"[load_bullpen_usage] {len(db_games)} games in DB for {season}")

        rows = []
        for game_id, slate_date, stats_through_date, home_team, away_team in db_games:
            for team in (home_team, away_team):
                history = team_games.get(team, [])
                cutoff = stats_through_date  # date, inclusive
                since3 = slate_date - timedelta(days=3)
                since7 = slate_date - timedelta(days=7)

                cum = [r for r in history if r["date"] <= cutoff]
                trail3 = [r for r in cum if r["date"] >= since3]
                trail7 = [r for r in cum if r["date"] >= since7]

                cum_outs = sum(r["outs"] for r in cum)
                cum_er = sum(r["er"] for r in cum)
                cum_hr = sum(r["hr"] for r in cum)
                cum_bb = sum(r["bb"] for r in cum)
                cum_so = sum(r["so"] for r in cum)

                pen_era = round(cum_er * 27 / cum_outs, 2) if cum_outs else None
                pen_fip = (
                    round((13 * cum_hr + 3 * cum_bb - 2 * cum_so) / (cum_outs / 3.0) + FIP_CONSTANT, 2)
                    if cum_outs else None
                )

                rows.append({
                    "game_id": game_id,
                    "team": team,
                    "bullpen_ip_last_3d": outs_to_innings(sum(r["outs"] for r in trail3)),
                    "bullpen_ip_last_7d": outs_to_innings(sum(r["outs"] for r in trail7)),
                    "pen_era": pen_era,
                    "pen_fip": pen_fip,
                    "available": team not in failed_teams and team in team_games,
                })

        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, rows, page_size=500)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM bullpen_usage bu JOIN games g ON g.game_id = bu.game_id "
                "WHERE extract(year from g.slate_date) = %s",
                (season,),
            )
            (total,) = cur.fetchone()
        print(f"[load_bullpen_usage] done. bullpen_usage rows for {season}: {total}")
        if failed_teams:
            print(f"[load_bullpen_usage] {len(failed_teams)} team(s) had a fetch failure "
                  f"somewhere this season: {sorted(failed_teams)}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
