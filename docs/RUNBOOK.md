# RUNBOOK -- daily MLB slate

`--date` is ALWAYS the US Eastern slate date (YYYY-MM-DD), never local time.
Start BEFORE the earliest game's T-60 fire window (i.e. your evening AEST / US morning).
Started late, the watcher can't retroactively fire.

## 1. Refresh the backtest DB (once, before the fetch chain)
```
python scripts/refresh_daily_stats.py --start YYYY-MM-DD --end YYYY-MM-DD
```
Method 1 is now v2 (`run_method1_v2.py`) and reads its features from the leakage-safe
Postgres DB as-of `stats_through_date` (slate_date - 1). This brings the DB current for
now-finalized games up to that cutoff via the existing idempotent loaders (safe to
re-run). **Skipping this step does not crash the watcher** -- M1-v2 will fire on a
stale DB -- but its features will silently lag real games. Run it every slate day.

## 2. Fetch the slate (once, in the morning ET)
```
python scripts/fetch_all.py --sport mlb --date YYYY-MM-DD
```
This runs the whole fetch chain and ends with a readiness gate.

**STOP if it does not print `SLATE READY`.** NOT READY means at least one game has a
real gap (missing mlb_game_pk, or an unexpected neutral field) -- a game flagged this
way will never fire a pick. Fix it or exclude that game before starting the watcher;
do not proceed on NOT READY.

## 3. Start the watcher (leave running all day, own window, machine awake)
```
python -u scripts/run_lineup_watcher.py --sport mlb --date YYYY-MM-DD --poll-interval 60
```
Polls lineups -> fires each cluster at T-60 (Method 1 + Method 2 + consensus) ->
captures closing lines at T-5. Exits on its own once every game has started and resolved.

Optional flags:
- `--mock-m2-api` -- no-cost dry run of Method 2
- `--dry-run` -- just show clustering, no picks/no API

## 4. Grade (after all games are final -- next morning your time)
```
python scripts/grade_shadow_run.py --sport mlb --date YYYY-MM-DD
```
Three tracks (M1 / M2 / consensus) vs final scores. qwen is reported separately
(degenerate: M1==M2). CLV shows only for games whose closing line was captured.

## What step 2 runs internally (do NOT run these yourself)
fetch_odds.py -> fetch_teamstats.py -> fetch_pitchers.py -> fetch_team_offense_splits.py
-> fetch_park_factors.py -> fetch_bullpen.py -> fetch_weather.py -> fetch_umpires.py
-> readiness gate.

Deliberately NOT in the chain: fetch_lineups.py (watcher polls lineups itself) and
fetch_closing_odds.py (watcher fires it at T-5 per game).
