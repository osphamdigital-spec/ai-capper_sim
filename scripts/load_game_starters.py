#!/usr/bin/env python
"""
scripts/load_game_starters.py

AS-OF-DATE IDENTITY LOADER — populates `game_starters` (game_id, team, player_id)
from the free MLB Stats API boxscore. No auth, no paid feed.

Closes a gap found building scripts/feature_engine.py (Phase B, four-layer v2
re-authoring): pitcher_stats_daily has per-player cumulative stats by date, but
nothing maps "game X, team Y -> starting pitcher" for historical games. Every
away_sp_*/home_sp_* feature needs that identity to know WHICH pitcher_stats_daily
row to join.

Source convention: boxscore teams.{home,away}.pitchers[0] is always the starter
-- the exact same assumption scripts/load_bullpen_usage.py already relies on to
find relievers (pitchers[1:]); that loader discards index 0, this one keeps it.

Leakage: this table stores IDENTITY ONLY. A starter's identity is known pre-game
in real life (starters are announced); deriving it here from a post-game boxscore
is not a leak -- only the starter's STATS carry a leakage rule, and those still
come from pitcher_stats_daily WHERE stat_date <= games.stats_through_date at
feature-build time, same as any other pitcher feature.

Idempotent: ON CONFLICT (game_id, team) DO UPDATE, so re-running a past range
never duplicates rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_game_starters.py --season 2024
    # custom DB target (default is the local docker Postgres):
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_game_starters.py --season 2024

Requires the docker Postgres to be up (docker compose up -d) and `games` for
that season already loaded (scripts/load_games.py). Skips (and reports) any
starter whose player_id is not yet present in `players` -- never fabricates
a players row here; run the appropriate fetch_pitchers.py / stats loader first
if a season has unresolved starters.
"""

import argparse
import os
import sys
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).parent))
from load_bullpen_usage import fetch_schedule_games, get_json  # noqa: E402

DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"


def starters_from_boxscore(game_pk):
    """One boxscore fetch -> {"away": player_id, "home": player_id} or None
    per side if that side's pitchers list is empty (shouldn't happen for a
    Final game, but never fabricated)."""
    try:
        data = get_json(f"https://statsapi.mlb.com/api/v1/game/{game_pk}/boxscore")
    except Exception:
        return None
    teams = data.get("teams", {})
    out = {}
    for side in ("away", "home"):
        pitchers = (teams.get(side, {}) or {}).get("pitchers", [])
        out[side] = pitchers[0] if pitchers else None
    return out


UPSERT = """
INSERT INTO game_starters (game_id, team, player_id)
VALUES (%(game_id)s, %(team)s, %(player_id)s)
ON CONFLICT (game_id, team) DO UPDATE SET
    player_id = EXCLUDED.player_id;
"""


def main():
    ap = argparse.ArgumentParser(description="Load confirmed starting-pitcher identity into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()
    season = args.season

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_game_starters] season {season}  ->  {db_url.rsplit('@',1)[-1]}")

    sched_games = fetch_schedule_games(season)
    print(f"[load_game_starters] {len(sched_games)} final regular-season games on schedule")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT player_id FROM players")
            known_players = {r[0] for r in cur.fetchall()}
        print(f"[load_game_starters] {len(known_players)} known player_ids in `players`")

        rows = []
        missing_player = 0
        no_boxscore = 0
        for i, g in enumerate(sched_games, 1):
            starters = starters_from_boxscore(g["game_pk"])
            if starters is None:
                no_boxscore += 1
            else:
                for side, team in (("away", g["away"]), ("home", g["home"])):
                    pid = starters.get(side)
                    if pid is None:
                        continue
                    if pid not in known_players:
                        missing_player += 1
                        continue
                    rows.append({"game_id": g["game_id"], "team": team, "player_id": pid})
            if i % 200 == 0:
                print(f"[load_game_starters] {i}/{len(sched_games)} boxscores fetched")

        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, rows, page_size=500)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM game_starters gs JOIN games g ON g.game_id = gs.game_id "
                "WHERE extract(year from g.slate_date) = %s",
                (season,),
            )
            (total,) = cur.fetchone()
        print(f"[load_game_starters] done. game_starters rows for {season}: {total}")
        if no_boxscore:
            print(f"[load_game_starters] {no_boxscore} game(s) had a boxscore fetch failure")
        if missing_player:
            print(f"[load_game_starters] {missing_player} starter reference(s) skipped "
                  f"(player_id not yet in `players` -- run the pitcher stats loader first)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
