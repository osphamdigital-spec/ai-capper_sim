# FEATURE CATALOG — LOCAL DB INVENTORY FOR AUTHORING

**Status:** DRAFT — companion to `FOUR_LAYER_REAUTHORING_PLAN.md`. Generated from `docs/db/schema_v1.sql` … `schema_v1_4.sql`.
**Purpose:** the authoritative list of what each model may consume, with source and leakage rule, and whether a field is **M1-eligible** (leakage-safe, backtestable) or **M2-only** (needs pick-time confirmed lineup — live-only today).
**Date:** 2026-07-10

## Guiding principle (the whole leakage philosophy in one line)

**Every feature used for model training must exist exactly as it would have at prediction time.**

## Legend

- **Historical-safe** (used interchangeably with **M1-eligible**) — reconstructable as-of-date exactly as it would have been known at prediction time; usable by the backtestable baseline. This is a *property of the data's availability*, not an architectural law.
- **M2-only** — requires the confirmed batting order / per-slot participants; live-only **under current data availability** (historical pick-time timing not yet sourced). Team-level *aggregates* of player daily tables are Historical-safe; lineup-weighted and confirmed-order-dependent uses are M2-only **under the current data availability**.
- **Leakage rule** — the filter every backtest join MUST apply.
- **Currently unavailable historical inputs** (never fabricate): **odds**, **pick-time lineup timing**, sprint speed, windowed SIERA/Stuff+. The important property is *currently unavailable*, not *paid* — sprint speed and lineup timing are not inherently paid, and odds may become available later. If any is sourced, the affected features move to Historical-safe.

---

## games  [MLB Stats API + Open-Meteo]  — the learning spine
Leakage: identity/park/weather are pre-game; `home_score/away_score/winner/total_runs/is_final` are RESULT columns — **labels only, never features**.

| Column | Meaning | M1/M2 |
|---|---|---|
| game_id, slate_date, stats_through_date, doubleheader | identifiers + leakage cutoff stamp | both |
| home_team, away_team, stadium, roof | matchup + roof | both |
| park_factor_runs, park_factor_hr | multiplicative (prior-season) | both |
| temp_f, wind_speed_mph, wind_effect | game-time weather (derived label) | both |
| humidity_pct, pressure_hpa, dew_point_f, precip_pct, wind_from_deg | Open-Meteo archive (v1.4) — enables air density / density altitude / wind decomposition | both |
| home_score, away_score, winner, total_runs, is_final | RESULT — **training label only** | label |

## players  [MLB Stats API]  — static identity
player_id, name, team, position, **bat_hand, pitch_hand** (handedness = platoon key). Static, no date dimension. **both**.

## hitter_stats_daily  [FanGraphs + Baseball Savant]  — as-of cumulative through `stat_date`
Leakage: `WHERE stat_date <= games.stats_through_date`.

| Group | Columns | M1/M2 |
|---|---|---|
| Rate (v1) | wrc_plus, woba, xwoba, iso, bb_pct, k_pct, barrel_pct, hardhit_pct, pa | team-agg = M1; per-slot = M2 |
| sprint_speed | present in schema but **currently unavailable — expect NULL** | n/a |
| Savant (v1.1) | xba, xslg, avg_exit_velo, launch_angle, sweet_spot_pct, chase_pct, whiff_pct, swing_pct, contact_pct | team-agg = M1; per-slot = M2 |
| Batted-ball / spray (v1.3) | gb_pct, fb_pct, ld_pct, popup_pct, pull_pct, oppo_pct, cent_pct | team-agg = M1; per-slot = M2 |

## pitcher_stats_daily  [FanGraphs + Baseball Savant]  — as-of cumulative
Leakage: `WHERE stat_date <= stats_through_date`. Starter identity is confirmed pre-game → **M1-eligible** for both starters.

| Group | Columns |
|---|---|
| Rate (v1) | era, fip, xfip, siera, stuff_plus, csw_pct, k_pct, bb_pct, k_bb_pct, gb_pct, velocity, ip, gs |
| Savant contact-allowed (v1.1) | xba_allowed, xslg_allowed, xwoba_allowed, barrel_pct_allowed, hardhit_pct_allowed, avg_exit_velo_allowed |
| Release/movement (v1.1) | extension, release_height, release_side, avg_spin, h_break, v_break |
| Platoon splits (v1.1) | xwoba_vs_lhb, xwoba_vs_rhb, barrel_pct_vs_lhb, barrel_pct_vs_rhb |

Note: `siera`, `stuff_plus` are season-cumulative only — **windowed versions NOT derivable** (currently unavailable at windowable granularity).

## pitch_arsenal_daily  [Baseball Savant]  — per (pitcher, date, pitch_type), as-of
usage_pct, velocity, spin, h_break, v_break, run_value, pitches. Starter arsenal is pre-game knowable → **M1-eligible**. `pitches` backs small-sample filtering. Leakage: `stat_date <= stats_through_date`.

## batter_vs_pitchtype_daily  [Baseball Savant]  — per (batter, date, pitch_type), as-of
run_value, xwoba, slg, whiff_pct, chase_pct, pitches. Highest-value matchup table. **M2-only** for the true matchup (needs confirmed batters × starter's arsenal); team-level aggregate could be M1 but is weaker. Leakage: `stat_date <= stats_through_date`.

## hitter_counts_daily / pitcher_counts_daily  [FanGraphs]  — RAW cumulative counts
Enable any trailing window (last-14/30/T) by differencing two snapshots: `window = cum(D) − cum(D−N)`. Views `hitter_counts_windowable` / `pitcher_counts_windowable` pre-join the ratios. **M1-eligible** (team-agg) / **M2** (per-slot). Leakage: pick nearest **earlier** stat_date for the D−N snapshot — never later. `fb/gb/ld` counts often NULL (rate-only source).

## game_starters  [MLB Stats API box scores]  (v1.5)  — confirmed starter identity per (game, team)
game_id, team, player_id. IDENTITY ONLY (leakage-safe by construction — starters are
announced pre-game in real life); away_sp_*/home_sp_* features resolve the starter via this
table, then join that player_id's row from `pitcher_stats_daily` WHERE `stat_date <=
stats_through_date` for the actual stats. **M1-eligible.**

## batter_appearances  [MLB Stats API box scores]  (v1.6)  — point-in-time hitter roster
game_id, team, player_id — every batter who appeared at the plate for that team in that
PAST game. Resolves team-level hitter aggregates for a target game as-of `stats_through_date`
from games strictly BEFORE the target's `slate_date` (trailing window), never from the target
game's own box score (leaks its lineup) and never from `players.team` (a current-team snapshot
that silently pulls a traded player's LATER team into an earlier game). **M1-eligible.**

## bullpen_usage  [MLB Stats API box scores]  — as-of fatigue, per (game, team)
bullpen_ip_last_3d, bullpen_ip_last_7d, pen_era, pen_fip, available. Feeds bullpen advantage + fatigue/variance. **M1-eligible**. Bullpen is inherently uncertain — model probabilistically, not as a fixed outcome.

## stadiums  [MLB Stats API, curated static]  — physical venue reference
venue_id, name, team, lat, lon, **elevation_ft**, lf_ft/cf_ft/rf_ft, wall_height_lf/cf/rf_ft (some NULL), **orientation_deg** (home→CF bearing), roof_type. Static, no date → exempt. **both**. Powers air-density/altitude + true wind decomposition (with games weather).

## park_factors  [Baseball Savant]  — per (year, venue, condition, bat_side)
pf_runs, pf_hr, index_woba (all Savant 100=neutral; /100 at feature-build). condition ∈ {all,open,closed,day,night}; bat_side ∈ {all,L,R}. **both**. **Leakage (critical): join on `year = <games season> − 1`, NEVER the current season.**

## team_statcast_daily  [Baseball Savant]  — as-of team batted-ball profile, per (team, date, side)
side ∈ {bat, pitch}. barrel_pct, hardhit_pct, avg_exit_velo, gb_pct, fb_pct, ld_pct, popup_pct. **M1-eligible** (already team-level). Leakage: `stat_date <= stats_through_date`.

## lineups  [MLB Stats API]  — confirmed batting order
game_id, team, batting_order, player_id, position, **captured_at**. Live: captured at lock (M2 primary input). **Historical `captured_at` timing is currently unavailable** — box-score order ≠ pick-time order, so historical lineups are NOT historical-safe for backtest. → **M2-only, live-only** under current data availability; becomes historical-safe if pick-time timing is sourced.

## odds  [currently unavailable — empty]
game_id, captured_at (opening vs closing by time), book, ml_home/away, total_line, total_over/under_odds. Consumed by **Layer 4 only**, never by Layers 1–3. Empty until a feed is sourced — **never fabricate**.

## predictions / simulations / postmortems  [OUTPUT tables]
- **predictions** — per (game, model, method_version): home/away_win_prob, expected runs, mean_total, total_sd, over_prob, dispersion_verdict.
- **simulations** — score_distribution JSONB (currently unused; target for the Layer 2 upgrade).
- **postmortems** — AI-layer feedback: error_type, notes, feature_recommendation (tags only, advisory).

---

## Feature provenance (required metadata per engineered feature)

Every engineered feature carries provenance so a prediction can be reproduced and audited months later:

| Field | Meaning |
|---|---|
| feature | canonical feature name |
| source | DB table(s)/column(s) or external source it derives from |
| engineered | raw passthrough vs derived (and the transform, e.g. air-density from temp/humidity/pressure/elevation) |
| leakage_checked | which as-of-date rule was asserted (and that it passed) |
| version | the `feature_version` this feature's definition belongs to |

The feature engine emits this table alongside the feature vectors (Parquet sidecar / a `feature_provenance` registry). New engineered features are added only after a leakage check and an out-of-sample value check (`FOUR_LAYER_REAUTHORING_PLAN.md` §Step 1, feature-first principle).

## Versioning (reproducibility)

Semantic feature versioning, e.g. `feature_version = 1.4.0` (tracking the DB schema/feature-definition state). **Every prediction records three versions** so any historical pick can be reproduced exactly:

```
model_version         # the method doc / engine revision that produced it
feature_version        # the feature-engine definition state
calibrator_version     # the frozen Layer 3 artifact applied (or "identity")
```

## Summary for the authoring prompt

- **M1 (backtestable) may consume:** everything above **except** confirmed-order-dependent uses (per-slot batter lines, lineup-weighted strength, true batter-vs-pitchtype matchup) and the currently-unavailable inputs. Team-level aggregates of the daily player tables are fair game.
- **M2 (live, rich) may additionally consume:** confirmed `lineups`, per-slot batter lines, arsenal × batter-vs-pitchtype matchups.
- **Never in Layers 1–3:** `odds` (Layer 4 only), any RESULT column as a feature.
- **Leakage, always:** stat tables `WHERE stat_date <= stats_through_date`; park_factors `year = season − 1`; windowed counts use the nearest *earlier* snapshot. And the one-line rule above all: *a training feature must exist exactly as it would have at prediction time.*
