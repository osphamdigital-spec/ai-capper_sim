# Backtest DB — Gap Audit / Coverage Report

**Date:** 2026-07-11
**DB:** `postgresql://capper:something_local@localhost:5432/capper_sim`
**Scope:** every table in the live schema, seasons 2024 / 2025 / 2026-to-date (2026-07-07, the
last date `games` has final results for).

Read before writing this: `docs/db/README.md`, `docs/db/schema_v1.sql` through `schema_v1_4.sql`,
`docs/INPUT_CONTRACT.md`, and every `scripts/load_*.py` + `fetch_fangraphs_daily.py`.

**Note on scope:** the request asked me to also read `schema_v1_5.sql` and audit
`hitter_splits_daily` / `pitcher_splits_daily`. Neither exists anywhere in this repo (no file,
no DB table, no script references them — checked `docs/db/`, `information_schema.tables`, and a
repo-wide grep). Treating this as work that hasn't landed yet rather than a gap in existing data.
Flagging so it isn't mistaken for something I silently skipped.

---

## Headline finding (read this first) — CORRECTED 2026-07-11

**An earlier version of this report blamed `qual=1` for the pitcher rate-stat coverage gap. That
diagnosis was wrong on the mechanism. The owner correctly identified the real cause: this repo's
pitcher fetch uses `stats=sta` (FanGraphs' Starting Pitching board), which excludes relief
pitchers by definition — it has nothing to do with `qual`.**

Corrected, empirically (re-diagnosed 2026-07-11, connected via Playwright CDP to the owner's
already-solved Chrome session, same 2024-06-15 date used in the original diagnosis):

| `stats=` board | `qual=1` rows | `qual=0` rows | Alex Vesia present? |
|---|---|---|---|
| `sta` (Starting Pitching — **what this repo fetches**) | 259 | 261 | **No** |
| `pit` (all pitching, starters + relievers) | 642 | 656 | **Yes** |
| `rel` (Relief Pitching) | 454 | 467 | **Yes** |

Two things this proves:

1. **`qual=1` vs `qual=0` makes only a ~1–2% difference at every board** (259→261, 642→656,
   454→467) — exactly consistent with "drop the handful of true 0-IP/0-PA phantom rows," never
   the large swing a rate-qualification threshold would produce. `qual` is not the coverage
   driver. (The owner confirmed FanGraphs' `qual=y` is the numeric-minimum filter, not the
   rate-based "qualified" leaderboard toggle the original diagnosis assumed — that assumption was
   the error.)
2. **`stats=sta` is the actual driver.** Alex Vesia (an active, non-zero Dodgers reliever all of
   2024) is **absent from `sta` but present in both `pit` and `rel`** on the identical date/qual —
   he isn't missing because of any threshold, he's missing because the Starting Pitching board
   correctly never lists a pure reliever. The 259-row `sta` count vs. MLB Stats API's 630
   pitchers-appeared-by-that-date is the starters-vs-everyone gap, not a qualification-rate gap.

**This means `pitcher_stats_daily.xfip/siera/fip`'s ~33% fill (unchanged finding, see STEP 1
below) is BY DESIGN of the current fetch scope, not a bug**: this repo has only ever fetched
starting-pitcher rate columns from FanGraphs. Every reliever's `xfip`/`siera`/`fip`/`velocity`/
`csw_pct` row is correctly absent because it was never fetched, not because it was filtered out
at load time or via `qual`.

**Decision needed from the owner, not made here (diagnosis only, per instructions):** whether to
add a second `stats=pit` (or `stats=rel`) fetch/load pass to cover relievers, given `stats=sta`
was presumably chosen deliberately at some point. No fetch params were changed and nothing was
re-fetched for this correction — see the STEP 1 corrections below for exactly what remains
accurate from the original audit (the zero-row defensive filter, match rates, and the underlying
33%/99.7% fill numbers are all still correct; only the *cause* was wrong).

---

## STEP 1 — FanGraphs load status

`load_fangraphs_from_files.py` (part 2) had **not been run at all** before this audit —
`pitcher_counts_daily` / `hitter_counts_daily` were empty tables and `xfip`/`siera`/`fip`/
`wrc_plus` were 100% NULL. Ran it for every group × season as instructed:

| group | season | rows written | match rate | unmatched |
|---|---|---|---|---|
| pitchers | 2024 | 67,717 | **99.4%** (67,717/68,092) | 375 (logged, 2 ambiguous shared names: Logan Allen, Luis Ortiz) |
| hitters  | 2024 | 131,248 | **98.5%** (131,248/133,227) | 1,979 |
| pitchers | 2025 | 66,187 | **99.2%** (66,187/66,722) | 535 |
| hitters  | 2025 | 136,864 | **99.7%** (136,864/137,341) | 477 |
| pitchers | 2026 | 24,219 | **100.0%** (24,219/24,219) | 0 |
| hitters  | 2026 | 52,244 | **99.8%** (52,244/52,351) | 107 |

All six runs are well above the 90% threshold — nothing to flag on name-matching itself.
Unmatched rows are logged per season to `data/fangraphs/unmatched_{group}_{season}.csv`, never
guessed.

**qual=1 / zero-row filter confirmed working as designed:** despite most of the on-disk CSVs
still being the OLD `qual=0` dumps (fetched before the fix, e.g. `2024-03-20.csv` still has 14
all-zero rows out of 34), the defensive load-time filter caught every one —

```
pitcher_counts_daily rows with ip_outs=0/NULL AND tbf=0/NULL: 0
hitter_counts_daily rows with pa=0/NULL:                       0
```

So the *specific* thing Step 1 asked me to confirm (no phantom zero-row contamination) is clean —
this remains true and unchanged after the correction above. **`qual=1` itself is NOT the cause of
the larger pitcher rate-stat gap** (corrected 2026-07-11 — see the Headline Finding); that gap is
`stats=sta` only ever fetching starting pitchers.

**`pitcher_stats_daily.xfip/siera/fip` and `hitter_stats_daily.wrc_plus` fill, post-load:**

| table | season | rows | xfip/siera/fip filled | wrc_plus filled |
|---|---|---|---|---|
| pitcher_stats_daily | 2024 | 20,586 | 6,692 (**32.5%**) | — |
| pitcher_stats_daily | 2025 | 20,711 | 7,006 (**33.8%**) | — |
| pitcher_stats_daily | 2026 | 11,507 | 3,809 (**33.1%**) | — |
| hitter_stats_daily | 2024 | 49,473 | — | 49,313 (**99.7%**) |
| hitter_stats_daily | 2025 | 49,955 | — | 49,807 (**99.7%**) |
| hitter_stats_daily | 2026 | 28,646 | — | 28,594 (**99.8%**) |

(`k_bb_pct` is separately ~100% filled in `pitcher_stats_daily` regardless — that column is
already computed independently from MLB Stats API box scores by `load_pitcher_stats_daily.py`,
not solely dependent on the FanGraphs join.)

---

## STEP 2 — Coverage matrix

Row counts and fill % per season. Columns are grouped; a `~100%` entry means every non-deliberately-null
column in that group is ≥99% filled — see the deliberate-null legend below for anything not at ~100%.

### `games` (2024: 2,263 final / 2025: 2,263 final / 2026: 1,279 final of 6,805 total rows incl. future)

| column group | 2024 | 2025 | 2026 |
|---|---|---|---|
| identity/result (game_id, slate_date, teams, score, winner, is_final) | 100% | 100% | 100% |
| `stadium`, `roof` | 100% | 100% | 100% |
| `park_factor_runs`/`park_factor_hr` | 96.6% (2,185/2,263) | 96.4% (2,182/2,263) | 96.5% (1,234/1,279) |
| `temp_f`/`wind_speed_mph`/`weather_available` | 96.4% (2,182/2,263) | 96.6% (2,185/2,263) | 96.5% (1,234/1,279) |
| `wind_effect` | 93.8% (2,123/2,263) | 93.9% (2,125/2,263) | 93.2% (1,192/1,279) |
| `humidity_pct`/`pressure_hpa`/`dew_point_f`/`wind_from_deg` | 96.4% | 96.6% | 96.5% |
| **`precip_pct`** | **0%** (deliberate) | **0%** (deliberate) | **0%** (deliberate) |

### `players` (not season-partitioned — 1,981 rows total)

| column | filled | note |
|---|---|---|
| name, position | 1,981/1,981 (100%) | |
| bat_hand, pitch_hand | 1,967/1,981 (99.3%) | |
| team | 1,529/1,981 (77.2%) | **452 NULL — real gap, see below** |

### `hitter_stats_daily`

| column group | 2024 (49,473 rows) | 2025 (49,955 rows) | 2026 (28,646 rows) |
|---|---|---|---|
| woba, iso, bb_pct, k_pct, pa (Stats-API, Tier A) | ~100% | ~100% | ~100% |
| xwoba, barrel_pct, hardhit_pct (Statcast Tier A) | ~99.8% | ~99.8% | ~99.9% |
| xba, xslg, avg_exit_velo, launch_angle, sweet_spot_pct, chase_pct, whiff_pct, swing_pct, contact_pct (Tier B) | ~99.8% | ~99.7% | ~99.8% |
| **wrc_plus** (FanGraphs) | 99.7% | 99.7% | 99.8% |
| **sprint_speed** | **0%** (deliberate) | **0%** | **0%** |
| **gb_pct/fb_pct/ld_pct/popup_pct/pull_pct/oppo_pct/cent_pct** (schema v1.3, Savant batted-ball) | **0%** — **real gap, see below** | **0%** | **0%** |

### `pitcher_stats_daily`

| column group | 2024 (20,586 rows) | 2025 (20,711 rows) | 2026 (11,507 rows) |
|---|---|---|---|
| era, k_pct, bb_pct, k_bb_pct, gb_pct, ip, gs (Stats-API) | ~100% | ~100% | ~100% |
| velocity (Statcast Tier A) | 99.5% (20,484) | 99.2% (20,555) | 99.0% (11,394) |
| csw_pct (Statcast Tier A) | 99.8% (20,555) | 99.9% (20,685) | 99.7% (11,476) |
| xba_allowed…barrel_pct_vs_rhb (Statcast Tier B, 16 cols) | ~99.5–99.8% | ~99.6–99.8% | ~99.5–99.8% |
| **xfip, siera, fip** (FanGraphs) | **32.5%** — see headline finding (starters only, `stats=sta`) | **33.8%** | **33.1%** |
| **stuff_plus** | **0%** (deliberate — no free source, schema-documented) | **0%** | **0%** |

**Correction (2026-07-11):** an earlier draft of this table incorrectly showed `velocity`/
`csw_pct` at ~33% fill and attributed it to "the same ceiling as the FanGraphs join." That was a
transcription error while hand-parsing the raw audit query output, not a real finding —
`velocity`/`csw_pct` come from `load_statcast_daily.py`'s own per-pitch Savant pull (which covers
every pitcher, starters and relievers alike, independent of FanGraphs entirely) and are correctly
~99–100% filled, as the corrected numbers above show. Only `xfip`/`siera`/`fip` (the actual
FanGraphs `stats=sta` columns) show the ~33% starters-only gap — see the Headline Finding.

### `hitter_counts_daily` / `pitcher_counts_daily` (FanGraphs, schema v1.2)

| table | 2024 | 2025 | 2026 |
|---|---|---|---|
| hitter_counts_daily | 131,248 rows, 100% filled (all 15 count columns) | 136,864 rows, 100% | 52,244 rows, 100% |
| pitcher_counts_daily | 67,717 rows, 100% filled EXCEPT fb/gb/ld | 66,187 rows | 24,219 rows |
| pitcher_counts_daily `fb`/`gb`/`ld` | **0%** (deliberate — FanGraphs doesn't expose raw batted-ball counts for pitchers, documented in schema_v1_2.sql) | 0% | 0% |

### `bullpen_usage`

| season | rows (game×team pairs) | vs expected (final_games×2) | pen_era/pen_fip filled |
|---|---|---|---|
| 2024 | 4,526 | 4,526 (100%) | 4,497/4,526 (99.4%) |
| 2025 | 4,526 | 4,526 (100%) | 4,497/4,526 (99.4%) |
| 2026 | 2,558 | 2,558 (100%) | 2,529/2,558 (98.9%) |

The ~29 rows/season missing `pen_era`/`pen_fip` are each team's first relief appearance of the
season (zero cumulative relief outs yet) — legitimate, not a gap.

### `lineups`

| season | (game,team) lineups | rows | vs expected (final_games×2) |
|---|---|---|---|
| 2024 | 4,526 | 40,734 | 4,526 (100%) |
| 2025 | 4,526 | 40,734 | 4,526 (100%) |
| **2026** | **0** | **0** | **0/2,558 (0%) — real gap, see below** |

`captured_at` is 0% filled for all seasons — **deliberate** (PAID-GAP, pick-time lineup timing,
documented in `docs/db/README.md` and the loader's own docstring).

### `pitch_arsenal_daily` / `batter_vs_pitchtype_daily` (Statcast Tier C)

| table | 2024 | 2025 | 2026 |
|---|---|---|---|
| pitch_arsenal_daily | 89,916 rows, ~99.8–100% filled | 91,455 rows, ~99.9–100% | 51,079 rows, ~99.9–100% |
| batter_vs_pitchtype_daily | 506,278 rows, 100% core / ~90–98% on whiff_pct/chase_pct/slg (denominator-gated, expected) | 528,541 rows, similar | 280,477 rows, similar |

Both tables' `run_value` is ~99.8% filled (the small remainder is rows where Savant's
`delta_run_exp` field was itself blank — a pre-existing, very low-frequency source gap, not a
loader bug).

### `hitter_splits_daily` / `pitcher_splits_daily`

Do not exist in this database or repo. See the scope note at the top of this report.

### `team_statcast_daily`

| season | rows (team×side×date) | vs expected (final_games×4) |
|---|---|---|
| 2024 | 8,940 | 8,940 (100%) |
| 2025 | 8,948 | 8,948 (100%) |
| 2026 | 5,088 | 5,088 (100%) |

100% filled on every column, all three seasons — no gaps.

### `stadiums` (static, 30 rows)

100% filled on venue_id/name/team/lat/lon/elevation_ft/roof_type; `orientation_deg` 29/30 (the
one NULL is Tropicana Field — deliberate, dome has no wind geometry); `lf_ft/cf_ft/rf_ft` 100%
(with documented foul-line fallback per venue, see `load_stadiums.py`); `wall_height_*_ft` 0% —
**deliberate**, no free source exists, documented in the loader.

### `park_factors`

| year | rows | pf_runs/pf_hr/index_woba filled |
|---|---|---|
| 2023 | 381 | 100% |
| 2024 | 378 | 100% |
| 2025 | 381 | 100% |

100% filled, all three years — no gaps. (2024 has 3 fewer rows than 2023/2025 because that
season's "Roof Closed" split only had 8 qualifying venues vs 2023/2025's 8 — a real, harmless
count difference driven by which retractable parks actually closed enough games that split-year,
not a loader issue.)

---

## Deliberate-null legend (verified against source + docstrings, not assumed)

These are **intentionally** empty/NULL. Do not "fix" them without a new data source or a paid
feed:

| Column(s) | Table | Why |
|---|---|---|
| `sprint_speed` | hitter_stats_daily | Savant sprint speed is season-cumulative-only, no as-of-date reconstruction path (documented in load_statcast_daily.py, per a 2026-07-09 decision) |
| `stuff_plus` | pitcher_stats_daily | Modeled Savant metric, no free as-of-date source (schema_v1_2.sql) |
| `fb`/`gb`/`ld` | pitcher_counts_daily | FanGraphs doesn't expose raw batted-ball counts for pitchers (schema_v1_2.sql) |
| `wall_height_lf/cf/rf_ft` | stadiums | No free source publishes wall heights (load_stadiums.py) |
| `orientation_deg` (Tropicana only) | stadiums | Dome — no wind geometry applies |
| `precip_pct` | games | Open-Meteo's historical archive has no true probability field (forecast-only concept), verified live — see load_weather.py |
| `captured_at` | lineups | PAID-GAP — pick-time lineup timing, box-score order ≠ pick-time order |
| `odds` (whole table) | odds | PAID-GAP — historical betting lines not yet sourced |
| non-final games' weather/roof columns | games | Never touched by design — these games haven't happened |

---

## STEP 3 — Leakage audit

All checks below came back clean; specifics:

1. **No stat_date leaks into the future relative to the game it feeds.** `hitter_stats_daily` /
   `pitcher_stats_daily` max `stat_date` per season (2024: 09-30, 2025: 09-28, 2026: 07-07)
   exactly matches `games`' max **final** `slate_date` per season — no row anywhere claims
   knowledge of a date beyond what's actually been played.
2. **No downstream table wrote rows for non-final games.**
   `lineups` JOIN `games` WHERE NOT is_final → **0 rows**.
   `bullpen_usage` JOIN `games` WHERE NOT is_final → **0 rows**.
   `games.roof` is NULL for every non-final row, never set ahead of the game (0 non-final rows
   have `roof` set).
   `games.temp_f` is NULL for all 1,000 non-final rows — **no real weather data leaked**, though
   see Real Gap #6 below for a related cosmetic flag issue.
3. **Park factors are prior-year, verified empirically, not just by code reading.** A 2024 Coors
   Field game's `park_factor_runs` = 1.280, which is exactly `park_factors` year=**2023**
   (pf_runs=128). The year=**2024** Coors factor (pf_runs=121) is a different number and is
   correctly NOT what's stored on any 2024 game. This is the single most leakage-critical rule in
   the whole schema and it holds.
4. **Weather is game-time, not post-game.** `load_weather.py` sources `temp_f`/`wind_speed_mph`/
   `wind_effect` from the MLB feed's `gameData.weather` block (an in-game-recorded observation,
   confirmed against the live API shape, not a boxscore/post-game summary field) and the
   Open-Meteo **historical archive** (not the post-game actuals endpoint) for humidity/pressure/
   dew point/wind direction, matched to the actual first-pitch hour. No column here is sourced
   from anything that exists only after the game ends.
5. **`_daily` table max-dates are sane vs last-final, across every table checked**, not just
   hitter/pitcher: `team_statcast_daily`, `pitch_arsenal_daily`, `batter_vs_pitchtype_daily`, and
   `bullpen_usage` all cap out at the same per-season last-final date (09-30 / 09-28 / 07-07). The
   two FanGraphs counts tables are the one exception — see Real Gap #5 (harmless, not leakage).

**No leakage violations found.**

---

## STEP 4 — Cross-consistency + date holes

- **Orphan player_ids: zero.** Checked `hitter_stats_daily`, `pitcher_stats_daily`,
  `hitter_counts_daily`, `pitcher_counts_daily` — every `player_id` referenced has a `players`
  row.
- **Date-coverage holes: none found.** `count(distinct slate_date)` for final games per season
  (185 / 184 / 105) matches `count(distinct stat_date)` in `hitter_stats_daily` and
  `team_statcast_daily` exactly, every season. No missing dates that aren't legitimate off-days.
- **Final games missing expected rows:**
  - `lineups`: **1,279/1,279 (100%) of 2026 final games** have zero lineup rows — see Real Gap #1.
  - `bullpen_usage`: 0 final games missing (fully covered, all 3 seasons).
  - weather (`weather_available=false`): 81/78/45 per season — **all attributable to domes**,
    matches dome game counts exactly, not a real gap.
  - park factor NULL: 78/81/45 per season — **all attributable to the Athletics' (2024–25,
    Oakland Coliseum) and Rays' (2026, Tropicana Field replacement venue) mid-window
    relocations**, already documented and correctly left NULL rather than guessed (see the
    `load_park_factors.py` commit).
- **No table's season row count is suspiciously low vs its siblings** once grain differences are
  accounted for (e.g. `batter_vs_pitchtype_daily` having ~500k rows vs `pitch_arsenal_daily`'s
  ~90k is expected — batters × pitch-types-faced ≫ pitchers × pitch-types-thrown). The one
  standout is `lineups` at 2026 (zero vs its 2024/2025 siblings), already covered as Real Gap #1.

---

## Prioritized REAL gaps (not auto-fixed — recommendations only)

1. **[DECISION NEEDED, not a bug] `pitcher_stats_daily.xfip/siera/fip` are only ~33% filled
   because this repo's FanGraphs pitcher fetch uses `stats=sta` (Starting Pitching board),
   which by definition never includes relief pitchers** (see corrected Headline Finding — `qual`
   is not involved; confirmed empirically 2026-07-11). This is either a deliberate original scope
   choice (starters-only was always the intent) or an unnoticed gap — **the owner should decide**
   whether relief-pitcher rate stats are wanted. **If yes:** add a second fetch/load pass using
   `stats=pit` (all pitchers) or `stats=rel` (relievers only) in `fetch_fangraphs_daily.py`, store
   it alongside or instead of the current `sta` pull, and re-run
   `load_fangraphs_from_files.py`. Nothing was changed or re-fetched for this diagnosis.

2. **[HIGH] `lineups` has zero rows for 2026 — 100% of 2026 final games are missing their
   as-played starting lineup.** `scripts/load_lineups.py` exists, works (2024/2025 are fully
   covered), and just hasn't been run for 2026 yet. **Fix:** `python scripts/load_lineups.py
   --season 2026`.

3. **[MEDIUM] `hitter_stats_daily`'s batted-ball type/spray columns (`gb_pct`, `fb_pct`, `ld_pct`,
   `popup_pct`, `pull_pct`, `oppo_pct`, `cent_pct` — schema v1.3) are 0% filled across all three
   seasons**, despite `scripts/load_batted_ball_daily.py` existing, including its own spray-sign
   verification check, and (per its own module docstring) having been smoke-tested previously —
   it was simply never bulk-run. **Fix:** `python scripts/load_batted_ball_daily.py --season 2024`
   (then 2025, 2026).

4. **[MEDIUM] `games.roof` still holds each venue's static TYPE (open/retractable/dome) from
   `stadiums.roof_type`, never the actual per-game position.** A second, more accurate loader
   (`scripts/load_park_roof.py`) already exists in this repo — untracked, apparently written in a
   separate/concurrent session — that resolves the REAL per-game roof state (open/closed/dome)
   from the MLB feed's own `weather.condition` field (verified in its docstring against Tropicana,
   Globe Life Field, Chase Field, and Rogers Centre on both open and closed days). It has never
   been run: `games.roof` currently shows zero `'closed'` values anywhere in the database, which
   is only plausible if it's never resolved a real per-game closure. **Fix:** run
   `scripts/load_park_roof.py --season 2024/2025/2026` — it's a plain `UPDATE`, safe to run after
   `load_weather.py` (it will correctly override the static `retractable` placeholder with the
   real per-game `open`/`closed` value). Flagging to the owner since I didn't build this script
   and can't verify who did or whether it's still wanted as-is.

5. **[LOW] FanGraphs' `pitcher_counts_daily`/`hitter_counts_daily` carry ~46 extra dates per
   season past the actual last-played date** (max stat_date 2024-11-15 vs last real game
   2024-09-30; similarly 2025). These are harmless — the season had already ended, so the
   "cumulative as-of" value on those dates is just the frozen season-final line repeated, not a
   leak of anything unknown — but they're dead weight in the table. **Fix (optional, cosmetic):**
   none needed; if disk/row-count matters, a one-time `DELETE ... WHERE stat_date >
   (season's last final game)` per season would trim it.

6. **[LOW] `games.weather_available` defaults to `TRUE` (schema default) for the 1,000 non-final
   (future/unplayed) games never touched by `load_weather.py`**, even though `temp_f` etc. are all
   NULL for those rows — misleading if anything reads `weather_available` without also checking
   `is_final`, though verified this causes **no actual data leakage** (temp_f is NULL for all
   1,000). **Fix (optional):** either explicitly set `weather_available = false` on insert for
   non-final games in `load_games.py`, or document that `weather_available` is only meaningful
   when `is_final = true`.

7. **[LOW] `players.team` is stored in two different formats** — 1,188 rows hold a full team name
   (e.g. "Los Angeles Dodgers", written by `load_hitter_stats_daily.py` / `load_pitcher_stats_daily.py`)
   and 341 rows hold a canonical abbreviation (e.g. "LAD", written by `load_lineups.py` /
   `load_bullpen_usage.py`'s player-identity upserts) — plus 452 rows where `team` is NULL
   (players who never got a Stats-API roster row, e.g. released/inactive at fetch time; none of
   them are referenced by `lineups`, so this doesn't silently break anything downstream today, but
   any future code that filters `players.team = 'LAD'` will silently miss the full-name rows and
   vice versa). **Fix (optional):** normalize one of the two loaders' `team` field to match the
   other (canon_abbr is the more useful join key, matching `games.home_team`/`away_team`).

8. **[LOW] Two 2026 games (2026-07-08, 2026-07-09 — 26 games total) are almost certainly finished
   in real life by now but still show `is_final = false`** in `games`, even though FanGraphs' own
   fetch already has cumulative data through 2026-07-09. This is just `load_games.py` staleness,
   not a design gap. **Fix:** re-run `python scripts/load_games.py --start 2026-07-08 --end
   2026-07-10` (or the season form) to pick up the latest final results.

Nothing above was auto-fixed except Step 1's FanGraphs load (explicitly authorized in the
request). Everything else is reported with its recommended command for the owner/next session to
run deliberately.

---

## After fixes (2026-07-11)

Real Gaps #2, #3, #4 (lineups, hitter batted-ball spray, per-game roof) were run this session,
per instructions. No fetch params were changed; nothing else was re-fetched.

### Real Gap #2 — `lineups` 2026

`python scripts/load_lineups.py --season 2026`. 2024/2025 were confirmed already fully populated
(40,734 rows / 4,526 (game,team) lineups each) before running.

| season | (game,team) lineups | rows |
|---|---|---|
| 2026 | 2,558 (100% of 1,279 final games × 2) | 23,022 |

Verified: 0 lineup rows joined to a non-final game; 0 orphan `player_id`s; 563 new player
identity rows upserted.

### Real Gap #3 — `hitter_stats_daily` batted-ball type/spray columns

`python scripts/load_batted_ball_daily.py --season {2024,2025,2026}`.

| season | rows in range | updated (gb/fb/ld/popup/pull/cent/oppo) | no-BBE-as-of (left NULL) |
|---|---|---|---|
| 2024 | 49,473 | 49,378 (99.8%) | 95 |
| 2025 | 49,955 | 49,844 (99.8%) | 111 |
| 2026 | 28,646 | 28,543 (99.6%) | 103 |

**2025's spray-sign self-check needed a fix, not a bypass.** The loader's `verify_spray_direction()`
tested only its first known pull-heavy hitter (Joey Gallo) and raised immediately on failure
instead of trying the second candidate already in its own dict. For 2025, Gallo's split (pull
35.39% / cent 38.0% / oppo 26.6%) wasn't clearly pull-dominant and the check raised. Before
touching anything, this was manually cross-checked against the second candidate (Kyle Schwarber,
pull 39.44% / cent 38.82% / oppo 21.74% — pull dominant) using the loader's own functions: both
hitters kept `oppo_pct` clearly the *smallest* bucket, which is the actual signature that rules
out a true sign inversion (an inverted pull/oppo convention would make oppo the *largest* bucket,
not the smallest). Gallo's near-tie is real 2025 decline/small-sample behavior, not a bug.

Per the owner's direction, `verify_spray_direction()` was patched (not bypassed with
`--skip-verify`) to: (1) check every known candidate instead of stopping at the first, (2) assert
`oppo_pct` is never the largest bucket for *any* candidate (the actual inversion signature), and
(3) require only that *at least one* candidate show `pull_pct` clearly dominant, rather than
demanding it from every candidate in every season. Re-run through this fixed, non-bypassed
verification path — 2025 and 2026 both passed:

```
2025: Joey Gallo bbe=421 pull%=35.39 cent%=38.0 oppo%=26.6
      Kyle Schwarber bbe=322 pull%=39.44 cent%=38.82 oppo%=21.74
      OK -- oppo_pct is never the dominant bucket, and at least one known pull-heavy hitter
      shows pull_pct dominant.
2026: Joey Gallo bbe=223 pull%=40.36 cent%=39.46 oppo%=20.18
      Kyle Schwarber bbe=203 pull%=38.92 cent%=48.28 oppo%=12.81
      OK -- same result.
```

`scripts/load_batted_ball_daily.py` was committed with this fix.

### Real Gap #4 — `games.roof` per-game actual state

Reviewed `scripts/load_park_roof.py` before running (see loader review in Real Gap #4 above) —
correct and leakage-safe: sources `gameData.weather.condition` from the MLB live-feed at game
time, never a static/prior value, and only ever writes rows already marked `is_final`. Ran for
all three seasons:

| season | closed | dome | open | NULL (no weather.condition in feed) |
|---|---|---|---|---|
| 2024 | 327 | 84 | 1,852 | 6 |
| 2025 | 325 | 4 | 1,934 | 5 |
| 2026 | 182 | 45 | 1,052 | 0 |

2025's dome count collapsing from 84 to 4 is a real event, not a bug: Tropicana Field's roof was
damaged by Hurricane Milton (Oct 2024) and the Rays played their 2025 season at Steinbrenner
Field, an open-air stadium — verified this matches the known relocation, consistent with
Real Gap #4's Athletics/Rays mid-window relocation note already in this report.

Verified: 0 non-final games have `roof` set (leakage check clean); `games.roof` now shows real
`'closed'` values for the first time (previously 0 across the whole database, as flagged in the
original Real Gap #4). `scripts/load_park_roof.py` committed (previously untracked).

### Still open (unchanged, not touched this session)

Real Gaps #1 (FanGraphs `stats=sta` starters-only scope), #5, #6, #7, #8 remain exactly as
described above — no decision was made on any of them, per instructions.
