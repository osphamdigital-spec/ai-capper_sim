#!/usr/bin/env python
"""
scripts/load_stadiums.py

LOADER 1 of 4 (schema_v1_4.sql backfill) -- populates the static `stadiums`
reference table. MUST RUN FIRST: scripts/load_weather.py and
scripts/load_park_factors.py both need stadiums.lat/lon/elevation_ft (weather)
and stadiums.name (park-factor venue-name join).

CURATED, NOT SCRAPED. This data does not change season to season (fence
distances/lat-lon/roof type are effectively static across a backtest's date
range), so there is no per-run fetch dependency -- the dict below is a
one-time, hand-verified snapshot, hardcoded as constants, not fetched live.

SOURCE / VINTAGE:
  - venue_id, name, team, lat, lon, elevation_ft, lf_ft, cf_ft, rf_ft,
    roof_type: MLB Stats API `/api/v1/teams?sportId=1` (team -> venue.id) +
    `/api/v1/venues?venueIds=...&hydrate=location,fieldInfo` (venue detail),
    pulled 2026-07-10. elevation_ft = location.elevation (already feet).
    roof_type is fieldInfo.roofType lowercased (open / retractable / dome).
  - lf_ft / rf_ft: fieldInfo's own "left"/"right" true-distance fields when
    published; several parks (flagged _LINE_FALLBACK below) don't publish a
    separate left/right value distinct from the foul line, so this falls
    back to leftLine/rightLine for that side only -- a real MLB-published
    number, just the foul-line distance rather than a distinct "left/right
    field" depth. Not fabricated either way.
  - orientation_deg (home plate -> center field compass bearing): reused
    unchanged from scripts/fetch_weather.py's CF_BEARINGS table (same
    module-documented provenance there: verified for Wrigley/Coors against
    multiple independent published sources; every other park is a documented
    ESTIMATE pending verification against Andrew Clem / Seamheads -- see that
    file's own comments). None = dome (Tropicana Field; wind geometry N/A).
  - wall_height_*_ft: NOT populated -- no free MLB Stats API field publishes
    outfield wall heights, and this repo does not fabricate a value. Left
    NULL for every venue; a future paid/curated source could fill this in
    without any schema change.

Idempotent: ON CONFLICT (venue_id) DO UPDATE, so re-running just refreshes
the same 30 rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_stadiums.py
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_stadiums.py
"""

import os

import psycopg2
from psycopg2.extras import execute_batch

DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

# Sides where fieldInfo had no distinct "left"/"right" field, so lf_ft/rf_ft
# below is the foul-line distance (leftLine/rightLine), not a separate true
# left/right-field depth -- documented per (venue_id, side), not silently.
_LINE_FALLBACK = {
    2:    {"rf"},               # Oriole Park -- no "right"
    4:    {"lf", "rf"},         # Rate Field -- no "left"/"right"
    5:    {"rf"},               # Progressive Field -- no "right"
    7:    set(),                 # Kauffman -- both published
    12:   set(),                 # Tropicana -- both published
    14:   {"lf", "rf"},         # Rogers Centre
    17:   {"lf", "rf"},         # Wrigley Field
    22:   {"lf", "rf"},         # Dodger Stadium
    31:   {"rf"},               # PNC Park -- no "right"
    32:   {"lf", "rf"},         # American Family Field
    680:  {"lf", "rf"},         # T-Mobile Park
    2392: {"lf", "rf"},         # Daikin Park (Houston)
    2394: {"lf", "rf"},         # Comerica Park
    2395: {"lf", "rf"},         # Oracle Park
    2529: {"lf", "rf"},         # Sutter Health Park
    2602: {"lf", "rf"},         # Great American Ball Park
    2680: {"lf", "rf"},         # Petco Park
    2889: {"lf", "rf"},         # Busch Stadium
    3289: set(),                 # Citi Field -- both published
    3309: {"lf", "rf"},         # Nationals Park
    3312: {"lf", "rf"},         # Target Field
    3313: {"lf", "rf"},         # Yankee Stadium
    4169: {"lf", "rf"},         # loanDepot park
    4705: {"rf"},               # Truist Park -- no "right"
    5325: {"lf", "rf"},         # Globe Life Field
}

# venue_id -> curated fields. team = canonical abbr matching games.home_team
# (same TEAM_ABBR convention as scripts/load_games.py / build_backtest_dataset.py).
STADIUMS = {
    2529: {"name": "Sutter Health Park", "team": "ATH", "lat": 38.579940, "lon": -121.512460,
           "elevation_ft": 24, "lf_ft": 330, "cf_ft": 403, "rf_ft": 325,
           "orientation_deg": 45, "roof_type": "open"},
    4705: {"name": "Truist Park", "team": "ATL", "lat": 33.890672, "lon": -84.467641,
           "elevation_ft": 1001, "lf_ft": 375, "cf_ft": 400, "rf_ft": 325,
           "orientation_deg": 250, "roof_type": "open"},
    15:   {"name": "Chase Field", "team": "AZ", "lat": 33.445302, "lon": -112.066687,
           "elevation_ft": 1086, "lf_ft": 376, "cf_ft": 407, "rf_ft": 376,
           "orientation_deg": 348, "roof_type": "retractable"},
    2:    {"name": "Oriole Park at Camden Yards", "team": "BAL", "lat": 39.283787, "lon": -76.621689,
           "elevation_ft": 33, "lf_ft": 363, "cf_ft": 410, "rf_ft": 318,
           "orientation_deg": 325, "roof_type": "open"},
    3:    {"name": "Fenway Park", "team": "BOS", "lat": 42.346456, "lon": -71.097441,
           "elevation_ft": 21, "lf_ft": 379, "cf_ft": 420, "rf_ft": 302,
           "orientation_deg": 37, "roof_type": "open"},
    17:   {"name": "Wrigley Field", "team": "CHC", "lat": 41.948171, "lon": -87.655503,
           "elevation_ft": 595, "lf_ft": 355, "cf_ft": 400, "rf_ft": 353,
           "orientation_deg": 43, "roof_type": "open"},
    4:    {"name": "Rate Field", "team": "CHW", "lat": 41.830000, "lon": -87.634167,
           "elevation_ft": 595, "lf_ft": 330, "cf_ft": 400, "rf_ft": 335,
           "orientation_deg": 337, "roof_type": "open"},
    2602: {"name": "Great American Ball Park", "team": "CIN", "lat": 39.097389, "lon": -84.506611,
           "elevation_ft": 535, "lf_ft": 328, "cf_ft": 404, "rf_ft": 325,
           "orientation_deg": 290, "roof_type": "open"},
    5:    {"name": "Progressive Field", "team": "CLE", "lat": 41.495861, "lon": -81.685255,
           "elevation_ft": 653, "lf_ft": 370, "cf_ft": 405, "rf_ft": 325,
           "orientation_deg": 322, "roof_type": "open"},
    19:   {"name": "Coors Field", "team": "COL", "lat": 39.756042, "lon": -104.994136,
           "elevation_ft": 5190, "lf_ft": 390, "cf_ft": 415, "rf_ft": 375,
           "orientation_deg": 42, "roof_type": "open"},
    2394: {"name": "Comerica Park", "team": "DET", "lat": 42.339115, "lon": -83.048695,
           "elevation_ft": 600, "lf_ft": 345, "cf_ft": 420, "rf_ft": 330,
           "orientation_deg": 340, "roof_type": "open"},
    2392: {"name": "Daikin Park", "team": "HOU", "lat": 29.756967, "lon": -95.355509,
           "elevation_ft": 45, "lf_ft": 315, "cf_ft": 409, "rf_ft": 326,
           "orientation_deg": 314, "roof_type": "retractable"},
    7:    {"name": "Kauffman Stadium", "team": "KC", "lat": 39.051567, "lon": -94.480483,
           "elevation_ft": 856, "lf_ft": 364, "cf_ft": 410, "rf_ft": 364,
           "orientation_deg": 5, "roof_type": "open"},
    1:    {"name": "Angel Stadium", "team": "LAA", "lat": 33.800190, "lon": -117.882400,
           "elevation_ft": 151, "lf_ft": 347, "cf_ft": 396, "rf_ft": 348,
           "orientation_deg": 290, "roof_type": "open"},
    22:   {"name": "UNIQLO Field at Dodger Stadium", "team": "LAD", "lat": 34.073680, "lon": -118.240530,
           "elevation_ft": 515, "lf_ft": 330, "cf_ft": 395, "rf_ft": 330,
           "orientation_deg": 352, "roof_type": "open"},
    4169: {"name": "loanDepot park", "team": "MIA", "lat": 25.777962, "lon": -80.219518,
           "elevation_ft": 10, "lf_ft": 344, "cf_ft": 407, "rf_ft": 335,
           "orientation_deg": 310, "roof_type": "retractable"},
    32:   {"name": "American Family Field", "team": "MIL", "lat": 43.028380, "lon": -87.970990,
           "elevation_ft": 597, "lf_ft": 344, "cf_ft": 400, "rf_ft": 345,
           "orientation_deg": 353, "roof_type": "retractable"},
    3312: {"name": "Target Field", "team": "MIN", "lat": 44.981829, "lon": -93.277891,
           "elevation_ft": 828, "lf_ft": 339, "cf_ft": 404, "rf_ft": 328,
           "orientation_deg": 319, "roof_type": "open"},
    3289: {"name": "Citi Field", "team": "NYM", "lat": 40.757530, "lon": -73.845592,
           "elevation_ft": 10, "lf_ft": 358, "cf_ft": 408, "rf_ft": 370,
           "orientation_deg": 349, "roof_type": "open"},
    3313: {"name": "Yankee Stadium", "team": "NYY", "lat": 40.829195, "lon": -73.926498,
           "elevation_ft": 55, "lf_ft": 318, "cf_ft": 408, "rf_ft": 314,
           "orientation_deg": 23, "roof_type": "open"},
    2681: {"name": "Citizens Bank Park", "team": "PHI", "lat": 39.905391, "lon": -75.167170,
           "elevation_ft": 20, "lf_ft": 369, "cf_ft": 401, "rf_ft": 369,
           "orientation_deg": 325, "roof_type": "open"},
    31:   {"name": "PNC Park", "team": "PIT", "lat": 40.446904, "lon": -80.005753,
           "elevation_ft": 780, "lf_ft": 389, "cf_ft": 399, "rf_ft": 320,
           "orientation_deg": 318, "roof_type": "open"},
    2680: {"name": "Petco Park", "team": "SD", "lat": 32.707861, "lon": -117.157278,
           "elevation_ft": 23, "lf_ft": 336, "cf_ft": 396, "rf_ft": 322,
           "orientation_deg": 299, "roof_type": "open"},
    680:  {"name": "T-Mobile Park", "team": "SEA", "lat": 47.591333, "lon": -122.332510,
           "elevation_ft": 10, "lf_ft": 331, "cf_ft": 405, "rf_ft": 327,
           "orientation_deg": 8, "roof_type": "retractable"},
    2395: {"name": "Oracle Park", "team": "SF", "lat": 37.778383, "lon": -122.389448,
           "elevation_ft": 0, "lf_ft": 339, "cf_ft": 391, "rf_ft": 309,
           "orientation_deg": 95, "roof_type": "open"},
    2889: {"name": "Busch Stadium", "team": "STL", "lat": 38.622567, "lon": -90.192867,
           "elevation_ft": 460, "lf_ft": 336, "cf_ft": 400, "rf_ft": 335,
           "orientation_deg": 323, "roof_type": "open"},
    12:   {"name": "Tropicana Field", "team": "TB", "lat": 27.767778, "lon": -82.652500,
           "elevation_ft": 15, "lf_ft": 370, "cf_ft": 404, "rf_ft": 370,
           "orientation_deg": None, "roof_type": "dome"},
    5325: {"name": "Globe Life Field", "team": "TEX", "lat": 32.747299, "lon": -97.081818,
           "elevation_ft": 545, "lf_ft": 329, "cf_ft": 407, "rf_ft": 326,
           "orientation_deg": 331, "roof_type": "retractable"},
    14:   {"name": "Rogers Centre", "team": "TOR", "lat": 43.641550, "lon": -79.389150,
           "elevation_ft": 270, "lf_ft": 328, "cf_ft": 404, "rf_ft": 328,
           "orientation_deg": 344, "roof_type": "retractable"},
    3309: {"name": "Nationals Park", "team": "WAS", "lat": 38.872861, "lon": -77.007501,
           "elevation_ft": 35, "lf_ft": 336, "cf_ft": 402, "rf_ft": 335,
           "orientation_deg": 36, "roof_type": "open"},
}

UPSERT = """
INSERT INTO stadiums (
    venue_id, name, team, lat, lon, elevation_ft, lf_ft, cf_ft, rf_ft,
    wall_height_lf_ft, wall_height_cf_ft, wall_height_rf_ft,
    orientation_deg, roof_type
) VALUES (
    %(venue_id)s, %(name)s, %(team)s, %(lat)s, %(lon)s, %(elevation_ft)s,
    %(lf_ft)s, %(cf_ft)s, %(rf_ft)s, NULL, NULL, NULL,
    %(orientation_deg)s, %(roof_type)s
)
ON CONFLICT (venue_id) DO UPDATE SET
    name = EXCLUDED.name, team = EXCLUDED.team, lat = EXCLUDED.lat, lon = EXCLUDED.lon,
    elevation_ft = EXCLUDED.elevation_ft, lf_ft = EXCLUDED.lf_ft, cf_ft = EXCLUDED.cf_ft,
    rf_ft = EXCLUDED.rf_ft, orientation_deg = EXCLUDED.orientation_deg,
    roof_type = EXCLUDED.roof_type;
"""


def rows():
    for venue_id, fields in STADIUMS.items():
        row = dict(fields)
        row["venue_id"] = venue_id
        yield row


def main():
    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_stadiums] {len(STADIUMS)} curated venues  ->  {db_url.rsplit('@', 1)[-1]}")

    conn = psycopg2.connect(db_url)
    try:
        with conn, conn.cursor() as cur:
            execute_batch(cur, UPSERT, list(rows()), page_size=50)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM stadiums;")
            (total,) = cur.fetchone()
            cur.execute(
                "SELECT venue_id, name, team, elevation_ft, roof_type FROM stadiums "
                "WHERE team IN ('COL', 'TB') ORDER BY team;"
            )
            sanity = cur.fetchall()
        print(f"[load_stadiums] done. stadiums table now: {total} rows.")
        print("[load_stadiums] sanity check (Coors elevation, Tropicana dome):")
        for venue_id, name, team, elev, roof in sanity:
            print(f"  {team}: {name} (venue_id={venue_id}) elevation_ft={elev} roof_type={roof}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
