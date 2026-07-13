-- ============================================================================
-- AI CAPPER SIM — BACKTEST DATABASE SCHEMA v1.3  (PostgreSQL)  ADDITIVE ONLY
-- ----------------------------------------------------------------------------
-- Purely additive migration on top of schema_v1/v1_1/v1_2. No DROP, no data
-- loss: ALTER TABLE ... ADD COLUMN IF NOT EXISTS only.
--
-- Adds hitter batted-ball TYPE and SPRAY distribution to hitter_stats_daily,
-- as-of-date cumulative through stat_date (same leakage convention as every
-- other column in this table).
--
-- Source: Baseball Savant statcast_search event CSV, same free pull already
-- used by scripts/load_statcast_daily.py -- filled by the NEW
-- scripts/load_batted_ball_daily.py (not load_statcast_daily.py, which is a
-- separate concurrently-running load and must not be touched/re-run here).
-- ============================================================================

BEGIN;

ALTER TABLE hitter_stats_daily
    ADD COLUMN IF NOT EXISTS gb_pct    NUMERIC(5,2),  -- % of BBE classified ground_ball
    ADD COLUMN IF NOT EXISTS fb_pct    NUMERIC(5,2),  -- % of BBE classified fly_ball
    ADD COLUMN IF NOT EXISTS ld_pct    NUMERIC(5,2),  -- % of BBE classified line_drive
    ADD COLUMN IF NOT EXISTS popup_pct NUMERIC(5,2),  -- % of BBE classified popup
    ADD COLUMN IF NOT EXISTS pull_pct  NUMERIC(5,2),  -- % of BBE hit to the batter's pull side
    ADD COLUMN IF NOT EXISTS oppo_pct  NUMERIC(5,2),  -- % of BBE hit to the batter's opposite field
    ADD COLUMN IF NOT EXISTS cent_pct  NUMERIC(5,2);  -- % of BBE hit up the middle

COMMIT;

-- ============================================================================
-- gb/fb/ld/popup_pct: Savant's own `bb_type` field per batted-ball event
-- (ground_ball / line_drive / fly_ball / popup) -- a direct categorical
-- field, not derived/approximated.
--
-- pull/cent/oppo_pct: spray direction is NOT a direct Savant field -- derived
-- from hit coordinates (hc_x, hc_y) via the spray-angle formula documented
-- and used publicly across baseball-analytics tooling (e.g. Bill Petti's
-- Statcast-CSV research notes, reused by the baseballr / pybaseball
-- communities):
--     spray_angle_deg = atan((hc_x - 125.42) / (198.27 - hc_y)) * 180/pi * 0.75
-- then bucketed relative to batter handedness (`stand`):
--     RHH: spray_angle <= -15 -> pull (LF side), >= 15 -> oppo (RF side), else cent
--     LHH: spray_angle >=  15 -> pull (RF side), <= -15 -> oppo (LF side), else cent
-- This is a documented public-domain formula/approximation, not a Savant-
-- native field -- see scripts/load_batted_ball_daily.py's module docstring
-- for the smoke-test that validates the sign convention against a known
-- pull-heavy hitter before any bulk load.
-- ============================================================================
