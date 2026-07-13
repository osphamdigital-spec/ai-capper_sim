-- ============================================================================
-- schema_v1_6.sql -- batter_appearances (point-in-time hitter roster)
-- ----------------------------------------------------------------------------
-- Additive migration. Closes a lookahead gap found in scripts/feature_engine.py
-- (Phase B review): team-level hitter aggregates were joining via players.team,
-- which is each player's CURRENT team snapshot -- for a game played mid-season
-- before a trade, that join would silently pull the player's LATER team,
-- poisoning the Layer 3 training set with information from the future.
--
-- batter_appearances(game_id, team, player_id) records who actually appeared
-- at the plate for which team in which PAST game -- a per-game, dated roster
-- fact. feature_engine resolves a team's hitter set for game G as-of
-- stats_through_date by looking at batter_appearances from games strictly
-- BEFORE G's slate_date (a trailing window), never from G's own box score
-- (that would leak the target game's actual lineup).
--
-- SOURCE: boxscore teams.{home,away}.batters (every player who appeared at
-- the plate, including PH/PR substitutes) -- same boxscore payload already
-- fetched by load_bullpen_usage.py / load_game_starters.py.
-- ============================================================================

CREATE TABLE IF NOT EXISTS batter_appearances (
    game_id     TEXT   NOT NULL REFERENCES games(game_id),
    team        TEXT   NOT NULL,                    -- home / away
    player_id   BIGINT NOT NULL REFERENCES players(player_id),
    PRIMARY KEY (game_id, team, player_id)
);
CREATE INDEX IF NOT EXISTS idx_batter_appearances_team ON batter_appearances (team, player_id);
