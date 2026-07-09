-- ============================================================================
-- AI CAPPER SIM — BACKTEST DATABASE SCHEMA v1.2  (PostgreSQL)  ADDITIVE ONLY
-- ----------------------------------------------------------------------------
-- Purpose: FanGraphs daily-cumulative backfill. Two new RAW COUNTING tables
--   so any trailing window (last-14, last-30, arbitrary T) is a difference of
--   two cumulative-through-date snapshots: window_stat = cum(D) - cum(D-N).
--   The rate columns already on hitter_stats_daily / pitcher_stats_daily
--   (schema_v1.sql) are season-cumulative-through-date and unchanged here —
--   this file only ADDS tables/views, never drops or alters existing columns.
--
-- Fed by scripts/fetch_fangraphs_daily.py (owner, headed browser, Turnstile)
--   + scripts/load_fangraphs_from_files.py (this repo, no browser).
-- ============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- pitcher_counts_daily  [FREE-NOW: FanGraphs daily, owner-run fetch]
--   RAW CUMULATIVE COUNTING stats through stat_date (season-to-date, same
--   leakage convention as pitcher_stats_daily). ip_outs stored as OUTS
--   (integer, = true thirds of an inning) rather than FanGraphs' baseball-
--   notation IP string, specifically so trailing-window IP is a plain
--   subtraction (outs(D) - outs(D-N)) with no notation-decimal pitfalls.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pitcher_counts_daily (
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    tbf         INTEGER,           -- total batters faced, cumulative
    ip_outs     INTEGER,           -- cumulative outs recorded (IP * 3)
    k           INTEGER,           -- strikeouts, cumulative
    bb          INTEGER,           -- walks (unintentional + intentional), cumulative
    hr          INTEGER,           -- home runs allowed, cumulative
    h           INTEGER,           -- hits allowed, cumulative
    r           INTEGER,           -- runs allowed, cumulative
    er          INTEGER,           -- earned runs, cumulative
    hbp         INTEGER,           -- hit by pitch, cumulative
    fb          INTEGER,           -- fly balls allowed (batted-ball count), cumulative
    gb          INTEGER,           -- ground balls allowed, cumulative
    ld          INTEGER,           -- line drives allowed, cumulative
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_pitcher_counts_date ON pitcher_counts_daily (stat_date);

-- ---------------------------------------------------------------------------
-- hitter_counts_daily  [FREE-NOW: FanGraphs daily, owner-run fetch]
--   RAW CUMULATIVE COUNTING stats through stat_date (season-to-date).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hitter_counts_daily (
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    stat_date   DATE   NOT NULL,
    pa          INTEGER,           -- plate appearances, cumulative
    ab          INTEGER,           -- at-bats, cumulative
    h           INTEGER,           -- hits, cumulative
    doubles     INTEGER,           -- 2B, cumulative ("double" is a reserved-adjacent word; named explicitly)
    triples     INTEGER,           -- 3B, cumulative
    hr          INTEGER,           -- home runs, cumulative
    r           INTEGER,           -- runs scored, cumulative
    rbi         INTEGER,           -- runs batted in, cumulative
    bb          INTEGER,           -- walks (unintentional + intentional), cumulative
    so          INTEGER,           -- strikeouts, cumulative
    hbp         INTEGER,           -- hit by pitch, cumulative
    sb          INTEGER,           -- stolen bases, cumulative
    cs          INTEGER,           -- caught stealing, cumulative
    sf          INTEGER,           -- sac flies, cumulative
    PRIMARY KEY (player_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_hitter_counts_date ON hitter_counts_daily (stat_date);

-- ---------------------------------------------------------------------------
-- Stuff+ is a MODELED metric (FanGraphs' pitch-level model output), not a
-- counting stat -- it cannot be differenced into a trailing window the way
-- TBF/IP/K/BB/HR can. pitcher_stats_daily.stuff_plus (schema_v1.sql) already
-- exists and is filled with the SEASON-CUMULATIVE-THROUGH-DATE value only.
-- No table change needed here; this comment documents the constraint so a
-- future reader doesn't try to build a windowed Stuff+ view.
-- Same applies to SIERA (pitcher_stats_daily.siera): FanGraphs does not
-- expose the batted-ball-quality inputs SIERA needs at a windowable
-- granularity via this scrape, so windowed SIERA is NOT derivable here --
-- season SIERA (already filled) is fine, trailing-window SIERA is not built.
--
-- pitcher_counts_daily.fb/gb/ld are also frequently NULL in practice: the
-- FanGraphs leaderboard scrape (scripts/fetch_fangraphs_daily.py) only
-- exposes GB%/FB%/LD% as rates, with no reliable batted-balls-in-play count
-- to back the raw counts out of -- load_fangraphs_from_files.py leaves them
-- NULL rather than approximate, so gb_pct_cume/fb_pct_cume/ld_pct_cume below
-- will be NULL until/unless a source with raw batted-ball counts is added.
-- ---------------------------------------------------------------------------

-- ---------------------------------------------------------------------------
-- Windowed pitcher rate stats — computed by differencing two cumulative
-- snapshots per player: window(player, D, D-N) = cum(D) - cum(D-N).
-- Callers pass the pair of stat_dates as parameters; this view exposes the
-- per-date cumulative counts pre-joined to IP-in-innings so the caller's
-- subtraction only needs plain arithmetic, no notation conversion.
-- Trailing-window K/9, BB/9, K-BB%, LD%/GB%/FB% are direct ratios of the
-- differenced counts. Windowed xFIP additionally needs a league HR/FB
-- constant (documented below, same static-approximation convention as
-- scripts/fetch_bullpen.py's FIP_CONSTANT) since a true per-season league
-- rate would need a full-league aggregate this view doesn't compute.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW pitcher_counts_windowable AS
SELECT
    player_id,
    stat_date,
    tbf,
    ip_outs,
    ROUND(ip_outs / 3.0, 1)               AS ip,
    k,
    bb,
    hr,
    fb,
    gb,
    ld,
    ROUND(9.0 * k   / NULLIF(ip_outs, 0) * 3, 2)                 AS k_per_9_cume,
    ROUND(9.0 * bb  / NULLIF(ip_outs, 0) * 3, 2)                 AS bb_per_9_cume,
    ROUND(100.0 * k / NULLIF(tbf, 0) - 100.0 * bb / NULLIF(tbf, 0), 2) AS k_bb_pct_cume,
    ROUND(100.0 * gb / NULLIF(gb + fb + ld, 0), 2)               AS gb_pct_cume,
    ROUND(100.0 * fb / NULLIF(gb + fb + ld, 0), 2)               AS fb_pct_cume,
    ROUND(100.0 * ld / NULLIF(gb + fb + ld, 0), 2)               AS ld_pct_cume
FROM pitcher_counts_daily;

CREATE OR REPLACE VIEW hitter_counts_windowable AS
SELECT
    player_id,
    stat_date,
    pa,
    ab,
    h,
    doubles,
    triples,
    hr,
    bb,
    so,
    ROUND(100.0 * bb / NULLIF(pa, 0), 2) AS bb_pct_cume,
    ROUND(100.0 * so / NULLIF(pa, 0), 2) AS k_pct_cume,
    ROUND((h + bb + hbp)::NUMERIC / NULLIF(ab + bb + hbp + sf, 0), 3) AS obp_cume,
    ROUND((h + doubles + 2*triples + 3*hr)::NUMERIC / NULLIF(ab, 0), 3) AS slg_cume
FROM hitter_counts_daily;

COMMIT;

-- ============================================================================
-- HOW TO GET A TRAILING WINDOW (e.g. last-14 xFIP for player P through date D)
--
--   WITH a AS (SELECT * FROM pitcher_counts_daily WHERE player_id = :P AND stat_date = :D),
--        b AS (SELECT * FROM pitcher_counts_daily WHERE player_id = :P AND stat_date = :D - 14)
--   SELECT
--       (a.k - COALESCE(b.k,0))               AS k_14,
--       (a.bb - COALESCE(b.bb,0))              AS bb_14,
--       (a.hr - COALESCE(b.hr,0))              AS hr_14,
--       (a.ip_outs - COALESCE(b.ip_outs,0))    AS ip_outs_14,
--       ROUND(9.0*(a.k-COALESCE(b.k,0)) / NULLIF(a.ip_outs-COALESCE(b.ip_outs,0),0) * 3, 2) AS k_per_9_14,
--       -- xFIP formula, league HR/FB rate constant documented in
--       -- load_fangraphs_from_files.py (LEAGUE_HR_FB_PCT):
--       ROUND(
--         (13.0*(a.hr-COALESCE(b.hr,0)) -- HR replaced by league-average HR/FB*FB, see script
--          + 3.0*(a.bb-COALESCE(b.bb,0))
--          - 2.0*(a.k-COALESCE(b.k,0)))
--         / NULLIF((a.ip_outs-COALESCE(b.ip_outs,0))/3.0, 0)
--         + 3.10, 2)                            AS xfip_14_approx
--   FROM a, b;
--
-- If no row exists at exactly D-N (player didn't have a start that day), the
-- caller should pick the nearest EARLIER stat_date for b (LATERAL join /
-- ORDER BY stat_date DESC LIMIT 1 WHERE stat_date <= D-N) -- never a later
-- one, which would leak.
-- ============================================================================
