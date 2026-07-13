-- ============================================================================
-- schema_v1_5.sql -- game_starters (confirmed starting-pitcher identity)
-- ----------------------------------------------------------------------------
-- Additive migration. Closes a gap found building scripts/feature_engine.py
-- (Phase B, four-layer v2 re-authoring): pitcher_stats_daily has per-player
-- cumulative stats by date, but nothing maps "game X, team Y -> starting
-- pitcher player_id" for historical games. Every away_sp_*/home_sp_* feature
-- in docs/FEATURE_CONTRACT_v2.md needs that identity to join the right
-- pitcher's row out of pitcher_stats_daily.
--
-- LEAKAGE: this table stores IDENTITY ONLY (which player started), a fact
-- known pre-game in real life (starters are announced) -- storing it here,
-- even though it is derived from a post-game boxscore, is not a leak. The
-- starter's STATS still come from pitcher_stats_daily WHERE
-- stat_date <= games.stats_through_date, same as any other pitcher feature.
--
-- SOURCE: same boxscore convention already used in scripts/load_bullpen_usage.py
-- (teams.{home,away}.pitchers[0] is always the starter) -- that loader reads
-- the same boxscore payload and discards index 0 (it only wants relievers);
-- scripts/load_game_starters.py keeps index 0 instead of discarding it.
-- ============================================================================

CREATE TABLE IF NOT EXISTS game_starters (
    game_id     TEXT   NOT NULL REFERENCES games(game_id),
    team        TEXT   NOT NULL,                    -- home / away
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    PRIMARY KEY (game_id, team)
);
