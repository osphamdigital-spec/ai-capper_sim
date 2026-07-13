# method2_predictor_opus_v2.md — Method 2 (rich, live)

`model = opus` · `model_version = method2_v2` · `feature_version = 1.4.0` · `calibrator_version = identity`

> Live engine. Uses Historical-safe **and** M2-only (confirmed-lineup) features. Not backtested (no pick-time lineup-timing feed yet); validated live only. Fires **after** the official lineup-capture timestamp — never box-score (post-game) order. Optimized for real-time calibration. Market never enters Layers 1–3.

## Section 1 — Philosophy

Method 1 prices the *teams*; Method 2 prices the **nine hitters actually posted against this exact arsenal**. The market's totals number is set before some lineups lock and is slow to fully absorb (a) platoon stacking versus a starter with a real reverse/large split, (b) the specific **batter-vs-pitch-type** damage the confirmed order can do to the starter's actual pitch mix, and (c) bottom-of-order sink when a team rests regulars. My edge is turning the confirmed lineup into a matchup-weighted run estimate, and — crucially — only betting where this richer read still *agrees* with the historical-safe baseline (the consensus AND-gate). When the confirmed lineup pulls the estimate away from Method 1, that disagreement is information: it becomes a pass, not a bet.

## Section 2 — Layer 1 feature manifest

Rows 1–10 inherit Method 1's Historical-safe manifest unchanged (team park/env/staff/bullpen). Method 2 **adds** the M2-only rows below; these are what must measurably move the prediction.

| # | feature | source (schema) | transformation | purpose | m2_only | leakage_rule |
|---|---|---|---|---|---|---|
| M1 | `slot_pa_weight[1..9]` | `lineups.batting_order` | derived: expected PA by slot (≈4.65 leadoff → 3.85 nine-hole) | weights each confirmed hitter's contribution | YES | use `lineups` only at/after `captured_at`; never box-score order |
| M2 | `hitter_line[slot]` | `hitter_stats_daily` (woba, xwoba, iso, k_pct, bb_pct, barrel_pct) per confirmed `player_id` | raw as-of | per-slot offensive quality (replaces team wRC+) | YES | `stat_date <= stats_through_date`; player is confirmed starter |
| M3 | `platoon_edge[slot]` | `players.bat_hand` × opposing `pitcher_stats_daily.xwoba_vs_lhb/_vs_rhb` | derived: pick split matching each hitter's hand | platoon adjustment per slot | YES | as-of; handedness static, split as-of |
| M4 | `matchup_rv[slot]` | `batter_vs_pitchtype_daily.run_value, xwoba` × opposing `pitch_arsenal_daily.usage_pct` | derived: arsenal-usage-weighted Σ over shared pitch types (small-sample shrink by `pitches`) | true confirmed-order vs starter-mix edge | YES | both tables `stat_date <= stats_through_date`; starter arsenal pre-game |
| M5 | `lineup_offense_{side}` | aggregate of M1–M4 | derived: PA-weighted, platoon- and matchup-adjusted team run index | **the offense multiplier M2 uses instead of team wRC+** | YES | inherits above |

## Section 3 — Layer 2 method + pipeline

**Technique: Option A — coherent LLM estimation pipeline** (M2 fires live to capture live reasoning). Same causal-regime skeleton as Method 1 so the two share a defensible base, but the **offense multiplier is rebuilt from the confirmed lineup**, which is what makes the two predictors independent. Stages:

1. **raw → features.** Confirmed lineups (as-of `captured_at`), per-slot hitter lines, opposing starter arsenal + platoon splits.
2. **per-slot run index.** For each confirmed hitter: start from `xwoba`, apply `platoon_edge` (M3) and the arsenal-weighted `matchup_rv` (M4) versus the actual starter mix, shrink by sample (`pitches`).
3. **lineup aggregation.** `lineup_offense = Σ slot_pa_weight · slot_index / Σ slot_pa_weight` → team offense multiplier (replaces Method 1's `team_wrc_plus/100`). A rested-regulars / platoon-stacked lineup therefore moves this materially versus the team average.
4. **base λ + damping + starter→pen transition.** Identical form to Method 1 (γ damping, `w_sp` from ip/gs, bullpen probabilistic, and the same strictly-monotonic (6.0, 11.0) total compression), so shared structure is preserved and only the lineup information differentiates the output.
5. **causal regimes + weighting.** Same five regimes and softmax affinities, with one addition: a **platoon/matchup signal** nudges the "Baseline" vs "Ballpark air" split when `lineup_offense` diverges sharply from the team-average offense (i.e. the lineup itself is the story).
6. **scenario table.** Same output contract, compression, strict-winner, sort/number as Method 1.

**Independence check (mandatory, run live):** compute Method 1's team-average offense and Method 2's lineup offense on the same fixture; if they differ by < 1% the confirmed lineup is not doing anything and M2 is flagged — the pick falls back to M1-only (no consensus bet). On lefty-stacked-vs-reverse-split or rested-regulars fixtures the divergence is routinely several percent, which measurably shifts `mean_total` and `over_prob`.

## Section 4 — Weighting logic

Inherits Method 1's affinity rules (Section 4 there), with the added matchup term:

- `lineup_tilt_{side} = (lineup_offense_{side} − team_wrc_plus_{side}/100) / 0.05`
- Ballpark-air affinity gains `+0.20·max(lineup_tilt_away, lineup_tilt_home)`; Cold-smothers gains `−0.20·max(...)`.

All weights remain softmax(affinity/1.35), floored 0.02, renormalized — input-varying, never flat.

## Section 5 — Layer 3 calibration

Method 2 is **not** fit on history (no pick-time lineup-timing feed exists), so shared calibration is **`identity`**. If a live or historical pick-time feed later enables fitting, the quantity I would most want calibrated is the **totals distribution** (`over_prob` reliability), because the lineup-matchup adjustment most directly perturbs the total; win-prob calibration is secondary.

## Section 6 — Edge gate (Layer 4 thresholds I own)

```
3u: edge ≥ 0.050    1u: 0.028 ≤ edge < 0.050    LEAN: 0.016 ≤ edge < 0.028    PASS: edge < 0.016
```
Slightly tighter LEAN floor than M1 since M2 is uncalibrated (identity) and should demand marginally more raw edge. Price ceiling −165. Consensus: a bet fires at full size only when M1 ∧ M2 agree on side (the AND-gate); M2-only disagreement ⇒ pass.

## Section 7 — Totals gate

```
3u: gap ≥ 1.5    1u: 1.0 ≤ gap < 1.5    LEAN: 0.7 ≤ gap < 1.0    PASS: gap < 0.7
```
Wider than M1 (uncalibrated, live). Environmental + matchup modifier: loosen by 0.15 when `lineup_tilt` and env/park agree with the side; tighten by 0.20 when `total_sd ≥ 3.50`. Floor 0.6.

## Section 8 — Dispersion rules

Same metric as Method 1 (`total_sd` from the table alone), thresholds slightly more conservative for a live, uncalibrated engine:

```
OK   : total_sd < 3.45
CAP  : 3.45 ≤ total_sd < 3.54
PASS : total_sd ≥ 3.54
```

## Section 9 — Execution declaration — **Option A (LLM estimation)**

The pipeline is coherent and followable but not executable code: per-slot judgment (matchup shrinkage, reverse-split recognition, rested-regular detection) is where live reasoning adds value over a frozen function. The estimator emits the same JSON contract object (`game_id`, `dispersion_verdict`, `scenarios[]`, plus derived `total_sd`, `confidence`, optional `score_distribution`) computed from the scenario table; it never computes `model_p`/`implied_p`/`mean_total`/edge and never reads odds. Determinism is not required (live single-fire), but the aggregation formulas in Sections 3–4 are fixed so two analysts following them converge.

### Worked example — confirmed lineup moving the prediction

Fixture `2025-06-14-NYY-CLE`, identical park/weather/staff/bullpen inputs on both sides. The **away** order is left-handed-stacked (6 of 9 LHB) against a home starter with a pronounced reverse platoon split (`xwoba_vs_lhb ≈ 0.355` vs `xwoba_vs_rhb ≈ 0.298`) and a fastball-heavy arsenal the confirmed bats hit well (`matchup_rv` positive). Running Section 3's aggregation:

- Team-average away offense (season `team_wrc_plus = 103`) → offense multiplier **1.030**.
- Lineup offense after per-slot platoon (M3) + arsenal×batter-vs-pitchtype (M4), PA-weighted (M1) → effective **1.105** (`lineup_tilt_away = (1.105 − 1.030)/0.05 = 1.5`).

That is a **+7.3% divergence**, far past the 1% independence floor — the confirmed lineup is doing real work. Feeding the two offense multipliers through the shared regime engine:

| view | offense mult (away) | mean_total | favored side (most scenarios) |
|---|---|---|---|
| team-average (≈ Method 1) | 1.030 | 9.43 | **home** (`winner_flag_team_a = 0` in 4/5) |
| lineup-adjusted (Method 2) | 1.105 | 9.61 | **away** (`winner_flag_team_a = 1` in 5/5) |

The lineup adjustment not only lifts the total by +0.18 runs but **flips the favored side across the slate** — the lefty stack tips a near-even game to the away team. Method 2's emitted table for this fixture:

```json
{
  "game_id": "2025-06-14-NYY-CLE",
  "dispersion_verdict": "OK",
  "scenarios": [
    { "scenario_id": 1, "title": "Ballpark air fuels power",       "weight": 0.2862, "team_a_runs": 5.42, "team_b_runs": 5.17, "total_runs": 10.59, "winner_flag_team_a": 1 },
    { "scenario_id": 2, "title": "Bullpen leverage swings late",    "weight": 0.2541, "team_a_runs": 5.66, "team_b_runs": 4.86, "total_runs": 10.52, "winner_flag_team_a": 1 },
    { "scenario_id": 3, "title": "Baseline run environment",        "weight": 0.2169, "team_a_runs": 4.76, "team_b_runs": 4.54, "total_runs": 9.30,  "winner_flag_team_a": 1 },
    { "scenario_id": 4, "title": "Starters carry, quiet bullpens",  "weight": 0.1689, "team_a_runs": 4.05, "team_b_runs": 3.86, "total_runs": 7.91,  "winner_flag_team_a": 1 },
    { "scenario_id": 5, "title": "Cold, dense air smothers bats",   "weight": 0.0739, "team_a_runs": 3.81, "team_b_runs": 3.63, "total_runs": 7.44,  "winner_flag_team_a": 1 }
  ],
  "total_sd": 3.309,
  "confidence": 0.5245
}
```

**Consensus consequence:** here Method 1 leans the home side while Method 2 (lineup) leans away — the AND-gate therefore **passes the moneyline** (no agreement) while both still agree the total sits ~9.5, so a totals bet can still fire. This is the independence check paying off live: the disagreement is information, not noise.

## Section 10 — Feature importance ranking (documentation)

Ranked by expected influence on the live prediction:

1. **Confirmed starter run-prevention** (SIERA/xFIP × innings share) — largest single mover of the total.
2. **Lineup-matchup offense** (M4 batter-vs-pitchtype × arsenal, + M3 platoon) — the M2 independence driver; dominant on stacked/rested-regular fixtures.
3. **Park factor + weather deviation** (air density, wind, temp) — decisive at extreme venues/conditions.
4. **Bullpen quality + fatigue** (pen_fip, last-3d IP) — drives the asymmetric leverage regime.
5. **Per-slot base hitter quality** (xwoba/iso, PA-weighted) — sets the offense baseline before matchup adjustment.
