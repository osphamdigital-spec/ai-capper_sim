#!/usr/bin/env python
"""
scripts/load_weather.py

LOADER 2 of 4 (schema_v1_4.sql backfill) -- fills the `games` weather columns
for is_final historical games: temp_f, wind_speed_mph, wind_effect, roof
(schema_v1.sql) plus humidity_pct, pressure_hpa, dew_point_f, precip_pct,
wind_from_deg (schema_v1_4.sql).

REQUIRES scripts/load_stadiums.py to have already run (joins on stadiums.lat/
lon/roof_type/name by games.home_team).

TWO SOURCES, MERGED PER GAME:
  (a) MLB game feed  /api/v1.1/game/{gamePk}/feed/live -> gameData.weather:
      {"condition": "Cloudy", "temp": "89", "wind": "7 mph, Out To RF"}.
      This is the ACTUAL, GAME-TIME-RECORDED observation MLB itself publishes
      per game (not a forecast) -- temp_f, wind_speed_mph, and wind_effect are
      all sourced from here. gamePk is not stored in `games` (schema_v1.sql
      only stores game_id), so this loader re-fetches the schedule endpoint
      (same TEAM_ABBR / game_id construction as scripts/load_games.py,
      imported directly -- not re-implemented) to recover gamePk per game.
  (b) Open-Meteo HISTORICAL ARCHIVE (free, no key) at the stadium's lat/lon --
      https://archive-api.open-meteo.com/v1/archive -- supplies humidity_pct,
      pressure_hpa, dew_point_f, wind_from_deg (fields the MLB feed doesn't
      publish). Batched ONE call per (venue, season) covering that venue's
      whole season date range, not one call per game -- Open-Meteo's archive
      endpoint accepts an arbitrary date range in a single request, so this
      is ~30 venues x N seasons calls total, matching the batching discipline
      already used by scripts/load_statcast_daily.py (weekly Savant batches)
      rather than one request per game. The nearest hour to first pitch (game
      dateTime, converted UTC -> ET, matched the same "YYYY-MM-DDTHH:00"-string
      way as scripts/fetch_weather.py's extract_game_hour_weather) is pulled
      out of the batched response per game.
      NOTE (requests, not stdlib urllib, for this one call): this repo's local
      environment has a stale root CA store causing an SSL verify failure via
      urllib specifically against archive-api.open-meteo.com (not MLB Stats
      API, not api.open-meteo.com) -- `requests` (already a dependency, same
      library scripts/load_statcast_daily.py uses for its Savant CSV pull)
      carries its own bundled certifi CA store and connects fine. urllib is
      kept for MLB Stats API, matching every other loader in this repo.

LEAKAGE: every value here is the AT-GAME-TIME observation (MLB feed) or the
archive's actual historical hourly reading for the real game hour -- never a
forecast, never a post-game summary. docs/INPUT_CONTRACT.md's weather rule
("recorded at game time, never post-game") is enforced by source choice, not
a date filter -- there is no "future" data to leak here since these are all
already-played historical games.

PRECIP_PCT — DOCUMENTED GAP, NOT FABRICATED: Open-Meteo's `precipitation_
probability` hourly field is a FORECAST-only concept -- verified live: every
historical archive request for this field returns null for every hour. There
is no historical "probability of precipitation" to source for free. This
loader leaves precip_pct NULL for every row rather than deriving a fake
percentage from the archive's actual-precipitation-amount field (which would
misrepresent a measured mm amount as a probability). weather_available is
NOT set false on this account alone -- precip_pct is a supplementary field,
not one of the INPUT_CONTRACT load-bearing weather fields (temp_f,
wind_speed_mph, wind_effect).

ROOF -- STATIC TYPE, NOT PER-GAME ACTUAL POSITION: the MLB feed's own
venue.fieldInfo.roofType field (confirmed via a live probe) is the SAME
static per-venue roof type already in `stadiums.roof_type` -- MLB does not
publish whether a retractable roof was actually open or closed on a specific
historical date via any free endpoint. games.roof is therefore set to the
static type (open / retractable / dome), same 3 values as stadiums.roof_type,
extended from schema_v1.sql's original 2-value comment ("open/closed/dome")
because "closed" would be an invented per-game claim this loader cannot back.
  - roof_type == 'dome': no API calls at all (matches scripts/fetch_weather.py's
    existing dome-skip convention) -- weather_available = FALSE, every weather
    column NULL.
  - roof_type == 'retractable': weather IS still fetched and reported (same
    precedent as fetch_weather.py, which fetches and flags the ambiguity via
    a note rather than blanking the block) -- weather_available follows the
    normal temp_f/wind_speed_mph-resolved rule below.
  - roof_type == 'open': normal.

WIND_EFFECT: derived directly from the MLB feed's own free-text wind
condition (e.g. "Out To RF", "In From CF", "L To R", "R To L", "Varies",
"Calm") via a small documented phrase map -- this is MLB's own OBSERVED
game-time wind characterization, arguably more authoritative than deriving it
from a forecast-hour wind vector + a park's (partly estimated) CF bearing the
way fetch_weather.py's live path must. An unrecognized phrase logs a warning
and leaves wind_effect NULL rather than guessing.

weather_available = True only when BOTH temp_f and wind_speed_mph were
resolved from the MLB feed (the two INPUT_CONTRACT load-bearing numeric
fields) -- a resolvable temp/wind pair with an unmapped wind_effect phrase
still counts as available (matches INPUT_CONTRACT: individual sub-fields may
be null within an available block; the model treats an unset wind_effect as
no additional information, same honesty principle as `cf_bearing_est`
fallbacks in fetch_weather.py).

Idempotent: this is an UPDATE against existing games rows (games rows are
created by scripts/load_games.py) keyed by game_id -- re-running just
refreshes the same rows. Games not yet is_final are skipped (nothing to
report at game time for a game that hasn't been played).

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_weather.py --season 2024
    python scripts/load_weather.py --start 2024-06-14 --end 2024-06-16  # smoke test
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_weather.py --season 2024

Requires: docs/db/schema_v1_4.sql applied, scripts/load_stadiums.py already
run, and scripts/load_games.py already run for the target range.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg2
import requests
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).parent))
from load_games import TEAM_ABBR, MLB_API_BASE  # reused, not re-implemented
from tz_util import ET

DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

# MLB feed's own free-text wind characterization -> the fixed INPUT_CONTRACT
# wind_effect vocabulary (out_to_lf/cf/rf, in_from_lf/cf/rf, cross, calm).
# Matched case-insensitively against the phrase AFTER the "N mph, " prefix.
# Unrecognized phrases are logged and left None -- never guessed.
_WIND_PHRASE_MAP = {
    "out to lf": "out_to_lf", "out to left": "out_to_lf",
    "out to cf": "out_to_cf", "out to center": "out_to_cf",
    "out to rf": "out_to_rf", "out to right": "out_to_rf",
    "in from lf": "in_from_lf", "in from left": "in_from_lf",
    "in from cf": "in_from_cf", "in from center": "in_from_cf",
    "in from rf": "in_from_rf", "in from right": "in_from_rf",
    "l to r": "cross", "r to l": "cross",
    "left to right": "cross", "right to left": "cross",
    "calm": "calm", "none": "calm",
}
_WIND_SPEED_RE = re.compile(r"(\d+(?:\.\d+)?)\s*mph", re.IGNORECASE)


def parse_wind(wind_str):
    """'7 mph, Out To RF' -> (7.0, 'out_to_rf'). Unrecognized phrase -> (speed, None)."""
    if not wind_str:
        return None, None
    m = _WIND_SPEED_RE.search(wind_str)
    speed = float(m.group(1)) if m else None
    phrase = wind_str.split(",", 1)[1].strip().lower() if "," in wind_str else ""
    effect = _WIND_PHRASE_MAP.get(phrase)
    if phrase and effect is None:
        print(f"    NOTE: unrecognized MLB wind phrase '{phrase}' (from '{wind_str}') -- wind_effect left NULL")
    return speed, effect


def get_json(url, retries=3, backoff=3.0):
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            print(f"    ERROR: HTTP {e.code} for {url}")
            return None
        except urllib.error.URLError as e:
            if attempt < retries:
                time.sleep(backoff * attempt)
            else:
                print(f"    ERROR: connection failed for {url} -- {e.reason}")
                return None


# ─────────────────────────────────────────────────────────────────────────────
# gamePk recovery -- games (schema_v1.sql) only stores game_id, not gamePk.
# Re-fetch the schedule and rebuild the exact same game_id construction
# scripts/load_games.py uses, this time keeping gamePk too.
# ─────────────────────────────────────────────────────────────────────────────
def fetch_gamepks(start: date, end: date) -> dict:
    """{game_id: gamePk} for every regular-season game in [start, end]."""
    url = (
        f"{MLB_API_BASE}/schedule?sportId=1"
        f"&startDate={start.isoformat()}&endDate={end.isoformat()}&hydrate=venue"
    )
    sched = get_json(url) or {}
    out = {}
    for day in sched.get("dates", []):
        for g in day.get("games", []):
            if g.get("gameType") != "R":
                continue
            away_id = g["teams"]["away"]["team"]["id"]
            home_id = g["teams"]["home"]["team"]["id"]
            away, home = TEAM_ABBR.get(away_id), TEAM_ABBR.get(home_id)
            if not away or not home:
                continue
            slate = g["officialDate"]
            dh_flag = g.get("gameNumber", 1) if g.get("doubleHeader", "N") != "N" else 0
            gid = f"{slate}-{away}-{home}"
            if dh_flag == 2:
                gid = f"{gid}-G2"
            out[gid] = g["gamePk"]
    return out


def fetch_game_feed(game_pk):
    url = f"{MLB_API_BASE.replace('/v1', '/v1.1')}/game/{game_pk}/feed/live"
    return get_json(url)


# ─────────────────────────────────────────────────────────────────────────────
# Open-Meteo historical archive -- one batched call per (venue, date range)
# ─────────────────────────────────────────────────────────────────────────────
def fetch_archive(lat, lon, start: date, end: date, retries=3):
    params = {
        "latitude": lat, "longitude": lon,
        "start_date": start.isoformat(), "end_date": end.isoformat(),
        "hourly": "relativehumidity_2m,dewpoint_2m,surface_pressure,winddirection_10m",
        "timezone": "America/New_York",  # matches fetch_weather.py's convention:
                                          # target-hour strings are built in ET
                                          # regardless of the park's true tz.
    }
    for attempt in range(retries):
        try:
            resp = requests.get(ARCHIVE_URL, params=params, timeout=60)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            if attempt == retries - 1:
                print(f"    ERROR: Open-Meteo archive failed for ({lat},{lon}) {start}..{end} -- {e}")
                return None
            time.sleep(5)


def extract_archive_hour(archive, target_et_hour_str):
    if not archive:
        return {}
    hourly = archive.get("hourly", {})
    times = hourly.get("time", [])
    try:
        idx = times.index(target_et_hour_str)
    except ValueError:
        return {}

    def safe_get(key):
        arr = hourly.get(key, [])
        return arr[idx] if idx < len(arr) else None

    humidity = safe_get("relativehumidity_2m")
    dewpoint = safe_get("dewpoint_2m")
    pressure = safe_get("surface_pressure")
    wind_from = safe_get("winddirection_10m")
    return {
        "humidity_pct": round(humidity) if humidity is not None else None,
        "dew_point_f": round(dewpoint, 1) if dewpoint is not None else None,
        "pressure_hpa": round(pressure, 1) if pressure is not None else None,
        "wind_from_deg": round(wind_from) if wind_from is not None else None,
    }


UPDATE = """
UPDATE games SET
    temp_f = %(temp_f)s, wind_speed_mph = %(wind_speed_mph)s, wind_effect = %(wind_effect)s,
    roof = %(roof)s, weather_available = %(weather_available)s,
    humidity_pct = %(humidity_pct)s, pressure_hpa = %(pressure_hpa)s,
    dew_point_f = %(dew_point_f)s, precip_pct = %(precip_pct)s, wind_from_deg = %(wind_from_deg)s
WHERE game_id = %(game_id)s;
"""


def main():
    ap = argparse.ArgumentParser(description="Fill games weather columns for historical is_final games.")
    ap.add_argument("--season", type=int, help="e.g. 2024 (uses Mar 1 - Nov 15)")
    ap.add_argument("--start", help="YYYY-MM-DD (with --end)")
    ap.add_argument("--end", help="YYYY-MM-DD (with --start)")
    ap.add_argument("--sleep", type=float, default=0.2, help="Delay between MLB feed calls (seconds)")
    args = ap.parse_args()

    if args.season:
        start, end = date(args.season, 3, 1), min(date(args.season, 11, 15), date.today() - timedelta(days=1))
    elif args.start and args.end:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    else:
        ap.error("give either --season YYYY or both --start and --end")

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_weather] {start}..{end}  ->  {db_url.rsplit('@', 1)[-1]}")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM stadiums;")
            (n_stadiums,) = cur.fetchone()
        if n_stadiums == 0:
            print("[load_weather] ABORTING: stadiums table is empty. "
                  "Run scripts/load_stadiums.py first.")
            return 1

        with conn.cursor() as cur:
            cur.execute("SELECT venue_id, name, team, lat, lon, roof_type FROM stadiums;")
            stadium_by_team = {
                team: {"venue_id": vid, "name": name, "lat": float(lat), "lon": float(lon), "roof_type": roof}
                for vid, name, team, lat, lon, roof in cur.fetchall()
            }

        with conn.cursor() as cur:
            cur.execute(
                "SELECT game_id, slate_date, home_team, away_team FROM games "
                "WHERE is_final AND slate_date BETWEEN %s AND %s",
                (start, end),
            )
            games = cur.fetchall()
        print(f"[load_weather] {len(games)} final game(s) in range")
        if not games:
            print("[load_weather] nothing to do.")
            return 0

        print("[load_weather] recovering gamePk via schedule re-fetch...")
        gamepks = fetch_gamepks(start, end)
        print(f"[load_weather] {len(gamepks)} gamePk(s) resolved")

        # Open-Meteo archive: one batched call per (venue, season) actually
        # touched by this game range -- not per game.
        seasons_by_team = {}
        for game_id, slate_date, home_team, away_team in games:
            seasons_by_team.setdefault(home_team, set()).add(slate_date.year)

        archive_cache = {}  # (team, year) -> parsed archive json
        for team, years in seasons_by_team.items():
            stadium = stadium_by_team.get(team)
            if not stadium or stadium["roof_type"] == "dome":
                continue  # domes never call the weather APIs at all
            for year in years:
                yr_start = max(date(year, 3, 1), start)
                yr_end = min(date(year, 11, 15), end)
                print(f"[load_weather] Open-Meteo archive: {team} ({stadium['name']}) {yr_start}..{yr_end}")
                archive_cache[(team, year)] = fetch_archive(stadium["lat"], stadium["lon"], yr_start, yr_end)

        rows, no_gamepk, no_stadium, domes, feed_failures = [], 0, 0, 0, 0
        for i, (game_id, slate_date, home_team, away_team) in enumerate(games, 1):
            stadium = stadium_by_team.get(home_team)
            if not stadium:
                print(f"  [{game_id}] no stadiums row for team '{home_team}' -- skipped")
                no_stadium += 1
                continue

            row = {
                "game_id": game_id, "temp_f": None, "wind_speed_mph": None, "wind_effect": None,
                "roof": stadium["roof_type"], "weather_available": False,
                "humidity_pct": None, "pressure_hpa": None, "dew_point_f": None,
                "precip_pct": None, "wind_from_deg": None,
            }

            if stadium["roof_type"] == "dome":
                # No API calls at all -- matches fetch_weather.py's dome-skip
                # convention. weather_available stays False (honest: indoor,
                # not applicable), roof already set to 'dome' above.
                rows.append(row)
                domes += 1
                continue

            game_pk = gamepks.get(game_id)
            if not game_pk:
                print(f"  [{game_id}] gamePk not found in schedule re-fetch -- skipped")
                no_gamepk += 1
                rows.append(row)
                continue

            feed = fetch_game_feed(game_pk)
            time.sleep(args.sleep)
            weather = (feed or {}).get("gameData", {}).get("weather") or {}
            dt_str = (feed or {}).get("gameData", {}).get("datetime", {}).get("dateTime")

            temp_f = None
            if weather.get("temp") not in (None, ""):
                try:
                    temp_f = float(weather["temp"])
                except ValueError:
                    temp_f = None
            wind_speed_mph, wind_effect = parse_wind(weather.get("wind"))

            row["temp_f"] = temp_f
            row["wind_speed_mph"] = wind_speed_mph
            row["wind_effect"] = wind_effect
            row["weather_available"] = temp_f is not None and wind_speed_mph is not None

            if not feed:
                feed_failures += 1

            if dt_str:
                dt_utc = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                dt_et = dt_utc.astimezone(ET)
                target = dt_et.strftime("%Y-%m-%dT%H:00")
                archive = archive_cache.get((home_team, slate_date.year))
                row.update(extract_archive_hour(archive, target))
                # precip_pct deliberately left None -- see module docstring
                # (Open-Meteo's historical archive has no true probability field).

            rows.append(row)
            if i % 200 == 0:
                print(f"  ...{i}/{len(games)} processed")

        with conn, conn.cursor() as cur:
            execute_batch(cur, UPDATE, rows, page_size=500)

        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*), count(*) FILTER (WHERE weather_available), "
                "count(*) FILTER (WHERE roof = 'dome') FROM games "
                "WHERE is_final AND slate_date BETWEEN %s AND %s",
                (start, end),
            )
            total, avail, dome_count = cur.fetchone()

        print(f"\n[load_weather] done. {len(rows)} game(s) updated.")
        print(f"[load_weather] weather_available: {avail}/{total} in range "
              f"({dome_count} dome, {domes} skipped-dome this run, "
              f"{no_gamepk} no-gamePk, {no_stadium} no-stadium, {feed_failures} feed fetch failures)")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
