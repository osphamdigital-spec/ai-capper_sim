#!/usr/bin/env python
"""
scripts/load_lineups.py

BACKTEST LOADER — populates the `lineups` table (currently empty) from the
free MLB Stats API boxscore. No auth, no paid feed.

What this is NOT: docs/db/schema_v1.sql's own comment on `lineups` says
historical PICK-TIME lineup timing (what was posted hours before first
pitch) is the PAID-GAP -- box-score order is captured after the game, not
at pick time. This loader deliberately does NOT pretend otherwise: every
row's `captured_at` is left NULL (never fabricated as some plausible
pre-game timestamp), and the batting order loaded here is the AS-PLAYED
order, a fine as-of proxy for backtest feature-building but explicitly not
the same thing as a pick-time confirmed lineup.

Source: GET /api/v1/game/{gamePk}/boxscore
  Each team's `players` dict carries a `battingOrder` string per player who
  batted, e.g. "100" = starting lineup slot 1, "200" = slot 2, ...,
  "601" = first in-game substitute in slot 6. The STARTING lineup is exactly
  the entries whose battingOrder is a multiple of 100 (int(bo) % 100 == 0),
  sorted by int(bo) // 100 -- verified against a live boxscore (schema
  documented here, not guessed): slots always run 1-9 for a DH-era game.
  `position` stored is the box score's final-game position field for that
  player (MLB's own summary field, not necessarily their exact position at
  the top of the 1st -- a defensive substitution mid-game means this can
  drift from "true" first-pitch position; documented approximation, not
  fabricated).

Only final (is_final) games are loaded (mirrors the same guard added to
load_bullpen_usage.py after the 2026-07-09 incident -- never write rows for
unplayed games).

Also upserts any missing `players` identity rows the lineup references, but
never clobbers an existing bat_hand/pitch_hand with NULL (COALESCE against
the current value) -- those seasons' players are typically already
populated by load_pitcher_stats_daily.py / load_hitter_stats_daily.py, which
DO have real hand data; this loader only ever adds a name/team/position
fallback for anyone missing entirely.

Idempotent: ON CONFLICT (game_id, team, batting_order) DO UPDATE.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_lineups.py --season 2024
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_lineups.py --season 2024

Requires the docker Postgres up and `games` already loaded for the season
(scripts/load_games.py).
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
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"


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
    """Same game_id construction as load_games.py / load_bullpen_usage.py so
    this joins cleanly against the already-populated `games` table."""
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
            out.append({"game_id": gid, "game_pk": g["gamePk"], "away": away, "home": home})
    return out


def starting_lineup_from_boxscore(game_pk, side):
    """Returns list of (batting_order 1-9, player_id, name, position) for
    `side` ("away"/"home")'s STARTING lineup, or None on fetch failure."""
    try:
        data = get_json(f"{MLB_API_BASE}/game/{game_pk}/boxscore")
    except urllib.error.URLError:
        return None

    players = data.get("teams", {}).get(side, {}).get("players", {})
    starters = []
    for p in players.values():
        bo = p.get("battingOrder")
        if not bo:
            continue
        bo_int = int(bo)
        if bo_int % 100 != 0:
            continue  # a mid-game substitute, not the starter
        slot = bo_int // 100
        person = p.get("person", {})
        starters.append({
            "batting_order": slot,
            "player_id": person.get("id"),
            "name": person.get("fullName"),
            "position": (p.get("position") or {}).get("abbreviation"),
        })
    starters.sort(key=lambda r: r["batting_order"])
    return starters


PLAYER_UPSERT = """
INSERT INTO players (player_id, name, team, position, bat_hand, pitch_hand)
VALUES (%(player_id)s, %(name)s, %(team)s, %(position)s, NULL, NULL)
ON CONFLICT (player_id) DO UPDATE SET
    name       = EXCLUDED.name,
    team       = COALESCE(players.team, EXCLUDED.team),
    position   = COALESCE(players.position, EXCLUDED.position);
"""

LINEUP_UPSERT = """
INSERT INTO lineups (game_id, team, batting_order, player_id, position, captured_at)
VALUES (%(game_id)s, %(team)s, %(batting_order)s, %(player_id)s, %(position)s, NULL)
ON CONFLICT (game_id, team, batting_order) DO UPDATE SET
    player_id = EXCLUDED.player_id,
    position  = EXCLUDED.position;
"""


def main():
    ap = argparse.ArgumentParser(description="Load MLB as-played starting lineups into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()
    season = args.season

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_lineups] season {season}  ->  {db_url.rsplit('@',1)[-1]}")

    sched_games = fetch_schedule_games(season)
    print(f"[load_lineups] {len(sched_games)} final regular-season games on schedule")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT game_id FROM games WHERE extract(year from slate_date) = %s AND is_final",
                (season,),
            )
            db_game_ids = {row[0] for row in cur.fetchall()}
        print(f"[load_lineups] {len(db_game_ids)} final games already in DB for {season}")

        lineup_rows, player_rows = [], []
        failed = []

        relevant = [g for g in sched_games if g["game_id"] in db_game_ids]
        print(f"[load_lineups] fetching boxscores for {len(relevant)} games")

        for i, g in enumerate(relevant, 1):
            gid, pk = g["game_id"], g["game_pk"]

            for side, team_label, team_abbr in (("away", "away", g["away"]), ("home", "home", g["home"])):
                starters = starting_lineup_from_boxscore(pk, side)
                if starters is None:
                    failed.append(gid)
                    continue
                for s in starters:
                    if s["player_id"] is None:
                        continue
                    lineup_rows.append({
                        "game_id": gid, "team": team_label,
                        "batting_order": s["batting_order"],
                        "player_id": s["player_id"], "position": s["position"],
                    })
                    player_rows.append({
                        "player_id": s["player_id"], "name": s["name"],
                        "team": team_abbr, "position": s["position"],
                    })

            if i % 200 == 0:
                print(f"[load_lineups] {i}/{len(relevant)} boxscores fetched")

        # de-dup player rows (same player can appear in multiple games)
        dedup_players = {p["player_id"]: p for p in player_rows}.values()

        with conn, conn.cursor() as cur:
            execute_batch(cur, PLAYER_UPSERT, list(dedup_players), page_size=500)
        print(f"[load_lineups] upserted {len(dedup_players)} player identity rows")

        with conn, conn.cursor() as cur:
            execute_batch(cur, LINEUP_UPSERT, lineup_rows, page_size=500)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(DISTINCT (l.game_id, l.team)), count(*) FROM lineups l "
                "JOIN games g ON g.game_id = l.game_id "
                "WHERE extract(year from g.slate_date) = %s",
                (season,),
            )
            lineups_count, rows_count = cur.fetchone()
        print(f"[load_lineups] done. {season}: {rows_count} lineup rows across {lineups_count} (game,team) lineups")
        if failed:
            print(f"[load_lineups] {len(failed)} game(s) had a boxscore fetch failure: {failed[:20]}"
                  f"{'...' if len(failed) > 20 else ''}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
