#!/usr/bin/env python
"""
scripts/load_park_factors.py

LOADER 3 of 4 (schema_v1_4.sql backfill) -- fills the `park_factors` table
from Baseball Savant's statcast-park-factors leaderboard, and (convenience)
backfills games.park_factor_runs/hr from the PRIOR-YEAR 'all' split where
still NULL.

SOURCE: https://baseballsavant.mlb.com/leaderboard/statcast-park-factors --
no separate JSON API; the page embeds its row data as `var data = [...]`
inside a <script> tag in the HTML response (confirmed by direct probe), so
this loader fetches the HTML with `requests` (same library
scripts/load_statcast_daily.py already uses for its Savant CSV pull) and
extracts that embedded JSON array with a plain string search, not an HTML
parser (the payload is JSON already; wrapping it in a heavier HTML-parsing
dependency would buy nothing).

Query params (confirmed against the page's own <select> filter options):
  type=year        -- per-year leaderboard (as opposed to type=venue/distance/etc)
  year=YYYY
  rolling=1        -- SINGLE YEAR ONLY. Savant's default (rolling=3) blends
                      the requested year with the two PRIOR years into one
                      rolling multi-year row -- confirmed by direct probe
                      (year_range came back "2021-2023" for year=2023 with no
                      `rolling` param). rolling=1 confirmed to return
                      year_range == the single requested year. This is
                      IMPORTANT: silently keeping Savant's default would once
                      again blend future-relative years into what should be a
                      single stamped year, undermining the very leakage
                      discipline this loader exists to preserve upstream.
  condition        -- All / Day / Night / "Roof Closed" / "Open Air" (exact
                      strings from the page's own <select id="ddlCondition">)
                      -> mapped to this repo's condition vocab: all / day /
                      night / closed / open.
  batSide          -- '' (both) / R / L -> mapped to bat_side: all / R / L.

*** LEAKAGE (CRITICAL -- see docs/db/schema_v1_4.sql / docs/INPUT_CONTRACT.md) ***
A season's GAMES must map to the PRIOR YEAR's park factors, never the current
season -- a 2026 factor computed from the full 2026 season includes games
later in 2026 than the one being predicted. This table stores rows keyed by
their OWN actual `year` (a year=2023 row really is the 2023-only factor,
thanks to rolling=1 above). Years fetched: 2023, 2024, 2025 -- so a 2024 GAME
uses the year=2023 row, a 2025 game uses year=2024, a 2026 game uses
year=2025. This mapping is applied by the CALLER (feature-build time, or the
one-time games-table backfill below), never baked into this table's shape.
NEVER join park_factors.year = <that game's own season year>.

VENUE NAME CAVEAT (verified live, not assumed): Savant's `venue_name` field
always reports the CURRENT venue name regardless of the requested year --
e.g. year=2023 Houston rows come back "Daikin Park" even though the park was
actually named "Minute Maid Park" in 2023 (renamed later); same for Chicago
White Sox ("Rate Field", not "Guaranteed Rate Field") and the Dodgers'
recently-renamed field. park_factors.venue stores this name AS SAVANT REPORTS
IT (not rewritten) -- it is descriptive text, not a join key. The one-time
games-table backfill below therefore joins on Savant's numeric `venue_id`
(present in the raw API payload, matched against the CURATED
scripts/load_stadiums.py venue_id via games.home_team) rather than on this
text column, specifically to survive these renames correctly.

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_park_factors.py --years 2023 2024 2025
    python scripts/load_park_factors.py --years 2023 --smoke-test   # one year, prints instead of writing

    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_park_factors.py --years 2023 2024 2025

Requires: docs/db/schema_v1_4.sql applied, scripts/load_stadiums.py already
run (for the games-table backfill's venue_id join), scripts/load_games.py
already run for the target seasons.
"""

import argparse
import json
import os
import re
import time
from pathlib import Path

import psycopg2
import requests
from psycopg2.extras import execute_batch

DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"
LEADERBOARD_URL = "https://baseballsavant.mlb.com/leaderboard/statcast-park-factors"
HEADERS = {"User-Agent": "Mozilla/5.0"}

# Savant <select id="ddlCondition"> values -> this repo's condition vocab.
CONDITIONS = {
    "All": "all", "Day": "day", "Night": "night",
    "Roof Closed": "closed", "Open Air": "open",
}
# Savant <select id="ddlBatSide"> values -> this repo's bat_side vocab.
BAT_SIDES = {"": "all", "R": "R", "L": "L"}

_DATA_RE = re.compile(r"var data = (\[.*?\]);", re.DOTALL)


def fetch_leaderboard(year, condition_param, bat_side_param, retries=3):
    params = {
        "type": "year", "year": year, "batSide": bat_side_param,
        "stat": "index_wOBA", "condition": condition_param, "rolling": 1,
    }
    for attempt in range(retries):
        try:
            resp = requests.get(LEADERBOARD_URL, params=params, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            m = _DATA_RE.search(resp.text)
            if not m:
                raise ValueError("embedded 'var data = [...]' block not found in response HTML")
            return json.loads(m.group(1))
        except (requests.RequestException, ValueError) as e:
            if attempt == retries - 1:
                print(f"    ERROR: park-factors fetch failed year={year} "
                      f"condition={condition_param} batSide={bat_side_param!r} -- {e}")
                return []
            time.sleep(5)


UPSERT = """
INSERT INTO park_factors (year, venue, condition, bat_side, pf_runs, pf_hr, index_woba)
VALUES (%(year)s, %(venue)s, %(condition)s, %(bat_side)s, %(pf_runs)s, %(pf_hr)s, %(index_woba)s)
ON CONFLICT (year, venue, condition, bat_side) DO UPDATE SET
    pf_runs = EXCLUDED.pf_runs, pf_hr = EXCLUDED.pf_hr, index_woba = EXCLUDED.index_woba;
"""

GAMES_BACKFILL = """
UPDATE games SET park_factor_runs = %(pf_runs)s, park_factor_hr = %(pf_hr)s
WHERE game_id = %(game_id)s;
"""


def to_num(v):
    return float(v) if v not in (None, "", "null") else None


def load_year(year, verbose_rows=None):
    """Fetch every (condition, bat_side) split for one year.
    Returns (db_rows, venue_id_all_split) where venue_id_all_split maps
    Savant's numeric venue_id -> (pf_runs, pf_hr) for condition=all/bat_side=all
    ONLY -- used by the games-table backfill (see module docstring)."""
    db_rows = []
    venue_id_all = {}
    for savant_cond, our_cond in CONDITIONS.items():
        for savant_side, our_side in BAT_SIDES.items():
            data = fetch_leaderboard(year, savant_cond, savant_side)
            time.sleep(1)
            for d in data:
                row = {
                    "year": year, "venue": d["venue_name"], "condition": our_cond,
                    "bat_side": our_side, "pf_runs": to_num(d.get("index_runs")),
                    "pf_hr": to_num(d.get("index_hr")), "index_woba": to_num(d.get("index_woba")),
                }
                db_rows.append(row)
                if our_cond == "all" and our_side == "all":
                    venue_id_all[int(d["venue_id"])] = (row["pf_runs"], row["pf_hr"])
            if verbose_rows is not None:
                verbose_rows.append((savant_cond, savant_side, len(data)))
    return db_rows, venue_id_all


def main():
    ap = argparse.ArgumentParser(description="Load Savant park factors into Postgres.")
    ap.add_argument("--years", type=int, nargs="+", required=True, help="e.g. --years 2023 2024 2025")
    ap.add_argument("--smoke-test", action="store_true",
                     help="Fetch only, print a summary, write nothing.")
    args = ap.parse_args()

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_park_factors] years={args.years}  ->  {db_url.rsplit('@', 1)[-1]}")

    all_rows = []
    venue_id_all_by_year = {}
    for year in args.years:
        print(f"[load_park_factors] fetching year {year} (5 conditions x 3 bat sides = 15 requests)...")
        verbose = []
        rows, venue_id_all = load_year(year, verbose_rows=verbose)
        all_rows.extend(rows)
        venue_id_all_by_year[year] = venue_id_all
        for cond, side, n in verbose:
            print(f"    condition={cond!r:14} batSide={side!r:4} -> {n} venue rows")

    print(f"[load_park_factors] {len(all_rows)} total (year, venue, condition, bat_side) rows fetched")

    if args.smoke_test:
        coors = [r for r in all_rows if r["venue"] == "Coors Field" and r["condition"] == "all" and r["bat_side"] == "all"]
        print("[load_park_factors] SANITY: Coors Field, condition=all, bat_side=all ->", coors)
        print("[load_park_factors] --smoke-test: nothing written.")
        return 0

    conn = psycopg2.connect(db_url)
    try:
        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, all_rows, page_size=500)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM park_factors;")
            (total,) = cur.fetchone()
        print(f"[load_park_factors] park_factors table now: {total} rows")

        # ---- one-time games.park_factor_runs/hr backfill from PRIOR-YEAR 'all' split ----
        print("[load_park_factors] backfilling games.park_factor_runs/hr from prior-year 'all' split "
              "(only where still NULL)...")
        with conn.cursor() as cur:
            cur.execute("SELECT venue_id, team FROM stadiums;")
            venue_id_by_team = {team: vid for vid, team in cur.fetchall()}

        backfill_rows = []
        for year, venue_id_all in venue_id_all_by_year.items():
            games_year = year + 1  # this year's factor feeds NEXT season's games
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT game_id, home_team FROM games "
                    "WHERE extract(year from slate_date) = %s AND park_factor_runs IS NULL",
                    (games_year,),
                )
                targets = cur.fetchall()
            matched, unmatched_teams = 0, set()
            for game_id, home_team in targets:
                venue_id = venue_id_by_team.get(home_team)
                factor = venue_id_all.get(venue_id) if venue_id is not None else None
                if factor is None:
                    unmatched_teams.add(home_team)
                    continue
                pf_runs, pf_hr = factor
                backfill_rows.append({
                    "game_id": game_id,
                    "pf_runs": round(pf_runs / 100.0, 4) if pf_runs is not None else None,
                    "pf_hr": round(pf_hr / 100.0, 4) if pf_hr is not None else None,
                })
                matched += 1
            print(f"  games year {games_year} <- park_factors year {year}: "
                  f"{matched}/{len(targets)} matched"
                  + (f" (no venue_id match for: {sorted(unmatched_teams)})" if unmatched_teams else ""))

        with conn, conn.cursor() as cur:
            execute_batch(cur, GAMES_BACKFILL, backfill_rows, page_size=500)
        print(f"[load_park_factors] backfilled park_factor_runs/hr on {len(backfill_rows)} games row(s)")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    exit(main())
