# Backtest Database — local Postgres

Single shared historical store all models backtest against. Runs in Docker on the
owner's Windows 11 machine. Timezone is US Eastern (canonical slate date).

**DB ground truth:** `docs/db/schema_current.sql` is the authoritative, flattened
current shape (the consolidation of `schema_v1.sql` + `schema_v1_1..v1_4.sql`
migrations). Read `schema_current.sql` + this README together as the source of
truth for what exists; the numbered files are kept as migration history.

## One-time setup

1. Install **Docker Desktop** for Windows (if not already): https://www.docker.com/products/docker-desktop/
   Confirm it's running: `docker version` should print a Server section.
2. (Optional) set a password — create a `.env` file in the repo root:
   ```
   POSTGRES_PASSWORD=something_local
   ```
   If omitted, it defaults to `capper_local` (fine for a local-only DB).
3. From the repo root:
   ```
   docker compose up -d
   ```
   On first start the empty volume is initialised and `docs/db/schema_v1.sql`
   is auto-applied — the 11 tables are created for you.

## Verify

```
docker exec -it capper_pg psql -U capper -d capper_sim -c "\dt"
```
Expect 20 tables + 2 views (per `schema_current.sql`): games, players,
hitter_stats_daily, pitcher_stats_daily, lineups, pitch_data, bullpen_usage,
odds, predictions, simulations, postmortems, pitch_arsenal_daily,
batter_vs_pitchtype_daily, pitcher_counts_daily, hitter_counts_daily, stadiums,
park_factors, team_statcast_daily, game_starters, batter_appearances; views
pitcher_counts_windowable, hitter_counts_windowable. (Base 11 came from
schema_v1.sql; the rest from the v1_1..v1_6 migrations, all flattened into
schema_current.sql.)

## Connection string (for Python loaders)

```
postgresql://capper:capper_local@localhost:5432/capper_sim
```

## Important notes

- **Schema is auto-applied ONLY on first init** of an empty volume. If you edit
  `schema_v1.sql` later, apply the change manually or `docker compose down -v`
  (which DESTROYS all data) and bring it back up.
- **`down` keeps data, `down -v` deletes it.** The named volume `capper_pgdata`
  is where everything lives.
- **Leakage rule (non-negotiable):** every backtest join filters stat tables with
  `WHERE stat_date <= games.stats_through_date`. See the guard note at the bottom
  of `schema_current.sql` and `docs/INPUT_CONTRACT.md`. Also: `park_factors`
  joins on `year = <games season> - 1` (never current season); `games` RESULT
  columns and `odds` are never prediction features.
- **Empty by design:** the `odds` table and historical pick-time `lineups.captured_at`
  timing stay empty until the paid historical feed is sourced. Never fabricate rows.
