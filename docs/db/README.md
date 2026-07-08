# Backtest Database — local Postgres

Single shared historical store all models backtest against. Runs in Docker on the
owner's Windows 11 machine. Timezone is US Eastern (canonical slate date).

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
Expect 11 tables: games, players, hitter_stats_daily, pitcher_stats_daily,
lineups, pitch_data, bullpen_usage, odds, predictions, simulations, postmortems.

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
  of `schema_v1.sql` and `docs/INPUT_CONTRACT.md`.
- **Empty by design:** the `odds` table and historical pick-time `lineups.captured_at`
  timing stay empty until the paid historical feed is sourced. Never fabricate rows.
