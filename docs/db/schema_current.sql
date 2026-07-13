-- ============================================================================
-- AI CAPPER SIM — BACKTEST DATABASE SCHEMA (CURRENT / FLATTENED)  PostgreSQL
-- ----------------------------------------------------------------------------
-- SINGLE SOURCE OF TRUTH for the live DB shape. This file is the flattened
-- consolidation of the incremental migrations, in dependency order:
--     schema_v1.sql    (base 11 tables)
--   + schema_v1_1.sql  (Savant Tier-B cols on hitter/pitcher_stats_daily;
--                        pitch_arsenal_daily, batter_vs_pitchtype_daily)
--   + schema_v1_2.sql  (hitter/pitcher_counts_daily + windowable views)
--   + schema_v1_3.sql  (hitter batted-ball type + spray cols)
--   + schema_v1_4.sql  (games weather cols; stadiums; park_factors;
--                        team_statcast_daily)
--   + schema_v1_5.sql  (game_starters -- confirmed starting-pitcher identity)
--   + schema_v1_6.sql  (batter_appearances -- point-in-time hitter roster)
-- If you change the DB, change THIS file and re-flatten; keep the numbered
-- migrations as history. Re-generated 2026-07-12.
--
-- CURRENT OBJECTS: 20 tables + 2 views.
--   tables: games, players, hitter_stats_daily, pitcher_stats_daily, lineups,
--     pitch_data, bullpen_usage, odds, predictions, simulations, postmortems,
--     pitch_arsenal_daily, batter_vs_pitchtype_daily, pitcher_counts_daily,
--     hitter_counts_daily, stadiums, park_factors, team_statcast_daily,
--     game_starters, batter_appearances
--   views: pitcher_counts_windowable, hitter_counts_windowable
--
-- CORE PRINCIPLE (docs/INPUT_CONTRACT.md): AS-OF-DATE snapshots only. A game on
--   2024-05-15 may only ever read stats stamped <= 2024-05-14. Every stat table
--   is keyed by (entity, date). RESULT columns on `games` are LABELS, never
--   features. `odds` never touches the prediction (Layer 4 only).
--
-- DATA SOURCE LEGEND:
--   [FREE-NOW]  MLB Stats API / Baseball Savant / FanGraphs / Open-Meteo
--   [CURRENTLY-UNAVAILABLE]  sportsbook odds + historical pick-time lineup
--     timing (created now, populated later; NEVER fabricate rows).
--
-- Timezone: all game_date / slate_date are US EASTERN (canonical slate date).
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- games  [FREE-NOW: MLB Stats API + Open-Meteo]  — the historical learning spine
--   RESULT columns (home_score/away_score/winner/total_runs/is_final) are
--   TRAINING LABELS ONLY — never usable as prediction features.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS games (
    game_id            TEXT PRIMARY KEY,            -- '{date}-{away}-{home}', ET date
    slate_date         DATE NOT NULL,               -- canonical ET slate date
    stats_through_date DATE NOT NULL,               -- leakage cutoff = slate_date - 1
    doubleheader       SMALLINT NOT NULL DEFAULT 0, -- 0 single / 1 g1 / 2 g2
    home_team          TEXT NOT NULL,
    away_team          TEXT NOT NULL,
    stadium            TEXT,
    park_factor_runs   NUMERIC(5,3),                -- prior-season/multi-year ONLY (never current season)
    park_factor_hr     NUMERIC(5,3),
    roof               TEXT,                         -- open / closed / dome
    -- weather recorded AT GAME TIME (never a post-game summary)
    temp_f             SMALLINT,
    wind_speed_mph     SMALLINT,
    wind_effect        TEXT,                         -- out_to_lf / out_to_rf / in / cross / calm
    weather_available  BOOLEAN NOT NULL DEFAULT TRUE,
    humidity_pct       NUMERIC(5,2),                 -- [v1_4] rel humidity at game hour, %
    pressure_hpa       NUMERIC(6,1),                 -- [v1_4] surface pressure at game hour, hPa
    dew_point_f        NUMERIC(5,1),                 -- [v1_4] dew point at game hour, °F
    precip_pct         NUMERIC(5,2),                 -- [v1_4] precip probability at game hour, %
    wind_from_deg      SMALLINT,                     -- [v1_4] met convention, 0=N/90=E (raw; wind_effect is model-facing)
    -- RESULT (filled after final; NULL until then) — LABELS ONLY
    home_score         SMALLINT,
    away_score         SMALLINT,
    winner             TEXT,                         -- home / away, NULL until final
    total_runs         SMALLINT,
    is_final           BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT games_cutoff_ok CHECK (stats_through_date < slate_date)
);
CREATE INDEX IF NOT EXISTS idx_games_slate_date ON games (slate_date);

-- ---------------------------------------------------------------------------
-- players  [FREE-NOW: MLB Stats API]  — static identity only
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS players (
    player_id   BIGINT PRIMARY KEY,                 -- MLBAM id
    name        TEXT NOT NULL,
    team        TEXT,
    position    TEXT,
    bat_hand    CHAR(1),                            -- L / R / S
    pitch_hand  CHAR(1)
);

-- ---------------------------------------------------------------------------
-- hitter_stats_daily  [FREE-NOW: FanGraphs + Baseball Savant]  — AS-OF snapshot
--   One row per (player, date) = cumulative season line THROUGH that date.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hitter_stats_daily (
    player_id      BIGINT NOT NULL REFERENCES players(player_id),
    stat_date      DATE   NOT NULL,                 -- valid as-of end of this date
    -- Tier A (v1)
    wrc_plus       NUMERIC(6,1),
    woba           NUMERIC(5,3),
    xwoba          NUMERIC(5,3),
    iso            NUMERIC(5,3),
    bb_pct         NUMERIC(5,2),
    k_pct          NUMERIC(5,2),
    barrel_pct     NUMERIC(5,2),
    hardhit_pct    NUMERIC(5,2),
    sprint_speed   NUMERIC(5,2),                    -- CURRENTLY-UNAVAILABLE: expect NULL
    pa             INTEGER,
    -- Savant Tier B (v1_1)
    xba            NUMERIC(5,3),
    xslg           NUMERIC(5,3),
    avg_exit_velo  NUMERIC(5,2),
    launch_angle   NUMERIC(5,2),
    sweet_spot_pct NUMERIC(5,2),
    chase_pct      NUMERIC(5,2),
    whiff_pct      NUMERIC(5,2),
    swing_pct      NUMERIC(5,2),
    contact_pct    NUMERIC(5,2),
    -- Batted-ball type + spray (v1_3)
    gb_pct         NUMERIC(5,2),
    fb_pct         NUMERIC(5,2),
    ld_pct         NUMERIC(5,2),
    popup_pct      NUMERIC(5,2),
    pull_pct       NUMERIC(5,2),
    oppo_pct       NUMERIC(5,2),
    cent_pct       NUMERIC(5,2),
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_hitter_daily_date ON hitter_stats_daily (stat_date);

-- ---------------------------------------------------------------------------
-- pitcher_stats_daily  [FREE-NOW: FanGraphs + Baseball Savant]  — AS-OF snapshot
--   siera / stuff_plus are season-cumulative only (NOT windowable).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitcher_stats_daily (
    player_id             BIGINT NOT NULL REFERENCES players(player_id),
    stat_date             DATE   NOT NULL,
    -- Tier A (v1)
    era                   NUMERIC(5,2),
    fip                   NUMERIC(5,2),
    xfip                  NUMERIC(5,2),
    siera                 NUMERIC(5,2),
    stuff_plus            NUMERIC(6,1),
    csw_pct               NUMERIC(5,2),
    k_pct                 NUMERIC(5,2),
    bb_pct                NUMERIC(5,2),
    k_bb_pct              NUMERIC(5,2),
    gb_pct                NUMERIC(5,2),
    velocity              NUMERIC(5,2),
    ip                    NUMERIC(6,1),
    gs                    INTEGER,
    -- Savant contact-allowed (v1_1)
    xba_allowed           NUMERIC(5,3),
    xslg_allowed          NUMERIC(5,3),
    xwoba_allowed         NUMERIC(5,3),
    barrel_pct_allowed    NUMERIC(5,2),
    hardhit_pct_allowed   NUMERIC(5,2),
    avg_exit_velo_allowed NUMERIC(5,2),
    -- Release / movement (v1_1)
    extension             NUMERIC(4,2),
    release_height        NUMERIC(4,2),
    release_side          NUMERIC(4,2),
    avg_spin              NUMERIC(6,1),
    h_break               NUMERIC(5,2),             -- mean pfx_x (feet, Savant raw)
    v_break               NUMERIC(5,2),             -- mean pfx_z (feet, Savant raw)
    -- Platoon splits (v1_1)
    xwoba_vs_lhb          NUMERIC(5,3),
    xwoba_vs_rhb          NUMERIC(5,3),
    barrel_pct_vs_lhb     NUMERIC(5,2),
    barrel_pct_vs_rhb     NUMERIC(5,2),
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_pitcher_daily_date ON pitcher_stats_daily (stat_date);

-- ---------------------------------------------------------------------------
-- lineups  [FREE-NOW live: MLB Stats API] / [CURRENTLY-UNAVAILABLE historical timing]
--   captured_at (pick-time ordering for past dates) is the unavailable gap:
--   box-score order != pick-time order. Historical lineups are NOT
--   leakage-safe for backtest until that timing feed exists.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS lineups (
    game_id       TEXT NOT NULL REFERENCES games(game_id),
    team          TEXT NOT NULL,                    -- home / away
    batting_order SMALLINT NOT NULL,                -- 1..9
    player_id     BIGINT NOT NULL REFERENCES players(player_id),
    position      TEXT,
    captured_at   TIMESTAMPTZ,                      -- when this lineup was known (leakage-critical)
    PRIMARY KEY (game_id, team, batting_order)
);

-- ---------------------------------------------------------------------------
-- pitch_data  [FREE-NOW: Baseball Savant]  — large; per-pitch events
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
-- pitch_arsenal_daily  [FREE-NOW: Baseball Savant]  (v1_1)  — AS-OF
--   One row per (pitcher, date, pitch_type) = cumulative season line for that
--   pitch type THROUGH that date.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitch_arsenal_daily (
    pitcher_id  BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    pitch_type  TEXT   NOT NULL,                    -- FF / SI / SL / CH / CU / FC / ...
    usage_pct   NUMERIC(5,2),
    velocity    NUMERIC(5,2),
    spin        NUMERIC(6,1),
    h_break     NUMERIC(5,2),
    v_break     NUMERIC(5,2),
    run_value   NUMERIC(7,2),                       -- sum(-delta_run_exp), pitcher-perspective (documented approximation)
    pitches     INTEGER,                            -- count backing this row (small-sample filter)
    PRIMARY KEY (pitcher_id, stat_date, pitch_type)
);
CREATE INDEX IF NOT EXISTS idx_pitch_arsenal_date ON pitch_arsenal_daily (stat_date);

-- ---------------------------------------------------------------------------
-- batter_vs_pitchtype_daily  [FREE-NOW: Baseball Savant]  (v1_1)  — AS-OF
--   One row per (batter, date, pitch_type) = cumulative season line for that
--   batter vs that pitch type THROUGH that date. Highest-value matchup table.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS batter_vs_pitchtype_daily (
    batter_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    pitch_type  TEXT   NOT NULL,
    run_value   NUMERIC(7,2),                       -- sum(delta_run_exp), batter-perspective
    xwoba       NUMERIC(5,3),
    slg         NUMERIC(5,3),
    whiff_pct   NUMERIC(5,2),
    chase_pct   NUMERIC(5,2),
    pitches     INTEGER,
    PRIMARY KEY (batter_id, stat_date, pitch_type)
);
CREATE INDEX IF NOT EXISTS idx_batter_vs_pitchtype_date ON batter_vs_pitchtype_daily (stat_date);

-- ---------------------------------------------------------------------------
-- pitcher_counts_daily  [FREE-NOW: FanGraphs daily]  (v1_2)
--   RAW CUMULATIVE COUNTS through stat_date. ip_outs stored as OUTS (IP*3) so
--   any trailing window = plain subtraction. fb/gb/ld often NULL (rate-only src).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitcher_counts_daily (
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    tbf         INTEGER,
    ip_outs     INTEGER,
    k           INTEGER,
    bb          INTEGER,
    hr          INTEGER,
    h           INTEGER,
    r           INTEGER,
    er          INTEGER,
    hbp         INTEGER,
    fb          INTEGER,
    gb          INTEGER,
    ld          INTEGER,
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_pitcher_counts_date ON pitcher_counts_daily (stat_date);

-- ---------------------------------------------------------------------------
-- hitter_counts_daily  [FREE-NOW: FanGraphs daily]  (v1_2)  — RAW CUMULATIVE
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hitter_counts_daily (
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    pa          INTEGER,
    ab          INTEGER,
    h           INTEGER,
    doubles     INTEGER,
    triples     INTEGER,
    hr          INTEGER,
    r           INTEGER,
    rbi         INTEGER,
    bb          INTEGER,
    so          INTEGER,
    hbp         INTEGER,
    sb          INTEGER,
    cs          INTEGER,
    sf          INTEGER,
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_hitter_counts_date ON hitter_counts_daily (stat_date);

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
-- stadiums  [CURATED static: MLB Stats API venues]  (v1_4)  — no date dimension
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stadiums (
    venue_id          INTEGER PRIMARY KEY,
    name              TEXT NOT NULL,
    team              TEXT NOT NULL,                -- canonical abbr (matches games.home_team)
    lat               NUMERIC(9,6),
    lon               NUMERIC(9,6),
    elevation_ft      INTEGER,
    lf_ft             SMALLINT,
    cf_ft             SMALLINT,
    rf_ft             SMALLINT,
    wall_height_lf_ft NUMERIC(4,1),                 -- NULL where no free source has it
    wall_height_cf_ft NUMERIC(4,1),
    wall_height_rf_ft NUMERIC(4,1),
    orientation_deg   SMALLINT,                     -- home plate -> CF bearing, 0=N/90=E
    roof_type         TEXT                          -- open / retractable / dome
);

-- ---------------------------------------------------------------------------
-- park_factors  [FREE-NOW: Baseball Savant]  (v1_4)  — per (year,venue,condition,bat_side)
--   LEAKAGE: join on year = <games season> - 1, NEVER the current season.
--   Savant 100=neutral scale (/100 to multiplier at feature-build time).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS park_factors (
    year        SMALLINT NOT NULL,
    venue       TEXT NOT NULL,
    condition   TEXT NOT NULL,                      -- all / open / closed / day / night
    bat_side    TEXT NOT NULL,                      -- all / L / R
    pf_runs     NUMERIC(6,2),
    pf_hr       NUMERIC(6,2),
    index_woba  NUMERIC(6,2),
    PRIMARY KEY (year, venue, condition, bat_side)
);
CREATE INDEX IF NOT EXISTS idx_park_factors_year ON park_factors (year);

-- ---------------------------------------------------------------------------
-- team_statcast_daily  [FREE-NOW: Baseball Savant]  (v1_4)  — AS-OF team profile
--   side='bat' = offense as-of; side='pitch' = pitching/against as-of.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS team_statcast_daily (
    team          TEXT   NOT NULL,                  -- canonical abbr
    stat_date     DATE   NOT NULL,
    side          TEXT   NOT NULL,                  -- 'bat' or 'pitch'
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

-- ---------------------------------------------------------------------------
-- game_starters  [FREE-NOW: MLB Stats API boxscore]  (v1_5)  — confirmed
--   starting-pitcher identity per (game, team). IDENTITY ONLY (leakage-safe by
--   construction -- starters are known pre-game in real life); the starter's
--   STATS still join from pitcher_stats_daily WHERE stat_date <= stats_through_date.
--   Source: boxscore teams.{home,away}.pitchers[0] (same convention as
--   bullpen_usage's relief-line extraction, which discards index 0 -- this
--   table is what keeps it).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS game_starters (
    game_id     TEXT   NOT NULL REFERENCES games(game_id),
    team        TEXT   NOT NULL,                    -- home / away
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    PRIMARY KEY (game_id, team)
);

-- ---------------------------------------------------------------------------
-- batter_appearances  [FREE-NOW: MLB Stats API boxscore]  (v1_6)  — point-in-time
--   hitter roster: who appeared at the plate for which team in which PAST game.
--   Resolves team-level hitter aggregates for a game AS-OF stats_through_date
--   from games strictly BEFORE the target game's slate_date (trailing window)
--   -- never from the target game's own box score (that would leak its lineup)
--   and never from players.team (a current-team snapshot, lookahead-prone
--   across mid-season trades).
--   Source: boxscore teams.{home,away}.batters (every plate appearance,
--   including PH/PR substitutes).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS batter_appearances (
    game_id     TEXT   NOT NULL REFERENCES games(game_id),
    team        TEXT   NOT NULL,                    -- home / away
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    PRIMARY KEY (game_id, team, player_id)
);
CREATE INDEX IF NOT EXISTS idx_batter_appearances_team ON batter_appearances (team, player_id);

-- ---------------------------------------------------------------------------
-- odds  [CURRENTLY-UNAVAILABLE]  — Layer 4 ONLY; never touches the prediction.
--   Empty until a feed is sourced. NEVER fabricate rows.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS odds (
    game_id          TEXT NOT NULL REFERENCES games(game_id),
    captured_at      TIMESTAMPTZ NOT NULL,          -- opening vs closing distinguished by time
    book             TEXT,
    ml_home          INTEGER,
    ml_away          INTEGER,
    total_line       NUMERIC(4,1),
    total_over_odds  INTEGER,
    total_under_odds INTEGER,
    PRIMARY KEY (game_id, captured_at, book)
);

-- ---------------------------------------------------------------------------
-- predictions  [MODEL OUTPUT]  — one row per (game, model, method version)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS predictions (
    game_id            TEXT NOT NULL REFERENCES games(game_id),
    model              TEXT NOT NULL,               -- kimi/chatgpt/opus/gemini/deepseek/qwen/glm
    method_version     TEXT NOT NULL,               -- e.g. method1_v2 / method2_v2
    home_win_prob      NUMERIC(5,4),
    away_win_prob      NUMERIC(5,4),
    expected_home_runs NUMERIC(5,2),
    expected_away_runs NUMERIC(5,2),
    mean_total         NUMERIC(5,2),
    total_sd           NUMERIC(5,3),
    over_prob          NUMERIC(5,4),
    dispersion_verdict TEXT,                         -- OK / CAP / PASS
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (game_id, model, method_version)
);

-- ---------------------------------------------------------------------------
-- simulations  [MODEL OUTPUT]  — score distribution as JSONB (target of the
--   Layer 2 Monte-Carlo upgrade; enables F5 / team-total markets downstream)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS simulations (
    game_id            TEXT NOT NULL REFERENCES games(game_id),
    model              TEXT NOT NULL,
    method_version     TEXT NOT NULL,
    simulation_count   INTEGER,
    home_win_count     INTEGER,
    away_win_count     INTEGER,
    score_distribution JSONB,                        -- {"4-3": 8200, "5-2": 7100, ...}
    PRIMARY KEY (game_id, model, method_version)
);

-- ---------------------------------------------------------------------------
-- postmortems  [AI FEEDBACK]  — advisory tags only; never verdicts injected back
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS postmortems (
    id                     BIGSERIAL PRIMARY KEY,
    game_id                TEXT REFERENCES games(game_id),
    model                  TEXT,
    error_type             TEXT,                     -- variance / model_failure / feature_missing
    notes                  TEXT,
    feature_recommendation TEXT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- VIEWS (v1_2): trailing-window helper views. A trailing window for player P
-- through date D over N days = cum(D) - cum(nearest stat_date <= D-N). Pick the
-- nearest EARLIER snapshot for the D-N side — never a later one (leakage).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW pitcher_counts_windowable AS
SELECT
    player_id, stat_date, tbf, ip_outs,
    ROUND(ip_outs / 3.0, 1)                                            AS ip,
    k, bb, hr, fb, gb, ld,
    ROUND(9.0 * k  / NULLIF(ip_outs, 0) * 3, 2)                        AS k_per_9_cume,
    ROUND(9.0 * bb / NULLIF(ip_outs, 0) * 3, 2)                        AS bb_per_9_cume,
    ROUND(100.0 * k / NULLIF(tbf, 0) - 100.0 * bb / NULLIF(tbf, 0), 2) AS k_bb_pct_cume,
    ROUND(100.0 * gb / NULLIF(gb + fb + ld, 0), 2)                     AS gb_pct_cume,
    ROUND(100.0 * fb / NULLIF(gb + fb + ld, 0), 2)                     AS fb_pct_cume,
    ROUND(100.0 * ld / NULLIF(gb + fb + ld, 0), 2)                     AS ld_pct_cume
FROM pitcher_counts_daily;

CREATE OR REPLACE VIEW hitter_counts_windowable AS
SELECT
    player_id, stat_date, pa, ab, h, doubles, triples, hr, bb, so,
    ROUND(100.0 * bb / NULLIF(pa, 0), 2)                              AS bb_pct_cume,
    ROUND(100.0 * so / NULLIF(pa, 0), 2)                              AS k_pct_cume,
    ROUND((h + bb + hbp)::NUMERIC / NULLIF(ab + bb + hbp + sf, 0), 3) AS obp_cume,
    ROUND((h + doubles + 2*triples + 3*hr)::NUMERIC / NULLIF(ab, 0), 3) AS slg_cume
FROM hitter_counts_daily;

COMMIT;

-- ============================================================================
-- LEAKAGE GUARD (application-level, mirrors INPUT_CONTRACT loader hard-fail):
--   * stat_date-keyed tables: every backtest join MUST filter
--         WHERE stat_date <= games.stats_through_date
--     and assert MAX(stat_date_touched) <= stats_through_date before building a
--     fire-time payload.
--   * park_factors: join on  year = <games row's season> - 1  (never own season).
--   * windowed counts: the D-N snapshot is the nearest EARLIER stat_date.
--   * games RESULT columns + odds are NEVER prediction features.
--   A silent leak is worse than a missing field.
-- ============================================================================
