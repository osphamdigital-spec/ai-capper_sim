#!/usr/bin/env python
"""
scripts/load_hitter_stats_daily.py

AS-OF-DATE SNAPSHOT LOADER — populates `hitter_stats_daily` (and any missing
`players` identity rows) from the free MLB Stats API. No auth, no paid feed.

Leakage rule (docs/INPUT_CONTRACT.md): a row stamped stat_date holds the
CUMULATIVE season line THROUGH that date only, never season-final. We pull
each hitter's full-season gameLog ONCE (one API call per hitter, not one per
hitter per day) and derive the as-of-date cumulative line ourselves —
identical result to a per-day query, far fewer calls.

Fields loaded (derivable straight from MLB Stats API box-score counting stats):
  woba (fixed linear-weight formula, constants below), iso, bb_pct, k_pct, pa

woba uses FIXED linear weights (not season-recalculated FanGraphs constants,
which drift slightly year to year) — a documented approximation, not a leak:
the weights are time-invariant constants, never derived from future games.

Fields deliberately left NULL (require Statcast, not in Stats API, and per
docs/INPUT_CONTRACT.md are DEFERRED v1.1 fields — never fabricated):
  wrc_plus, xwoba, barrel_pct, hardhit_pct, sprint_speed

Idempotent: ON CONFLICT (player_id, stat_date) DO UPDATE, so re-running a
past range never duplicates rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_hitter_stats_daily.py --season 2024
    # custom DB target (default is the local docker Postgres):
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_hitter_stats_daily.py --season 2024

Requires the docker Postgres to be up (docker compose up -d).
"""

import argparse
import json
import os
import time
import urllib.error
import urllib.request

import psycopg2
from psycopg2.extras import execute_batch

MLB_API_BASE = "https://statsapi.mlb.com/api/v1"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

# Fixed wOBA linear weights (approx FanGraphs constants, held constant across
# seasons deliberately — see module docstring).
W_UBB, W_HBP, W_1B, W_2B, W_3B, W_HR = 0.690, 0.722, 0.888, 1.271, 1.616, 2.101

# Non-pitcher primary position codes (everything that isn't "1" = Pitcher).
HITTER_POSITION_CODES = {"2", "3", "4", "5", "6", "7", "8", "9", "10"}  # incl. DH(10)


def get_json(url, retries=3):
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.URLError:
            if attempt == retries - 1:
                raise
            time.sleep(2)


def fetch_season_hitters(season):
    data = get_json(f"{MLB_API_BASE}/sports/1/players?season={season}")
    return [
        p for p in data.get("people", [])
        if p.get("primaryPosition", {}).get("code") in HITTER_POSITION_CODES
    ]


def fetch_game_log(player_id, season):
    url = (
        f"{MLB_API_BASE}/people/{player_id}/stats"
        f"?stats=gameLog&group=hitting&season={season}"
    )
    data = get_json(url)
    stats = data.get("stats", [])
    if not stats:
        return []
    return stats[0].get("splits", [])


def rows_for_hitter(player_id, season):
    splits = fetch_game_log(player_id, season)
    if not splits:
        return []
    splits.sort(key=lambda s: s["date"])

    cum = dict(ab=0, h=0, b2=0, b3=0, hr=0, bb=0, ibb=0, hbp=0, sf=0, so=0, pa=0)
    rows = []
    for s in splits:
        st = s["stat"]
        cum["ab"] += st.get("atBats", 0) or 0
        cum["h"] += st.get("hits", 0) or 0
        cum["b2"] += st.get("doubles", 0) or 0
        cum["b3"] += st.get("triples", 0) or 0
        cum["hr"] += st.get("homeRuns", 0) or 0
        cum["bb"] += st.get("baseOnBalls", 0) or 0
        cum["ibb"] += st.get("intentionalWalks", 0) or 0
        cum["hbp"] += st.get("hitByPitch", 0) or 0
        cum["sf"] += st.get("sacFlies", 0) or 0
        cum["so"] += st.get("strikeOuts", 0) or 0
        cum["pa"] += st.get("plateAppearances", 0) or 0

        pa = cum["pa"]
        if pa == 0:
            continue  # nothing to derive a rate stat from yet

        singles = cum["h"] - cum["b2"] - cum["b3"] - cum["hr"]
        ubb = cum["bb"] - cum["ibb"]
        woba_denom = cum["ab"] + cum["bb"] - cum["ibb"] + cum["sf"] + cum["hbp"]
        woba = None
        if woba_denom > 0:
            woba_num = (W_UBB * ubb + W_HBP * cum["hbp"] + W_1B * singles
                        + W_2B * cum["b2"] + W_3B * cum["b3"] + W_HR * cum["hr"])
            woba = round(woba_num / woba_denom, 3)

        iso = None
        if cum["ab"] > 0:
            avg = cum["h"] / cum["ab"]
            slg = (singles + 2 * cum["b2"] + 3 * cum["b3"] + 4 * cum["hr"]) / cum["ab"]
            iso = round(slg - avg, 3)

        bb_pct = round(100.0 * cum["bb"] / pa, 2)
        k_pct = round(100.0 * cum["so"] / pa, 2)

        rows.append({
            "player_id": player_id,
            "stat_date": s["date"],
            "wrc_plus": None,
            "woba": woba,
            "xwoba": None,
            "iso": iso,
            "bb_pct": bb_pct,
            "k_pct": k_pct,
            "barrel_pct": None,
            "hardhit_pct": None,
            "sprint_speed": None,
            "pa": pa,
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
INSERT INTO hitter_stats_daily (
    player_id, stat_date, wrc_plus, woba, xwoba, iso, bb_pct, k_pct,
    barrel_pct, hardhit_pct, sprint_speed, pa
) VALUES (
    %(player_id)s, %(stat_date)s, %(wrc_plus)s, %(woba)s, %(xwoba)s, %(iso)s,
    %(bb_pct)s, %(k_pct)s, %(barrel_pct)s, %(hardhit_pct)s, %(sprint_speed)s, %(pa)s
)
ON CONFLICT (player_id, stat_date) DO UPDATE SET
    woba   = EXCLUDED.woba,
    iso    = EXCLUDED.iso,
    bb_pct = EXCLUDED.bb_pct,
    k_pct  = EXCLUDED.k_pct,
    pa     = EXCLUDED.pa;
"""


def main():
    ap = argparse.ArgumentParser(description="Load MLB hitter as-of-date daily stats into Postgres.")
    ap.add_argument("--season", type=int, required=True, help="e.g. 2024")
    args = ap.parse_args()

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_hitter_stats_daily] season {args.season}  ->  {db_url.rsplit('@',1)[-1]}")

    hitters = fetch_season_hitters(args.season)
    print(f"[load_hitter_stats_daily] {len(hitters)} hitters on the {args.season} season roster")

    player_rows = [{
        "player_id": p["id"],
        "name": p.get("fullName"),
        "team": p.get("currentTeam", {}).get("name"),
        "position": p.get("primaryPosition", {}).get("abbreviation"),
        "bat_hand": (p.get("batSide") or {}).get("code"),
        "pitch_hand": (p.get("pitchHand") or {}).get("code"),
    } for p in hitters]

    conn = psycopg2.connect(db_url)
    try:
        with conn, conn.cursor() as cur:
            execute_batch(cur, PLAYER_UPSERT, player_rows, page_size=500)
        print(f"[load_hitter_stats_daily] upserted {len(player_rows)} player identity rows")

        total_rows = 0
        failed = []
        for i, p in enumerate(hitters, 1):
            try:
                rows = rows_for_hitter(p["id"], args.season)
            except Exception as e:
                failed.append(p["id"])
                print(f"[load_hitter_stats_daily] WARN player_id={p['id']} "
                      f"({p.get('fullName')}) failed: {e} -- skipping")
                continue
            if rows:
                with conn, conn.cursor() as cur:
                    execute_batch(cur, STAT_UPSERT, rows, page_size=500)
                total_rows += len(rows)
            if i % 100 == 0:
                print(f"[load_hitter_stats_daily] {i}/{len(hitters)} hitters processed, "
                      f"{total_rows} stat rows so far")

        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(DISTINCT player_id) FROM hitter_stats_daily;")
            rows_total, players_total = cur.fetchone()
        print(f"[load_hitter_stats_daily] done. hitter_stats_daily now: "
              f"{rows_total} rows across {players_total} hitters.")
        if failed:
            print(f"[load_hitter_stats_daily] {len(failed)} player(s) skipped after fetch "
                  f"failures: {failed}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
