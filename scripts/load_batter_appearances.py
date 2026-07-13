#!/usr/bin/env python
"""
scripts/load_batter_appearances.py

AS-OF-DATE IDENTITY LOADER — populates `batter_appearances` (game_id, team,
player_id) from the free MLB Stats API boxscore. No auth, no paid feed.

Closes a lookahead gap found in scripts/feature_engine.py: team-level hitter
aggregates were joining via players.team, which is each player's CURRENT team
snapshot -- for a game played before a mid-season trade, that join silently
pulled the player's LATER team, poisoning the Layer 3 training set. This
loader records, per PAST game, exactly who appeared at the plate for which
team, so feature_engine can resolve a point-in-time roster instead.

Source convention: boxscore teams.{home,away}.batters is the list of every
player who appeared at the plate that game (starters + PH/PR substitutes) --
the same boxscore payload already fetched by load_bullpen_usage.py /
load_game_starters.py.

Idempotent: ON CONFLICT (game_id, team, player_id) DO NOTHING (appearance
facts don't change), so re-running a past range never duplicates rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_batter_appearances.py --season 2024
    # custom DB target (default is the local docker Postgres):
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_batter_appearances.py --season 2024

Requires the docker Postgres to be up (docker compose up -d) and `games` for
that season already loaded (scripts/load_games.py). Skips (and reports) any
batter whose player_id is not yet present in `players`.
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


def batters_from_boxscore(game_pk):
    """One boxscore fetch -> {"away": [player_id, ...], "home": [...]} or None
    on fetch failure."""
    try:
        data = get_json(f"https://statsapi.mlb.com/api/v1/game/{game_pk}/boxscore")
    except Exception:
        return None
    teams = data.get("teams", {})
    return {
        side: list((teams.get(side, {}) or {}).get("batters", []))
        for side in ("away", "home")
    }


UPSERT = """
INSERT INTO batter_appearances (game_id, team, player_id)
VALUES (%(game_id)s, %(team)s, %(player_id)s)
ON CONFLICT (game_id, team, player_id) DO NOTHING;
"""


def main():
    ap = argparse.ArgumentParser(description="Load point-in-time hitter roster appearances into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()
    season = args.season

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_batter_appearances] season {season}  ->  {db_url.rsplit('@',1)[-1]}")

    sched_games = fetch_schedule_games(season)
    print(f"[load_batter_appearances] {len(sched_games)} final regular-season games on schedule")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT player_id FROM players")
            known_players = {r[0] for r in cur.fetchall()}
        print(f"[load_batter_appearances] {len(known_players)} known player_ids in `players`")

        rows = []
        missing_player = 0
        no_boxscore = 0
        for i, g in enumerate(sched_games, 1):
            batters = batters_from_boxscore(g["game_pk"])
            if batters is None:
                no_boxscore += 1
            else:
                for side, team in (("away", g["away"]), ("home", g["home"])):
                    for pid in batters.get(side, []):
                        if pid not in known_players:
                            missing_player += 1
                            continue
                        rows.append({"game_id": g["game_id"], "team": team, "player_id": pid})
            if i % 200 == 0:
                print(f"[load_batter_appearances] {i}/{len(sched_games)} boxscores fetched")

        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, rows, page_size=1000)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM batter_appearances ba JOIN games g ON g.game_id = ba.game_id "
                "WHERE extract(year from g.slate_date) = %s",
                (season,),
            )
            (total,) = cur.fetchone()
        print(f"[load_batter_appearances] done. batter_appearances rows for {season}: {total}")
        if no_boxscore:
            print(f"[load_batter_appearances] {no_boxscore} game(s) had a boxscore fetch failure")
        if missing_player:
            print(f"[load_batter_appearances] {missing_player} appearance(s) skipped "
                  f"(player_id not yet in `players`)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
