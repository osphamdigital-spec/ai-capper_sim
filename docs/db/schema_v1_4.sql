-- ============================================================================
-- AI CAPPER SIM — BACKTEST DATABASE SCHEMA v1.4  (PostgreSQL)  ADDITIVE ONLY
-- ----------------------------------------------------------------------------
-- Purely additive migration on top of schema_v1/v1_1/v1_2/v1_3. No DROP, no
-- data loss: ALTER TABLE ... ADD COLUMN IF NOT EXISTS / CREATE TABLE IF NOT
-- EXISTS only.
--
-- Four FREE-source additions, all from MLB Stats API / Baseball Savant /
-- Open-Meteo — NOT FanGraphs (a concurrent owner-run FanGraphs fetch is in
-- progress; this migration and its loaders never touch fetch_fangraphs_daily.py
-- / load_fangraphs_from_files.py / their tables):
--   1. games — new weather columns (Open-Meteo historical archive fields the
--      original temp_f/wind_speed_mph/wind_effect/roof didn't cover).
--   2. stadiums — static physical venue reference (hand-curated, not scraped
--      per game — fed by scripts/load_stadiums.py).
--   3. park_factors — per-year, per-split Savant park factors (fed by
--      scripts/load_park_factors.py).
--   4. team_statcast_daily — as-of cumulative team-level Statcast batted-ball
--      profile (fed by scripts/load_team_statcast_daily.py).
--
-- LEAKAGE (park_factors, critical — see docs/INPUT_CONTRACT.md): a season's
-- GAMES must map to the PRIOR year's park factors, never the current season —
-- a 2026 factor computed from the full 2026 season includes games later in
-- 2026 than the one being predicted, which is leakage even though "park
-- factor" sounds like static context. This table stores factors keyed by
-- their OWN actual year (year=2023 really is the 2023 factor); the
-- prior-year mapping (2024 games -> year=2023 row, 2025 games -> year=2024,
-- 2026 games -> year=2025) happens at feature-build/query time, not in this
-- table's shape. Never join park_factors.year = games year directly.
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- games additions  [FREE-NOW: Open-Meteo historical archive]
--   temp_f, wind_speed_mph, wind_effect, roof already exist (schema_v1.sql).
--   These are the additional Open-Meteo archive fields fetch_weather.py (the
--   live/forecast path) already computes for the live slate; this migration
--   adds the columns so the backtest loader (scripts/load_weather.py) can
--   store the same shape for historical dates.
-- ---------------------------------------------------------------------------
ALTER TABLE games
    ADD COLUMN IF NOT EXISTS humidity_pct  NUMERIC(5,2),  -- relative humidity at game hour, %
    ADD COLUMN IF NOT EXISTS pressure_hpa  NUMERIC(6,1),  -- surface pressure at game hour, hPa
    ADD COLUMN IF NOT EXISTS dew_point_f   NUMERIC(5,1),  -- dew point at game hour, °F
    ADD COLUMN IF NOT EXISTS precip_pct    NUMERIC(5,2),  -- precipitation probability at game hour, %
    ADD COLUMN IF NOT EXISTS wind_from_deg SMALLINT;      -- met convention: direction wind blows FROM, 0=N/90=E
                                                            -- (raw evidence only; wind_effect is still the
                                                            -- model-facing derived label per INPUT_CONTRACT)

-- ---------------------------------------------------------------------------
-- stadiums  [CURATED, NOT SCRAPED]  — static physical reference, one row per
--   venue. Source/vintage documented in scripts/load_stadiums.py's docstring
--   (MLB Stats API /api/v1/venues, hydrate=location,fieldInfo, pulled once and
--   hardcoded — this data does not change season to season, so there is no
--   per-run fetch dependency).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stadiums (
    venue_id        INTEGER PRIMARY KEY,        -- MLB Stats API venue id
    name            TEXT NOT NULL,
    team            TEXT NOT NULL,               -- canonical team abbr (matches games.home_team)
    lat             NUMERIC(9,6),
    lon             NUMERIC(9,6),
    elevation_ft    INTEGER,
    lf_ft           SMALLINT,                    -- left field distance, feet
    cf_ft           SMALLINT,                    -- center field distance, feet
    rf_ft           SMALLINT,                    -- right field distance, feet
    wall_height_lf_ft NUMERIC(4,1),               -- NULL where no free source has it (documented per-row)
    wall_height_cf_ft NUMERIC(4,1),
    wall_height_rf_ft NUMERIC(4,1),
    orientation_deg SMALLINT,                    -- home plate -> center field compass bearing, 0=N/90=E
    roof_type       TEXT                          -- open / retractable / dome (MLB API fieldInfo.roofType, lowercased)
);

-- ---------------------------------------------------------------------------
-- park_factors  [FREE-NOW: Baseball Savant statcast-park-factors leaderboard]
--   Per (year, venue, condition, bat_side). condition splits FanGraphs/Savant
--   both support: all / open / closed / day / night. bat_side: all / L / R.
--   index_woba is Savant's wOBA-based park index (100 = neutral), pf_runs/
--   pf_hr are the run/HR factor equivalents (also 100=neutral on Savant's own
--   scale, NOT pre-divided to a 1.00-neutral multiplier here — that unit
--   conversion, same as fetch_park_factors.py's /100.0 step, happens at
--   feature-build time when park_factors is joined against games, matching
--   the existing games.park_factor_runs/hr multiplicative convention).
--
--   LEAKAGE: see the module-level note above — a games row's slate year must
--   join here on year = <that games row's season> - 1, NEVER its own season.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS park_factors (
    year        SMALLINT NOT NULL,
    venue       TEXT NOT NULL,                   -- venue name, as Savant reports it
    condition   TEXT NOT NULL,                   -- all / open / closed / day / night
    bat_side    TEXT NOT NULL,                   -- all / L / R
    pf_runs     NUMERIC(6,2),                    -- Savant's own 100=neutral runs factor
    pf_hr       NUMERIC(6,2),                    -- Savant's own 100=neutral HR factor
    index_woba  NUMERIC(6,2),                    -- Savant's own 100=neutral wOBA index
    PRIMARY KEY (year, venue, condition, bat_side)
);
CREATE INDEX IF NOT EXISTS idx_park_factors_year ON park_factors (year);

-- ---------------------------------------------------------------------------
-- team_statcast_daily  [FREE-NOW: Baseball Savant statcast_search event CSV]
--   AS-OF cumulative team-level batted-ball profile, one row per
--   (team, stat_date, side). side='bat' = this team's OFFENSE as of stat_date;
--   side='pitch' = this team's PITCHING/fielding-against profile as of
--   stat_date. Same as-of-date cumulative-through-date leakage convention as
--   every other *_daily table in this schema.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS team_statcast_daily (
    team          TEXT   NOT NULL,               -- canonical team abbr (matches games.home_team)
    stat_date     DATE   NOT NULL,
    side          TEXT   NOT NULL,               -- 'bat' or 'pitch'
    barrel_pct    NUMERIC(5,2),
    hardhit_pct   NUMERIC(5,2),
    avg_exit_velo NUMERIC(5,2),
    gb_pct        NUMERIC(5,2),
    fb_pct        NUMERIC(5,2),
    ld_pct        NUMERIC(5,2),
    popup_pct     NUMERIC(5,2),
    PRIMARY KEY (team, stat_date, side)
);
CREATE INDEX IF NOT EXISTS idx_team_statcast_date ON team_statcast_daily (stat_date);

COMMIT;

-- ============================================================================
-- LEAKAGE GUARD (unchanged principle from v1/v1_1/v1_2/v1_3):
--   games weather columns: game-time values only (see scripts/load_weather.py
--   docstring) -- never a post-game summary.
--   team_statcast_daily: any backtest join MUST filter with
--       WHERE stat_date <= games.stats_through_date
--   park_factors: any backtest join MUST use
--       WHERE year = <games row's season year> - 1
--   stadiums: static reference, no date dimension, exempt by construction
--   (same reasoning already documented for the FanGraphs-independent static
--   park-factors text file in fetch_park_factors.py).
-- ============================================================================
