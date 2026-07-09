-- ============================================================================
-- AI CAPPER SIM — BACKTEST DATABASE SCHEMA v1.1  (PostgreSQL)
-- ----------------------------------------------------------------------------
-- Purely additive migration on top of schema_v1.sql. No DROP, no data loss.
--   Tier B: ALTER TABLE ... ADD COLUMN on hitter_stats_daily / pitcher_stats_daily
--   Tier C: two new per-pitch-grain, stat_date-keyed tables
--
-- Source for all new columns: Baseball Savant statcast_search CSV (free),
-- same event-level pull already used by scripts/load_statcast_daily.py.
-- Leakage rule unchanged: every value is cumulative THROUGH stat_date only.
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- Tier B: hitter_stats_daily additions  [FREE-NOW: Baseball Savant]
-- ---------------------------------------------------------------------------
ALTER TABLE hitter_stats_daily
    ADD COLUMN IF NOT EXISTS xba            NUMERIC(5,3),  -- estimated_ba_using_speedangle, PA-ending events
    ADD COLUMN IF NOT EXISTS xslg           NUMERIC(5,3),  -- estimated_slg_using_speedangle, PA-ending events
    ADD COLUMN IF NOT EXISTS avg_exit_velo  NUMERIC(5,2),  -- mean launch_speed over batted-ball events
    ADD COLUMN IF NOT EXISTS launch_angle   NUMERIC(5,2),  -- mean launch_angle over batted-ball events
    ADD COLUMN IF NOT EXISTS sweet_spot_pct NUMERIC(5,2),  -- % BBE with launch_angle in [8,32]
    ADD COLUMN IF NOT EXISTS chase_pct      NUMERIC(5,2),  -- swings at pitches outside zone / pitches outside zone
    ADD COLUMN IF NOT EXISTS whiff_pct      NUMERIC(5,2),  -- swinging strikes / swings
    ADD COLUMN IF NOT EXISTS swing_pct      NUMERIC(5,2),  -- swings / pitches seen
    ADD COLUMN IF NOT EXISTS contact_pct    NUMERIC(5,2);  -- (swings - whiffs) / swings

-- ---------------------------------------------------------------------------
-- Tier B: pitcher_stats_daily additions  [FREE-NOW: Baseball Savant]
--   csw_pct already exists (v1) -- not touched here.
-- ---------------------------------------------------------------------------
ALTER TABLE pitcher_stats_daily
    ADD COLUMN IF NOT EXISTS xba_allowed           NUMERIC(5,3),
    ADD COLUMN IF NOT EXISTS xslg_allowed          NUMERIC(5,3),
    ADD COLUMN IF NOT EXISTS xwoba_allowed         NUMERIC(5,3),
    ADD COLUMN IF NOT EXISTS barrel_pct_allowed    NUMERIC(5,2),
    ADD COLUMN IF NOT EXISTS hardhit_pct_allowed   NUMERIC(5,2),
    ADD COLUMN IF NOT EXISTS avg_exit_velo_allowed NUMERIC(5,2),
    ADD COLUMN IF NOT EXISTS extension            NUMERIC(4,2),  -- mean release_extension, all pitches
    ADD COLUMN IF NOT EXISTS release_height        NUMERIC(4,2),  -- mean release_pos_z
    ADD COLUMN IF NOT EXISTS release_side           NUMERIC(4,2),  -- mean release_pos_x
    ADD COLUMN IF NOT EXISTS avg_spin              NUMERIC(6,1),  -- mean release_spin_rate
    ADD COLUMN IF NOT EXISTS h_break              NUMERIC(5,2),  -- mean pfx_x (feet, Savant raw units)
    ADD COLUMN IF NOT EXISTS v_break              NUMERIC(5,2),  -- mean pfx_z (feet, Savant raw units)
    ADD COLUMN IF NOT EXISTS xwoba_vs_lhb          NUMERIC(5,3),
    ADD COLUMN IF NOT EXISTS xwoba_vs_rhb          NUMERIC(5,3),
    ADD COLUMN IF NOT EXISTS barrel_pct_vs_lhb     NUMERIC(5,2),
    ADD COLUMN IF NOT EXISTS barrel_pct_vs_rhb     NUMERIC(5,2);

-- ---------------------------------------------------------------------------
-- Tier C: pitch_arsenal_daily  [FREE-NOW: Baseball Savant]  — AS-OF snapshot
--   One row per (pitcher, date, pitch_type) = cumulative season line for that
--   pitch type THROUGH that date.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitch_arsenal_daily (
    pitcher_id  BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    pitch_type  TEXT   NOT NULL,             -- FF / SI / SL / CH / CU / FC / ...
    usage_pct   NUMERIC(5,2),                -- this pitch_type's share of pitcher's total pitches, as-of
    velocity    NUMERIC(5,2),                -- mean release_speed, this pitch_type, as-of
    spin        NUMERIC(6,1),                -- mean release_spin_rate, this pitch_type, as-of
    h_break     NUMERIC(5,2),                -- mean pfx_x, this pitch_type, as-of
    v_break     NUMERIC(5,2),                -- mean pfx_z, this pitch_type, as-of
    run_value   NUMERIC(7,2),                -- sum(-delta_run_exp) this pitch_type, as-of (pitcher-perspective; documented approximation, not Savant's proprietary formula)
    pitches     INTEGER,                     -- count backing this row, for downstream small-sample filtering
    PRIMARY KEY (pitcher_id, stat_date, pitch_type)
);
CREATE INDEX IF NOT EXISTS idx_pitch_arsenal_date ON pitch_arsenal_daily (stat_date);

-- ---------------------------------------------------------------------------
-- Tier C: batter_vs_pitchtype_daily  [FREE-NOW: Baseball Savant]  — AS-OF
--   Highest-value new table: one row per (batter, date, pitch_type) =
--   cumulative season line for that batter's performance vs that pitch type
--   THROUGH that date.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS batter_vs_pitchtype_daily (
    batter_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    pitch_type  TEXT   NOT NULL,
    run_value   NUMERIC(7,2),                -- sum(delta_run_exp) vs this pitch_type, as-of (batter-perspective)
    xwoba       NUMERIC(5,3),                -- PA-weighted estimated_woba_using_speedangle vs this pitch_type
    slg         NUMERIC(5,3),                -- actual SLG vs this pitch_type (total_bases / AB), derived from `events`
    whiff_pct   NUMERIC(5,2),                -- swinging strikes / swings vs this pitch_type
    chase_pct   NUMERIC(5,2),                -- swings outside zone / pitches outside zone vs this pitch_type
    pitches     INTEGER,                     -- count backing this row
    PRIMARY KEY (batter_id, stat_date, pitch_type)
);
CREATE INDEX IF NOT EXISTS idx_batter_vs_pitchtype_date ON batter_vs_pitchtype_daily (stat_date);

COMMIT;

-- ============================================================================
-- LEAKAGE GUARD (unchanged from v1): any backtest join MUST filter these
-- tables with stat_date <= games.stats_through_date. Tier B/C rows follow the
-- exact same as-of-date cumulative-through-date discipline as Tier A.
-- ============================================================================
