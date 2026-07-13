#!/usr/bin/env python
"""
scripts/load_games.py

FIRST BACKTEST LOADER — populates the `games` table (the historical spine)
from the free MLB Stats API. No auth, no paid feed.

What it loads per game:
  - identity: game_id ({date}-{away}-{home}, ET), slate_date, stats_through_date
  - doubleheader flag, teams, stadium
  - RESULT (if the game is Final): scores, winner, total_runs, is_final

What it deliberately leaves NULL (separate loaders / paid feed later):
  - park factors, roof, weather  -> own loaders (static / game-time sources)
  - odds                          -> PAID-GAP table, never touched here

Leakage: stats_through_date = slate_date - 1 day, matching docs/INPUT_CONTRACT.md.
This loader writes only the spine; stat snapshots enforce the cutoff on join.

Idempotent: ON CONFLICT (game_id) DO UPDATE, so re-running a past range fills in
results for games that have since gone Final without duplicating rows.

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_games.py --season 2024
    python scripts/load_games.py --start 2024-07-01 --end 2024-07-07
    # custom DB target (default is the local docker Postgres):
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_games.py --season 2024

Requires the docker Postgres to be up (docker compose up -d).
"""

import argparse
import json
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta

import psycopg2
from psycopg2.extras import execute_batch

MLB_API_BASE = "https://statsapi.mlb.com/api/v1"
SPORT_ID = {"mlb": 1}
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

# statsapi teamId -> canonical abbreviation (same map used elsewhere in the repo,
# keyed by stable numeric id so a franchise rename never breaks the join).
TEAM_ABBR = {
    108: "LAA", 109: "AZ",  110: "BAL", 111: "BOS", 112: "CHC", 113: "CIN",
    114: "CLE", 115: "COL", 116: "DET", 117: "HOU", 118: "KC",  119: "LAD",
    120: "WAS", 121: "NYM", 133: "ATH", 134: "PIT", 135: "SD",  136: "SEA",
    137: "SF",  138: "STL", 139: "TB",  140: "TEX", 141: "TOR", 142: "MIN",
    143: "PHI", 144: "ATL", 145: "CHW", 146: "MIA", 147: "NYY",
}


def get_json(url):
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.load(resp)


def fetch_schedule(sport, start, end):
    """One ranged call to the schedule endpoint; hydrate venue for stadium name."""
    sid = SPORT_ID[sport]
    url = (
        f"{MLB_API_BASE}/schedule?sportId={sid}"
        f"&startDate={start}&endDate={end}&hydrate=venue"
    )
    return get_json(url)


def rows_from_schedule(sched, game_types):
    """Yield one dict per game, ready for upsert. Regular season only by default."""
    for day in sched.get("dates", []):
        for g in day.get("games", []):
            if g.get("gameType") not in game_types:
                continue  # skip spring training / exhibition / postseason unless asked

            away_id = g["teams"]["away"]["team"]["id"]
            home_id = g["teams"]["home"]["team"]["id"]
            away = TEAM_ABBR.get(away_id)
            home = TEAM_ABBR.get(home_id)
            if not away or not home:
                # unknown team id (e.g. All-Star/exhibition squad) — skip, never guess
                continue

            slate = g["officialDate"]                       # 'YYYY-MM-DD', ET
            through = (date.fromisoformat(slate) - timedelta(days=1)).isoformat()

            # doubleheader: 0 single / 1 g1 / 2 g2. Disambiguate g2's game_id so the
            # two same-day, same-matchup games don't collide on the primary key.
            dh_flag = g.get("gameNumber", 1) if g.get("doubleHeader", "N") != "N" else 0
            gid = f"{slate}-{away}-{home}"
            if dh_flag == 2:
                gid = f"{gid}-G2"

            status = g["status"]["detailedState"]
            is_final = status == "Final"
            a_score = g["teams"]["away"].get("score")
            h_score = g["teams"]["home"].get("score")
            if is_final and a_score is not None and h_score is not None:
                winner = "away" if a_score > h_score else "home"
                total = a_score + h_score
            else:
                winner, total, is_final = None, None, False

            yield {
                "game_id": gid,
                "slate_date": slate,
                "stats_through_date": through,
                "doubleheader": dh_flag,
                "home_team": home,
                "away_team": away,
                "stadium": g.get("venue", {}).get("name"),
                "home_score": h_score if is_final else None,
                "away_score": a_score if is_final else None,
                "winner": winner,
                "total_runs": total,
                "is_final": is_final,
            }


UPSERT = """
INSERT INTO games (
    game_id, slate_date, stats_through_date, doubleheader,
    home_team, away_team, stadium,
    home_score, away_score, winner, total_runs, is_final
) VALUES (
    %(game_id)s, %(slate_date)s, %(stats_through_date)s, %(doubleheader)s,
    %(home_team)s, %(away_team)s, %(stadium)s,
    %(home_score)s, %(away_score)s, %(winner)s, %(total_runs)s, %(is_final)s
)
ON CONFLICT (game_id) DO UPDATE SET
    stadium     = EXCLUDED.stadium,
    home_score  = EXCLUDED.home_score,
    away_score  = EXCLUDED.away_score,
    winner      = EXCLUDED.winner,
    total_runs  = EXCLUDED.total_runs,
    is_final    = EXCLUDED.is_final;
"""


def main():
    ap = argparse.ArgumentParser(description="Load MLB games spine into Postgres.")
    ap.add_argument("--sport", default="mlb", choices=list(SPORT_ID))
    ap.add_argument("--season", type=int, help="Full season, e.g. 2024 (Mar 1 - Nov 15).")
    ap.add_argument("--start", help="Start date YYYY-MM-DD (with --end).")
    ap.add_argument("--end", help="End date YYYY-MM-DD (with --start).")
    ap.add_argument("--postseason", action="store_true",
                    help="Also load postseason games (default: regular season only).")
    args = ap.parse_args()

    if args.season:
        start, end = f"{args.season}-03-01", f"{args.season}-11-15"
    elif args.start and args.end:
        start, end = args.start, args.end
    else:
        ap.error("give either --season YYYY or both --start and --end")

    game_types = {"R"} | ({"F", "D", "L", "W"} if args.postseason else set())

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_games] {args.sport} {start}..{end}  ->  {db_url.rsplit('@',1)[-1]}")

    sched = fetch_schedule(args.sport, start, end)
    rows = list(rows_from_schedule(sched, game_types))
    finals = sum(1 for r in rows if r["is_final"])
    print(f"[load_games] fetched {len(rows)} games ({finals} final, "
          f"{len(rows)-finals} not final)")
    if not rows:
        print("[load_games] nothing to load.")
        return

    conn = psycopg2.connect(db_url)
    try:
        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, rows, page_size=500)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(*) FILTER (WHERE is_final) FROM games;")
            total, final = cur.fetchone()
        print(f"[load_games] done. games table now: {total} rows, {final} final.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
