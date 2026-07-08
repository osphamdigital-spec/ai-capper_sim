#!/usr/bin/env python
"""
scripts/load_pitcher_stats_daily.py

AS-OF-DATE SNAPSHOT LOADER — populates `pitcher_stats_daily` (and any missing
`players` identity rows) from the free MLB Stats API. No auth, no paid feed.

Leakage rule (docs/INPUT_CONTRACT.md): a row stamped stat_date holds the
CUMULATIVE season line THROUGH that date only, never season-final. We pull
each pitcher's full-season gameLog ONCE (one API call per pitcher, not one
per pitcher per day) and derive the as-of-date cumulative line ourselves —
identical result to a per-day query, far fewer calls.

Fields loaded (derivable straight from MLB Stats API box-score counting stats):
  era, k_pct, bb_pct, k_bb_pct, gb_pct, ip, gs

Fields deliberately left NULL (require Statcast/FanGraphs, not in Stats API,
and per docs/INPUT_CONTRACT.md are DEFERRED v1.1 fields — never fabricated):
  fip, xfip, siera, stuff_plus, csw_pct, velocity

Idempotent: ON CONFLICT (player_id, stat_date) DO UPDATE, so re-running a
past range never duplicates rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_pitcher_stats_daily.py --season 2024
    # custom DB target (default is the local docker Postgres):
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_pitcher_stats_daily.py --season 2024

Requires the docker Postgres to be up (docker compose up -d).
"""

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from datetime import date

import psycopg2
from psycopg2.extras import execute_batch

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


def fetch_season_pitchers(season):
    """Every player in the season-wide roster whose primary position is Pitcher."""
    data = get_json(f"{MLB_API_BASE}/sports/1/players?season={season}")
    return [p for p in data.get("people", []) if p.get("primaryPosition", {}).get("code") == "1"]


def fetch_game_log(player_id, season):
    url = (
        f"{MLB_API_BASE}/people/{player_id}/stats"
        f"?stats=gameLog&group=pitching&season={season}"
    )
    data = get_json(url)
    stats = data.get("stats", [])
    if not stats:
        return []
    return stats[0].get("splits", [])


def innings_to_outs(ip_str):
    """MLB's '5.1' means 5 and 1/3 innings (i.e. 1 out into the 6th), not 5.1 decimal."""
    whole, _, frac = str(ip_str).partition(".")
    whole = int(whole) if whole else 0
    frac_outs = int(frac) if frac else 0  # 0/1/2 outs past the whole inning
    return whole * 3 + frac_outs


def outs_to_innings(outs):
    """Baseball notation: whole innings + leftover outs as the decimal (5.1 = 5
    innings plus 1 out into the 6th), matching MLB's own inningsPitched format —
    NOT a true decimal (5.1 != 5 + 1/3)."""
    return round(outs // 3 + (outs % 3) / 10.0, 1)


def rows_for_pitcher(player_id, season):
    """Walk the game log in date order, yielding one cumulative-as-of-date row per
    game date the pitcher appeared (stat_date = that game's date, per INPUT_CONTRACT
    'stats_through_date = slate_date - 1' convention — callers join on the prior day)."""
    splits = fetch_game_log(player_id, season)
    if not splits:
        return []
    splits.sort(key=lambda s: s["date"])

    cum = dict(outs=0, er=0, so=0, bb=0, go=0, ao=0, gs=0)
    rows = []
    for s in splits:
        st = s["stat"]
        cum["outs"] += innings_to_outs(st.get("inningsPitched", "0.0"))
        cum["er"] += st.get("earnedRuns", 0) or 0
        cum["so"] += st.get("strikeOuts", 0) or 0
        cum["bb"] += st.get("baseOnBalls", 0) or 0
        cum["go"] += st.get("groundOuts", 0) or 0
        cum["ao"] += st.get("airOuts", 0) or 0
        cum["gs"] += st.get("gamesStarted", 0) or 0

        outs = cum["outs"]
        if outs == 0:
            continue  # nothing to derive a rate stat from yet
        ip = outs / 3.0
        bf = cum["so"] + cum["bb"] + (cum["go"] + cum["ao"])  # rough batters-faced proxy
        era = round((cum["er"] * 27) / outs, 2) if outs else None
        k_pct = round(100.0 * cum["so"] / bf, 2) if bf else None
        bb_pct = round(100.0 * cum["bb"] / bf, 2) if bf else None
        k_bb_pct = round(k_pct - bb_pct, 2) if k_pct is not None and bb_pct is not None else None
        gb_denom = cum["go"] + cum["ao"]
        gb_pct = round(100.0 * cum["go"] / gb_denom, 2) if gb_denom else None

        rows.append({
            "player_id": player_id,
            "stat_date": s["date"],
            "era": era,
            "fip": None,
            "xfip": None,
            "siera": None,
            "stuff_plus": None,
            "csw_pct": None,
            "k_pct": k_pct,
            "bb_pct": bb_pct,
            "k_bb_pct": k_bb_pct,
            "gb_pct": gb_pct,
            "velocity": None,
            "ip": outs_to_innings(outs),
            "gs": cum["gs"],
        })
    return rows


PLAYER_UPSERT = """
INSERT INTO players (player_id, name, team, position, bat_hand, pitch_hand)
VALUES (%(player_id)s, %(name)s, %(team)s, %(position)s, %(bat_hand)s, %(pitch_hand)s)
ON CONFLICT (player_id) DO UPDATE SET
    name       = EXCLUDED.name,
    team       = EXCLUDED.team,
    position   = EXCLUDED.position,
    bat_hand   = EXCLUDED.bat_hand,
    pitch_hand = EXCLUDED.pitch_hand;
"""

STAT_UPSERT = """
INSERT INTO pitcher_stats_daily (
    player_id, stat_date, era, fip, xfip, siera, stuff_plus, csw_pct,
    k_pct, bb_pct, k_bb_pct, gb_pct, velocity, ip, gs
) VALUES (
    %(player_id)s, %(stat_date)s, %(era)s, %(fip)s, %(xfip)s, %(siera)s,
    %(stuff_plus)s, %(csw_pct)s, %(k_pct)s, %(bb_pct)s, %(k_bb_pct)s,
    %(gb_pct)s, %(velocity)s, %(ip)s, %(gs)s
)
ON CONFLICT (player_id, stat_date) DO UPDATE SET
    era        = EXCLUDED.era,
    k_pct      = EXCLUDED.k_pct,
    bb_pct     = EXCLUDED.bb_pct,
    k_bb_pct   = EXCLUDED.k_bb_pct,
    gb_pct     = EXCLUDED.gb_pct,
    ip         = EXCLUDED.ip,
    gs         = EXCLUDED.gs;
"""


def main():
    ap = argparse.ArgumentParser(description="Load MLB pitcher as-of-date daily stats into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_pitcher_stats_daily] season {args.season}  ->  {db_url.rsplit('@',1)[-1]}")

    pitchers = fetch_season_pitchers(args.season)
    print(f"[load_pitcher_stats_daily] {len(pitchers)} pitchers on the {args.season} season roster")

    player_rows = [{
        "player_id": p["id"],
        "name": p.get("fullName"),
        "team": p.get("currentTeam", {}).get("name"),
        "position": p.get("primaryPosition", {}).get("abbreviation"),
        "bat_hand": (p.get("batSide") or {}).get("code"),
        "pitch_hand": (p.get("pitchHand") or {}).get("code"),
    } for p in pitchers]

    conn = psycopg2.connect(db_url)
    try:
        with conn, conn.cursor() as cur:
            execute_batch(cur, PLAYER_UPSERT, player_rows, page_size=500)
        print(f"[load_pitcher_stats_daily] upserted {len(player_rows)} player identity rows")

        total_rows = 0
        failed = []
        for i, p in enumerate(pitchers, 1):
            try:
                rows = rows_for_pitcher(p["id"], args.season)
            except Exception as e:
                failed.append(p["id"])
                print(f"[load_pitcher_stats_daily] WARN player_id={p['id']} "
                      f"({p.get('fullName')}) failed: {e} -- skipping")
                continue
            if rows:
                with conn, conn.cursor() as cur:
                    execute_batch(cur, STAT_UPSERT, rows, page_size=500)
                total_rows += len(rows)
            if i % 100 == 0:
                print(f"[load_pitcher_stats_daily] {i}/{len(pitchers)} pitchers processed, "
                      f"{total_rows} stat rows so far")

        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(DISTINCT player_id) FROM pitcher_stats_daily;")
            rows_total, players_total = cur.fetchone()
        print(f"[load_pitcher_stats_daily] done. pitcher_stats_daily now: "
              f"{rows_total} rows across {players_total} pitchers.")
        if failed:
            print(f"[load_pitcher_stats_daily] {len(failed)} player(s) skipped after fetch "
                  f"failures: {failed}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
