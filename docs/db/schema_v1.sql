-- ============================================================================
-- AI CAPPER SIM — BACKTEST DATABASE SCHEMA v1  (PostgreSQL)
-- ----------------------------------------------------------------------------
-- Purpose: single shared historical store all models backtest against.
-- Core principle (from docs/INPUT_CONTRACT.md): AS-OF-DATE snapshots only.
--   A game on 2024-05-15 may only ever read stats stamped <= 2024-05-14.
--   Season-final stats for an April game leak the future and fake edge.
--   Every stat table is keyed by (entity, date) so a backtest reconstructs
--   exactly "what we knew the morning of the game", never later.
--
-- DATA SOURCE LEGEND (see per-table notes):
--   [FREE-NOW]  loadable today  — MLB Stats API / Baseball Savant / FanGraphs
--   [PAID-GAP]  needs the paid historical feed Mark chose to source first
--               (historical betting lines + confirmed-lineup pick-time timing).
--               Table is created now, populated later. Never fabricate rows.
--
-- Timezone: all `game_date` / `slate_date` are US EASTERN (canonical slate date),
--   never local/AEST — matches docs/TIMEZONE_STANDARD.md.
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- games  [FREE-NOW: MLB Stats API]  — the historical learning spine
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS games (
    game_id            TEXT PRIMARY KEY,          -- '{date}-{away}-{home}', ET date
    slate_date         DATE NOT NULL,             -- canonical ET slate date
    stats_through_date DATE NOT NULL,             -- leakage cutoff = slate_date - 1
    doubleheader       SMALLINT NOT NULL DEFAULT 0, -- 0 single / 1 g1 / 2 g2
    home_team          TEXT NOT NULL,
    away_team          TEXT NOT NULL,
    stadium            TEXT,
    park_factor_runs   NUMERIC(5,3),              -- prior-season/multi-year ONLY (no current season)
    park_factor_hr     NUMERIC(5,3),
    roof               TEXT,                       -- open / closed / dome
    -- weather recorded AT GAME TIME (never post-game summary — leaks delay clues)
    temp_f             SMALLINT,
    wind_speed_mph     SMALLINT,
    wind_effect        TEXT,                       -- out_to_lf / out_to_rf / in / cross / calm
    weather_available  BOOLEAN NOT NULL DEFAULT TRUE,
    -- RESULT (filled after game final; NULL until then)
    home_score         SMALLINT,
    away_score         SMALLINT,
    winner             TEXT,                       -- home / away, NULL until final
    total_runs         SMALLINT,
    is_final           BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT games_cutoff_ok CHECK (stats_through_date < slate_date)
);
CREATE INDEX IF NOT EXISTS idx_games_slate_date ON games (slate_date);

-- ---------------------------------------------------------------------------
-- players  [FREE-NOW: MLB Stats API]  — static identity only
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS players (
    player_id   BIGINT PRIMARY KEY,               -- MLBAM id
    name        TEXT NOT NULL,
    team        TEXT,
    position    TEXT,
    bat_hand    CHAR(1),                           -- L / R / S
    pitch_hand  CHAR(1)
);

-- ---------------------------------------------------------------------------
-- hitter_stats_daily  [FREE-NOW: FanGraphs daily]  — AS-OF snapshot
--   One row per (player, date) = cumulative season line THROUGH that date.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hitter_stats_daily (
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,                   -- data is valid as-of end of this date
    wrc_plus    NUMERIC(6,1),
    woba        NUMERIC(5,3),
    xwoba       NUMERIC(5,3),
    iso         NUMERIC(5,3),
    bb_pct      NUMERIC(5,2),
    k_pct       NUMERIC(5,2),
    barrel_pct  NUMERIC(5,2),
    hardhit_pct NUMERIC(5,2),
    sprint_speed NUMERIC(5,2),
    pa          INTEGER,
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_hitter_daily_date ON hitter_stats_daily (stat_date);

-- ---------------------------------------------------------------------------
-- pitcher_stats_daily  [FREE-NOW: FanGraphs daily]  — AS-OF snapshot
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitcher_stats_daily (
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    era         NUMERIC(5,2),
    fip         NUMERIC(5,2),
    xfip        NUMERIC(5,2),
    siera       NUMERIC(5,2),
    stuff_plus  NUMERIC(6,1),
    csw_pct     NUMERIC(5,2),
    k_pct       NUMERIC(5,2),
    bb_pct      NUMERIC(5,2),
    k_bb_pct    NUMERIC(5,2),
    gb_pct      NUMERIC(5,2),
    velocity    NUMERIC(5,2),
    ip          NUMERIC(6,1),
    gs          INTEGER,
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_pitcher_daily_date ON pitcher_stats_daily (stat_date);

-- ---------------------------------------------------------------------------
-- lineups  [FREE-NOW going forward: MLB Stats API] / [PAID-GAP historical timing]
--   The confirmed batting order. Live: captured at lock. Historical pick-time
--   ordering for past dates is the paid gap — box-score order != pick-time order.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS lineups (
    game_id       TEXT NOT NULL REFERENCES games(game_id),
    team          TEXT NOT NULL,                   -- home / away
    batting_order SMALLINT NOT NULL,               -- 1..9
    player_id     BIGINT NOT NULL REFERENCES players(player_id),
    position      TEXT,
    captured_at   TIMESTAMPTZ,                     -- when this lineup was known (leakage-critical)
    PRIMARY KEY (game_id, team, batting_order)
);

-- ---------------------------------------------------------------------------
-- pitch_data  [FREE-NOW: Baseball Savant]  — large; enables arsenal matchup
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitch_data (
    id           BIGSERIAL PRIMARY KEY,
    game_id      TEXT   REFERENCES games(game_id),
    pitcher_id   BIGINT REFERENCES players(player_id),
    batter_id    BIGINT REFERENCES players(player_id),
    pitch_type   TEXT,
    velocity     NUMERIC(5,2),
    spin_rate    INTEGER,
    movement_x   NUMERIC(5,2),
    movement_z   NUMERIC(5,2),
    result       TEXT,
    exit_velo    NUMERIC(5,2),
    launch_angle NUMERIC(5,2)
);
CREATE INDEX IF NOT EXISTS idx_pitch_game ON pitch_data (game_id);
CREATE INDEX IF NOT EXISTS idx_pitch_matchup ON pitch_data (pitcher_id, batter_id);

-- ---------------------------------------------------------------------------
-- bullpen_usage  [FREE-NOW: MLB Stats API box scores]  — AS-OF fatigue
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bullpen_usage (
    game_id                 TEXT NOT NULL REFERENCES games(game_id),
    team                    TEXT NOT NULL,
    bullpen_ip_last_3d      NUMERIC(5,1),
    bullpen_ip_last_7d      NUMERIC(5,1),
    pen_era                 NUMERIC(5,2),
    pen_fip                 NUMERIC(5,2),
    available               BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (game_id, team)
);

-- ---------------------------------------------------------------------------
-- odds  [PAID-GAP]  — kept SEPARATE from predictions (CLAUDE.md: odds never
--   touch the model's reasoning; Layer B applies them after the fact).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS odds (
    game_id         TEXT NOT NULL REFERENCES games(game_id),
    captured_at     TIMESTAMPTZ NOT NULL,          -- opening vs closing distinguished by time
    book            TEXT,
    ml_home         INTEGER,
    ml_away         INTEGER,
    total_line      NUMERIC(4,1),
    total_over_odds INTEGER,
    total_under_odds INTEGER,
    PRIMARY KEY (game_id, captured_at, book)
);

-- ---------------------------------------------------------------------------
-- predictions  [MODEL OUTPUT]  — one row per (game, model, method version)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS predictions (
    game_id            TEXT NOT NULL REFERENCES games(game_id),
    model              TEXT NOT NULL,              -- kimi/chatgpt/opus/gemini/deepseek/qwen/glm
    method_version     TEXT NOT NULL,              -- e.g. method1_v1 / method2_v1 / method3_v1
    home_win_prob      NUMERIC(5,4),
    away_win_prob      NUMERIC(5,4),
    expected_home_runs NUMERIC(5,2),
    expected_away_runs NUMERIC(5,2),
    mean_total         NUMERIC(5,2),
    total_sd           NUMERIC(5,3),
    over_prob          NUMERIC(5,4),
    dispersion_verdict TEXT,                       -- OK / CAP / PASS
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (game_id, model, method_version)
);

-- ---------------------------------------------------------------------------
-- simulations  [MODEL OUTPUT]  — score distribution as JSONB
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simulations (
    game_id           TEXT NOT NULL REFERENCES games(game_id),
    model             TEXT NOT NULL,
    method_version    TEXT NOT NULL,
    simulation_count  INTEGER,
    home_win_count    INTEGER,
    away_win_count    INTEGER,
    score_distribution JSONB,                      -- {"4-3": 8200, "5-2": 7100, ...}
    PRIMARY KEY (game_id, model, method_version)
);

-- ---------------------------------------------------------------------------
-- postmortems  [AI FEEDBACK]  — tags only, no verdicts injected back into models
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS postmortems (
    id                     BIGSERIAL PRIMARY KEY,
    game_id                TEXT REFERENCES games(game_id),
    model                  TEXT,
    error_type             TEXT,                   -- variance / model_failure / feature_missing
    notes                  TEXT,
    feature_recommendation TEXT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMIT;

-- ============================================================================
-- LEAKAGE GUARD (application-level, mirrors INPUT_CONTRACT loader hard-fail):
--   Any backtest join MUST filter stat tables with:
--       WHERE stat_date <= games.stats_through_date
--   and assert MAX(stat_date_touched) <= stats_through_date before building a
--   fire-time payload. A silent leak is worse than a missing field.
-- ============================================================================
