# FEATURE CONTRACT v2 — Phase A reconciliation (M1 feature engine)

**Status:** DRAFT — output of Phase A (MASTER BUILD BRIEF, four-layer v2 cut-over).
**Purpose:** the exact UNION of input-dict keys read by each model's Method-1 **Section 9**
(`m1_baseline` profile) function, reconciled to one canonical name/scale/source/leakage-rule
per feature, so `scripts/feature_engine.py` (Phase B) has a single contract to emit against.
Companion to `docs/FEATURE_CATALOG.md` (DB-column-level inventory) and
`docs/FOUR_LAYER_REAUTHORING_PLAN.md` (Step 0/1). All 7 docs have a real, present Section 9
(Option B runnable code) — no naming/heading gaps.

---

## 1. Per-model raw key inventory (verbatim, as read inside Section 9)

### deepseek (`predict_method1(game_features)`)
`game_id`, `away_woba`, `home_woba`, `lg_woba`, `away_siera`, `home_siera`, `away_ip_per_gs`,
`home_ip_per_gs`, `away_pen_era`, `home_pen_era`, `away_pen_ip_3d`, `home_pen_ip_3d`,
`park_factor_runs` (consumed as a decimal multiplier, e.g. `1.04`).
Note: `temp_f`/`wind_speed_mph`/`wind_effect` appear in the Section 2 manifest but are **not**
read inside Section 9 — they are only consumed later, by this model's own Section 6/7 gates.

### kimi (`predict_method1(game_input)`)
`game_id`, `away_team_xwoba`, `home_team_xwoba`, `away_sp_fip`, `away_sp_xfip`, `away_sp_ip`,
`away_sp_gs`, `home_sp_fip`, `home_sp_xfip`, `home_sp_ip`, `home_sp_gs`, `away_pen_fip`,
`home_pen_fip`, `away_bullpen_ip_last_3d`, `home_bullpen_ip_last_3d`, `away_bullpen_ip_last_7d`,
`home_bullpen_ip_last_7d`, `park_factor_runs` (consumed as **Savant 100-scale**, divided by 100
inside the function — `park_factor / 100.0`), `temp_f`, `humidity_pct`, `pressure_hpa`,
`wind_effect`, `elevation_ft`, `doubleheader`.

### gemini (`predict_game(inputs)`)
`game_id`, `temp_f`, `humidity_pct`, `pressure_hpa`, `away_team_bat_barrel_floor`,
`home_team_bat_barrel_floor`, `away_starter_pitcher_siera_pure`,
`home_starter_pitcher_siera_pure`, `away_bullpen_fatigue_index`, `home_bullpen_fatigue_index`,
`effective_park_runs` (pre-divided decimal, i.e. `park_factors.pf_runs / 100.0` already applied
upstream). Note: `elevation_ft` is in the Section 2 manifest but **not** read in Section 9 —
station pressure is used directly, elevation is explicitly non-double-counted (see doc's own
Atmospheric Physics Pass note).

### qwen (`predict_game_m1(inputs)`)
`game_id`, `temp_f`, `elevation_ft`, `pressure_hpa`, `wind_effect`, `wind_speed_mph`,
`park_factor_hr`, `team_a_xwoba`, `sp_b_xwoba_allowed`, `pen_b_fip`, `pen_b_fatigue`,
`team_b_xwoba`, `sp_a_xwoba_allowed`, `pen_a_fip`, `pen_a_fatigue`, `sp_a_k_pct`, `sp_b_k_pct`.
**Naming convention differs from all other 6 models:** uses `team_a`/`team_b`/`sp_a`/`sp_b`/
`pen_a`/`pen_b` (a = away, b = home) instead of `away_`/`home_` prefixes. Also consumes
`park_factor_hr` (HR-specific park factor) rather than `park_factor_runs`. `pen_a_fatigue`/
`pen_b_fatigue` are pre-computed composite fatigue scores, not raw `bullpen_ip_last_3d/7d`.

### glm (`predict_m1(input_dict)`)
`game_id`, `away_starter_fip`, `home_starter_fip`, `away_starter_ip`, `home_starter_ip`,
`away_team_wrc`, `home_team_wrc`, `away_pen_fip`, `home_pen_fip`, `park_factor_runs`
(consumed as decimal multiplier, default `1.00`), `wind_effect`, `temp_f`,
`away_team_barrel_pct`, `home_team_barrel_pct`.
Note: Section 2 manifest lists `hitter_stats_daily.wrc_plus` and `pitcher_stats_daily.ip`, but
Section 9 does not read `gs` (games started) — starter innings are consumed as a
pre-computed `away_starter_ip`/`home_starter_ip` value, not `ip / gs`.

### chatgpt (`predict(game)`)
`game_id`; per side (`away_`/`home_` prefix) — `_team_woba`, `_team_iso`, `_team_bb_pct`,
`_team_k_pct`, `_team_barrel_pct`, `_team_hardhit_pct`, `_team_bat_barrel`, `_team_bat_hardhit`
(note: `_team_xwoba` and `_team_pitch_barrel_allowed` are in the Section 2 manifest but **not**
read by Section 9's `latest_team_offense`/`offense_score`); `_starter_fip`, `_starter_xfip`,
`_starter_siera`, `_starter_k_bb_pct`, `_starter_gb_pct`, `_starter_xwoba_allowed`,
`_starter_barrel_allowed`, `_starter_velocity`, `_starter_ip`, `_starter_gs`; `_bullpen_ip3`,
`_bullpen_ip7`, `_bullpen_fip`, `_bullpen_available`. Plus game-level: `park_factor_runs`,
`park_factor_hr`, `wind_speed_mph`, `wind_effect`, `precip_pct`, `roof_type`, `roof`,
`humidity_pct`, `pressure_hpa`, `stadium_elevation`, `temp_f`.

### opus (`predict(payload)`)
`game_id`, `roof`, `temp_f`, `humidity_pct`, `pressure_hpa`, `wind_effect`, `wind_speed_mph`,
`elevation_ft`, `park_factor_runs` (robust to **either** scale — `if pf > 3.0: pf = pf/100.0`),
`park_factor_hr` (same dual-scale guard), `{away,home}_team_wrc_plus`,
`{away,home}_sp_siera` (falls back to `_sp_xfip` if absent), `{away,home}_sp_ip`,
`{away,home}_sp_gs`, `{away,home}_pen_fip`, `{away,home}_pen_ip_last_3d`.

---

## 2. Reconciled union (canonical feature contract, `m1_baseline` profile)

| canonical_name | scale/type | source (schema_current.sql) | leakage rule | M1-eligible |
|---|---|---|---|---|
| `game_id` | text id | `games.game_id` | n/a | both |
| `away_team_woba` | rate, decimal (~0.290–0.360) | `hitter_stats_daily.woba` (team PA-weighted via `hitter_counts_daily`/`pa`) | `stat_date <= stats_through_date` | yes |
| `home_team_woba` | same | same | same | yes |
| `away_team_xwoba` | rate, decimal | `hitter_stats_daily.xwoba` | same | yes |
| `home_team_xwoba` | rate, decimal | `hitter_stats_daily.xwoba` | same | yes |
| `away_team_wrc_plus` | index, 100=avg | `hitter_stats_daily.wrc_plus` | same | yes |
| `home_team_wrc_plus` | index, 100=avg | `hitter_stats_daily.wrc_plus` | same | yes |
| `away_team_iso` | rate, decimal | `hitter_stats_daily.iso` | same | yes |
| `home_team_iso` | rate, decimal | `hitter_stats_daily.iso` | same | yes |
| `away_team_bb_pct` / `k_pct` | pct 0–100 | `hitter_stats_daily.bb_pct` / `k_pct` | same | yes |
| `home_team_bb_pct` / `k_pct` | pct 0–100 | same | same | yes |
| `away_team_barrel_pct` (hitter-agg) | pct 0–100 | `hitter_stats_daily.barrel_pct` (team PA-weighted) | same | yes |
| `home_team_barrel_pct` (hitter-agg) | pct 0–100 | same | same | yes |
| `away_team_hardhit_pct` | pct 0–100 | `hitter_stats_daily.hardhit_pct` | same | yes |
| `home_team_hardhit_pct` | pct 0–100 | same | same | yes |
| `away_team_bat_barrel` / `_bat_hardhit` (statcast-agg) | pct 0–100 | `team_statcast_daily.barrel_pct`/`hardhit_pct` WHERE `side='bat'` | same | yes |
| `home_team_bat_barrel` / `_bat_hardhit` | pct 0–100 | same | same | yes |
| `away_team_pitch_barrel_allowed` | pct 0–100 | `team_statcast_daily.barrel_pct` WHERE `side='pitch'` | same | yes |
| `home_team_pitch_barrel_allowed` | pct 0–100 | same | same | yes |
| `away_sp_fip` / `home_sp_fip` | ERA-scale | `pitcher_stats_daily.fip` (confirmed starter) | same | yes (starter confirmed pre-game) |
| `away_sp_xfip` / `home_sp_xfip` | ERA-scale | `pitcher_stats_daily.xfip` | same | yes |
| `away_sp_siera` / `home_sp_siera` | ERA-scale | `pitcher_stats_daily.siera` | same | yes |
| `away_sp_k_bb_pct` / `home_sp_k_bb_pct` | pct pts | `pitcher_stats_daily.k_bb_pct` | same | yes |
| `away_sp_gb_pct` / `home_sp_gb_pct` | pct 0–100 | `pitcher_stats_daily.gb_pct` | same | yes |
| `away_sp_xwoba_allowed` / `home_sp_xwoba_allowed` | rate, decimal | `pitcher_stats_daily.xwoba_allowed` | same | yes |
| `away_sp_barrel_allowed` / `home_sp_barrel_allowed` | pct 0–100 | `pitcher_stats_daily.barrel_pct_allowed` | same | yes |
| `away_sp_velocity` / `home_sp_velocity` | mph | `pitcher_stats_daily.velocity` | same | yes |
| `away_sp_ip` / `home_sp_ip` | innings (cume season) | `pitcher_stats_daily.ip` | same | yes |
| `away_sp_gs` / `home_sp_gs` | count | `pitcher_stats_daily.gs` | same | yes |
| `away_sp_ip_per_gs` / `home_sp_ip_per_gs` | innings (derived) | `ip / NULLIF(gs,0)` — **convenience derived field**, feature engine computes it in addition to raw `ip`/`gs` | same | yes |
| `away_pen_fip` / `home_pen_fip` | ERA-scale | `bullpen_usage.pen_fip` | pre-game snapshot for `game_id` | yes |
| `away_pen_era` / `home_pen_era` | ERA-scale | `bullpen_usage.pen_era` | same | yes |
| `away_bullpen_ip_last_3d` / `home_bullpen_ip_last_3d` | innings | `bullpen_usage.bullpen_ip_last_3d` | same | yes |
| `away_bullpen_ip_last_7d` / `home_bullpen_ip_last_7d` | innings | `bullpen_usage.bullpen_ip_last_7d` | same | yes |
| `away_bullpen_available` / `home_bullpen_available` | bool→0/1 | `bullpen_usage.available` | same | yes |
| `away_bullpen_fatigue_index` / `home_bullpen_fatigue_index` | composite score, feature-engine-computed | derived: `0.7*bullpen_ip_last_3d + 0.3*bullpen_ip_last_7d` (gemini's formula, adopted as canonical) | same | yes |
| `park_factor_runs` | **decimal multiplier** (~0.85–1.15) | `games.park_factor_runs` (already decimal per schema DDL) | `year = season - 1` | yes |
| `park_factor_hr` | **decimal multiplier** (~0.85–1.15) | `games.park_factor_hr` | same | yes |
| `temp_f` | °F | `games.temp_f` | pre-game weather | yes |
| `humidity_pct` | pct 0–100 | `games.humidity_pct` | same | yes |
| `pressure_hpa` | hPa | `games.pressure_hpa` | same | yes |
| `dew_point_f` | °F | `games.dew_point_f` | same | yes |
| `precip_pct` | pct 0–100 | `games.precip_pct` | same | yes |
| `wind_speed_mph` | mph | `games.wind_speed_mph` | same | yes |
| `wind_effect` | categorical (`out_to_lf`/`out_to_rf`/`in`/`cross`/`calm`) | `games.wind_effect` | same | yes |
| `wind_from_deg` | degrees | `games.wind_from_deg` | same | yes |
| `roof` | categorical (`open`/`closed`/`dome`) | `games.roof` | same | yes |
| `roof_type` | categorical (`open`/`retractable`/`dome`) | `stadiums.roof_type` | static, exempt | yes |
| `stadium_elevation` / `elevation_ft` | feet | `stadiums.elevation_ft` | static, exempt | yes |
| `doubleheader` | 0/1/2 | `games.doubleheader` | game metadata | yes |

**Not present in any of the 7 M1 Section-9 inventories, but present in FEATURE_CATALOG.md as
M1-eligible:** `pitch_arsenal_daily.*`, `hitter_counts_windowable`/`pitcher_counts_windowable`
trailing-window ratios. No model currently uses these; feature engine need not emit them for
Phase C unless a later authoring round adds a model that does.

---

## 3. Conflict list (name/scale mismatches — proposed canonical resolution)

1. **`park_factor_runs` scale — deepseek/glm/opus/chatgpt assume decimal multiplier
   (~1.04) vs kimi assumes Savant 100-scale (~104) and divides by 100 itself.**
   `games.park_factor_runs` is defined in `schema_current.sql` as `NUMERIC(5,3)` and every other
   model's manifest documents it as "already a multiplier, e.g. 1.04" — this matches the DDL.
   **Resolution: canonical scale = decimal multiplier (games.park_factor_runs as stored).**
   kimi's Section 9 divides an already-decimal value by 100 again, which will silently produce
   a near-zero park multiplier once wired to the real feature engine. Opus's `if pf > 3.0: pf =
   pf/100.0` guard happens to be robust to both scales and needs no fix. **Flag for a Phase-C
   fix prompt to kimi** (not fixed now — out of scope for Phase A).

2. **Naming convention — qwen uses `team_a`/`team_b`/`sp_a`/`sp_b`/`pen_a`/`pen_b` (a=away,
   b=home) instead of the `away_`/`home_` prefix all 6 other models use.**
   **Resolution: canonical prefix = `away_`/`home_`.** qwen is the only outlier (1 of 7); the
   feature engine will emit `away_`/`home_`-prefixed keys, and qwen's Section 9 will need a
   remapping shim or an authoring fix before Phase C wiring. Flag for Phase C.

3. **Bullpen fatigue representation — most models (kimi, chatgpt, opus, deepseek, glm) read
   raw `bullpen_ip_last_3d`/`bullpen_ip_last_7d` and compute their own fatigue treatment
   in-formula; gemini and qwen instead expect a pre-computed composite
   (`{side}_bullpen_fatigue_index` / `pen_{a,b}_fatigue`) as an input key.**
   **Resolution: feature engine emits BOTH** — the raw `bullpen_ip_last_3d`/`_7d` columns
   (canonical, DB-matching) for the majority, **plus** the derived
   `away_bullpen_fatigue_index`/`home_bullpen_fatigue_index` composite (gemini's formula:
   `0.7*ip_3d + 0.3*ip_7d`) as a convenience feature for gemini/qwen. No model author needs
   fixing — this is additive, not a rename.

4. **Starter innings — deepseek expects a pre-divided `away_ip_per_gs`/`home_ip_per_gs`;
   kimi/chatgpt/opus expect raw `_sp_ip` + `_sp_gs` and divide themselves; glm expects a
   pre-computed `_starter_ip` (no `gs` at all).**
   **Resolution: feature engine emits raw `{side}_sp_ip` and `{side}_sp_gs` (majority, 4 of 7,
   and matches the DB column-for-column) plus the derived `{side}_sp_ip_per_gs` convenience
   field** so deepseek's Section 9 needs no change. glm's `_starter_ip` can be satisfied by
   aliasing to `{side}_sp_ip_per_gs` or `{side}_sp_ip` at the Phase-C adapter layer — flag for
   review when wiring glm in Phase C (its raw variable name differs but the value it wants,
   "expected starter innings," maps to the derived field, not the raw cumulative `ip`).

5. **Two distinct "barrel_pct" families with the same short name but different source
   tables and computation methodology — `hitter_stats_daily.barrel_pct` (FanGraphs-sourced,
   team PA-weighted; used by chatgpt) vs `team_statcast_daily.barrel_pct` WHERE `side='bat'`
   (Savant-sourced team-level daily; used by gemini/glm/chatgpt's secondary "bat_barrel"
   field).** These are NOT the same underlying number (different source, different
   aggregation window). **Resolution: keep as two distinct canonical features** —
   `away_team_barrel_pct` (hitter_stats_daily-sourced) and `away_team_bat_barrel`
   (team_statcast_daily-sourced) — do not merge. Not a naming conflict to fix, just a
   documentation clarification so Phase B doesn't accidentally collapse them into one column.

6. **`park_factor_hr` vs `park_factor_runs` — qwen and chatgpt/opus consume `park_factor_hr`
   (HR-specific) where deepseek/kimi/gemini/glm only use `park_factor_runs` (all-runs).** Not a
   true conflict (both are real, distinct DB columns, `games.park_factor_runs` and
   `games.park_factor_hr`) — noted here only so Phase B knows both must be emitted; no
   resolution needed beyond including both in the union (already reflected in §2).

---

## 4. Summary

Union = 46 canonical features (excluding `game_id`), of which all are Historical-safe /
M1-eligible under `docs/FEATURE_CATALOG.md`'s rules (team-level aggregates and confirmed-starter
lines only — no confirmed batting order, no odds, no result columns). 6 conflicts identified;
1 is a genuine bug risk requiring a Phase-C fix prompt (kimi's park-factor double-division), 1 is
a naming-convention outlier requiring a Phase-C adapter or fix (qwen's team_a/team_b), and 4 are
resolved additively (feature engine emits both raw and convenience-derived forms, or keeps
distinctly-sourced same-named stats separate) with no model-doc changes needed.
