# method2_predictor_chatgpt_v2.md

## Section 1 — Philosophy

Method 2's edge is in what Method 1 intentionally cannot know historically-safe: the **actual confirmed nine-man batting order and handedness/pitch-type interaction against the named starter**. Markets and generic team models often treat a team as its season-average offense, but the real pregame state can swing meaningfully when the confirmed lineup is top-heavy, short-handed, lefty/righty-stacked, or especially well/poorly aligned to the starter's arsenal. This model is therefore **lineup-native**, not team-aggregate-first.

## Section 2 — Layer 1 feature manifest

| feature | source | transformation | purpose | historical_safe | leakage_rule |
|---|---|---|---|---|---|
| lineup_slots_1_9 | lineups.player_id, batting_order, team | confirmed ordered nine-man lineup | core offensive state | FALSE (M2-only) | use only rows known at/after lineup `captured_at`; never box-score order |
| batter_hand | players.bat_hand | raw by confirmed batter | platoon interaction | FALSE (M2-only in this usage) | lineup row must be confirmed pregame |
| starter_pitch_hand | players.pitch_hand | raw by starter | platoon interaction | TRUE | starter known pregame |
| slot_hitter_xwoba | hitter_stats_daily.xwoba | per-confirmed-batter latest as-of | per-slot quality | FALSE (M2-only in this usage) | `stat_date <= games.stats_through_date` |
| slot_hitter_iso | hitter_stats_daily.iso | per-confirmed-batter latest as-of | per-slot power | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_bb_pct | hitter_stats_daily.bb_pct | per-confirmed-batter latest as-of | per-slot OBP / plate skill | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_k_pct | hitter_stats_daily.k_pct | per-confirmed-batter latest as-of | per-slot whiff risk | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_barrel_pct | hitter_stats_daily.barrel_pct | per-confirmed-batter latest as-of | per-slot impact contact | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_hardhit_pct | hitter_stats_daily.hardhit_pct | per-confirmed-batter latest as-of | per-slot contact quality | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_xba | hitter_stats_daily.xba | per-confirmed-batter latest as-of | contact floor | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_xslg | hitter_stats_daily.xslg | per-confirmed-batter latest as-of | power floor | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_whiff_pct | hitter_stats_daily.whiff_pct | per-confirmed-batter latest as-of | swing-and-miss interaction | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_chase_pct | hitter_stats_daily.chase_pct | per-confirmed-batter latest as-of | discipline interaction | FALSE | `stat_date <= games.stats_through_date` |
| slot_hitter_pull_pct/fb_pct/ld_pct | hitter_stats_daily.pull_pct, fb_pct, ld_pct | per-confirmed-batter latest as-of | batted-ball fit to park and arsenal | FALSE | `stat_date <= games.stats_through_date` |
| starter_arsenal | pitch_arsenal_daily.pitch_type, usage_pct, velocity, spin, h_break, v_break, run_value, pitches | top pitch types by usage with small-sample filter | arsenal exposure map | TRUE | `stat_date <= games.stats_through_date` |
| batter_vs_pitchtype | batter_vs_pitchtype_daily.run_value, xwoba, slg, whiff_pct, chase_pct, pitches | per-confirmed-batter × starter pitch types; weighted by starter usage_pct | lineup-vs-arsenal matchup quality | FALSE (M2-only in true matchup use) | `stat_date <= games.stats_through_date` plus confirmed lineup only |
| starter_platoon_splits | pitcher_stats_daily.xwoba_vs_lhb, xwoba_vs_rhb, barrel_pct_vs_lhb, barrel_pct_vs_rhb | raw latest as-of | lineup handedness penalty/boost | TRUE | `stat_date <= games.stats_through_date` |
| starter_core_skill | pitcher_stats_daily.siera, xfip, k_bb_pct, gb_pct, xwoba_allowed, barrel_pct_allowed, velocity | raw latest as-of | starter base prevention | TRUE | `stat_date <= games.stats_through_date` |
| bullpen_usage_quality | bullpen_usage.bullpen_ip_last_3d, bullpen_ip_last_7d, pen_fip, available | raw | late-game run expectation | TRUE | pregame snapshot |
| park/weather context | games.*, stadiums.*, park_factors.* prior-safe fields | raw + derived environment interaction | run environment | TRUE | pregame/static; park factors prior-season only |
| lineup_shape_index | lineups + per-slot batter metrics | derived: order-weighted first-5 hitters quality, bottom-3 drag, handedness clustering | lineup concentration and sequencing | FALSE | confirmed lineup only |
| lineup_arsenal_fit_index | lineups + batter_vs_pitchtype_daily + pitch_arsenal_daily | derived weighted matchup score | core independent edge | FALSE | confirmed lineup only |
| lineup_platoon_index | lineups + players.bat_hand + pitcher splits | derived L/R interaction score | lineup-specific starter matchup | FALSE | confirmed lineup only |

## Section 3 — Layer 2 method + pipeline

**Method:** lineup-based matchup engine with scenario mixture centered on **order-weighted offensive fit** rather than team averages. The main object is a lineup run creation score against the opposing starter's actual pitch mix and platoon profile, then a separate degradation function once the game leaves the starter and hits the bullpen.

### Pipeline stages

1. **Confirmed lineup assembly**
   - Read `lineups` for both teams in batting order 1–9.
   - Join each batter to `players` handedness and latest safe daily hitter stats.
   - Reject if fewer than 9 confirmed hitters per side.

2. **Per-slot batter quality**
   - For each batting slot, create a hitter quality vector from `xwoba`, `xslg`, `iso`, `bb_pct`, `k_pct`, `barrel_pct`, `hardhit_pct`, `whiff_pct`, `chase_pct`.
   - Apply order weights: slots 1–4 matter most, 5–6 moderate, 7–9 least.

3. **Starter arsenal matchup**
   - Pull starter `pitch_arsenal_daily` rows.
   - Retain pitch types with meaningful usage and pitch count support.
   - For each lineup hitter, merge `batter_vs_pitchtype_daily` by pitch type.
   - Compute usage-weighted batter-vs-arsenal fit score:
     - positive run value / xwoba / SLG vs likely pitch mix raises expected damage
     - high whiff/chase vs the actual pitch mix lowers it
   - This is the key feature absent from Method 1.

4. **Platoon structure adjustment**
   - Count lineup left/right/switch hitters and where they appear.
   - Compare against starter `xwoba_vs_lhb` / `xwoba_vs_rhb` and `barrel_pct_vs_lhb` / `barrel_pct_vs_rhb`.
   - Boost if the lineup's heavier side aligns with the starter's weaker split, especially in top 5 slots.

5. **Lineup shape adjustment**
   - Compute:
     - top-5 concentration
     - bottom-3 drag
     - alternating-handedness / clustering
     - strikeout pockets
   - This changes not just mean runs but scenario shape; a brittle lineup creates more low-tail scenarios, while deep lineups create more sustained pressure paths.

6. **Starter workload and transition**
   - Estimate starter longevity from core skill + projected lineup resistance:
     - deep, low-chase, high-pitch-quality-fit lineups shorten starts
     - weak bottoms and strikeout-heavy orders lengthen starts
   - Transition to bullpen using bullpen quality/fatigue just like Method 1, but the **starter-phase share** is more sensitive to lineup specifics.

7. **Scenario generation**
   - Typical live scenarios:
     - lineup neutral conversion
     - top-of-order damage early
     - starter survives through weak bottom
     - bullpen exposure after high-pitch-count first half
     - platoon-advantaged stack cashes
   - These are materially different causal paths driven by the actual lineup.

8. **Weighting**
   - Derived from lineup fit dispersion, top-heaviness, starter fragility to this specific order, and bullpen stress.

9. **Output table**
   - Sorted by descending weight and emitted to contract.

### Bullpen uncertainty and starter→bullpen transition

Method 2 does not assume the same bullpen exposure as Method 1 for the same teams because the **actual lineup can change starter survival odds**. A patient top-of-order with strong pitch-type fit raises expected pitch count and early bullpen entry probability; a weak lower third can offset that by letting the starter recover through innings 4–6. This creates genuine independence from Method 1.

## Section 4 — Weighting logic

Using exact field names conceptually:

- Let `lineup_arsenal_fit_index` be scaled to [0,1].
- Let `lineup_shape_index` be scaled to [0,1], where higher = deeper/more dangerous order.
- Let `lineup_platoon_index` be scaled to [0,1].
- Let `starter_fragility_vs_lineup = f(starter_core_skill, lineup_arsenal_fit_index, lineup_shape_index, lineup_platoon_index)`.
- Let `bullpen_stress = f(bullpen_ip_last_3d, bullpen_ip_last_7d, available, pen_fip)`.

Rules:
- Base scenario weights start from:
  - neutral conversion = 0.30
  - top-order early damage = `0.16 + 0.20 * lineup_shape_index`
  - starter survives weak bottom = `0.15 + 0.14 * (1 - lineup_shape_index)`
  - bullpen exposure path = `0.16 + 0.18 * starter_fragility_vs_lineup`
  - platoon edge realized = `0.11 + 0.16 * lineup_platoon_index`
  - low-contact stall path = `0.12 + 0.12 * (1 - lineup_arsenal_fit_index)`
- If `starter_fragility_vs_lineup > 0.68`, add 0.05 to bullpen exposure path and subtract 0.03 from starter survives weak bottom and 0.02 from low-contact stall.
- If `lineup_shape_index < 0.38`, add 0.05 to low-contact stall and subtract 0.03 from top-order early damage and 0.02 from neutral conversion.
- If `lineup_platoon_index > 0.65`, add 0.04 to platoon edge realized.
- Normalize to 1.0.

## Section 5 — Layer 3 calibration (shared infrastructure — you do NOT author it)

For Method 2, shared calibration defaults to **identity** because no historical pick-time lineup feed exists yet. If later enabled, the quantity I would most want calibrated is **win probability conditioned on lineup-specific starter-exit effects**, since that is the area most vulnerable to live overreaction from true but noisy lineup information.

## Section 6 — Edge gate (Layer 4 thresholds you own)

```text
3u: edge ≥ 0.055    1u: 0.032 ≤ edge < 0.055    LEAN: 0.018 ≤ edge < 0.032    PASS: edge < 0.018
```

Price-ceiling / sweep rules:
- No 3u favorite beyond -170 equivalent.
- If Method 2 disagrees with Method 1 on side direction, consensus blocks the bet.
- If `dispersion_verdict = CAP`, max 1u.
- If lineup arrives unusually late and any side has fewer than 9 confirmed hitters, PASS.

## Section 7 — Totals gate

```text
3u: gap ≥ 1.00    1u: 0.65 ≤ gap < 1.00    LEAN: 0.35 ≤ gap < 0.65    PASS: gap < 0.35
```

Environmental modifiers:
- Reduce over threshold by 0.10 if `lineup_shape_index` and `lineup_arsenal_fit_index` are both high for at least one offense.
- Increase under threshold by 0.15 if both lineups are top-heavy but weak in slots 6–9.
- Increase all total thresholds by 0.15 if either bullpen `available = FALSE`.

## Section 8 — Dispersion rules

**Metric:** weighted total-run standard deviation from the scenario table alone.

- `OK` if `total_sd < 1.15`
- `CAP` if `1.15 <= total_sd < 1.55`
- `PASS` if `total_sd >= 1.55`

Additional lineup-instability override from the table alone:
- If top two scenario weights sum to `< 0.52`, demote one level.

## Section 9 — Execution declaration (mandatory)

**Option A — LLM estimation.**

The live Method 2 predictor is intentionally lineup-reasoning-native rather than executable here. At inference, I would:
1. read the confirmed order,
2. compute order-weighted hitter quality,
3. score each hitter against the starter's actual pitch mix from `pitch_arsenal_daily`,
4. aggregate top-order pressure, bottom-order drag, platoon concentration, and starter survival risk,
5. translate those into distinct starter/bullpen/game-environment scenarios,
6. weight them from lineup-driven fragility and depth,
7. emit the scenario table.

No deterministic market math is performed here; backend computes aggregate outputs.

### Worked example — full pipeline to final JSON

#### Example context

**Game:** `NYY@BOS_2026-06-18_1905`
**Away / team_a:** Yankees
**Home / team_b:** Red Sox
**Venue/weather:** Fenway, 78°F, light 9 mph breeze out to LF, park_factor_runs 1.03, park_factor_hr 1.05
**Confirmed starters:**
- **NYY SP (RHP):** four-seam 38%, slider 31%, changeup 17%, curve 14%; strong vs RHB, more vulnerable vs LHB (`xwoba_vs_lhb .336`, `xwoba_vs_rhb .289`)
- **BOS SP (RHP):** sinker 34%, cutter 27%, sweeper 21%, changeup 18%; average baseline skill, weaker vs LHB than RHB (`xwoba_vs_lhb .347`, `xwoba_vs_rhb .301`)

#### Confirmed lineup composition

**Yankees confirmed lineup vs BOS RHP**
1. L Soto-like bat — elite xwOBA / patience, strong vs cutter-change mix
2. R Judge-like bat — elite power, above-average vs sinker-sweeper
3. L high-OBP bat — strong platoon edge vs RHP
4. S power bat — good changeup damage
5. R average bat
6. L pull-power bat
7. R low-OBP bat
8. R glove-first bat
9. L contact bat

This lineup contains **4 left/switch bats in the top 6**, directly attacking the BOS starter's weaker split.

**Red Sox confirmed lineup vs NYY RHP**
1. L table-setter — good on-base skill
2. R contact bat
3. L impact bat — strong vs four-seam
4. R power bat — weaker vs sliders
5. L pull-power bat
6. R average bat
7. R high-K bat
8. L light bat
9. R defense-first bat

This lineup has some left-handed leverage, but the bottom third is weaker and there is a strikeout pocket in slots 6–9.

#### Step 1 — Order-weighted lineup quality

Using heavier weights on slots 1–4, moderate on 5–6, lighter on 7–9:

- **NYY lineup_shape_index = 0.67**
  - top-5 concentration strong
  - bottom-3 only mildly weak
  - enough left/right alternation to reduce relief matching ease

- **BOS lineup_shape_index = 0.54**
  - decent top half
  - noticeably weaker bottom third
  - more brittle if early traffic is stranded

#### Step 2 — Arsenal fit

Against the **BOS RHP sinker/cutter/sweeper/change** mix:
- NYY top 4 collectively show positive weighted run-value and xwOBA history versus cutter/change combinations.
- The two left-handed core bats also gain platoon benefit.
- Result: **NYY lineup_arsenal_fit_index = 0.71**

Against the **NYY RHP four-seam/slider/change/curve** mix:
- BOS top 3 fit is decent, but several lower-order bats show elevated whiff/chase against slider/change.
- Result: **BOS lineup_arsenal_fit_index = 0.57**

#### Step 3 — Platoon structure

- BOS starter weaker vs LHB and NYY places left/switch bats in premium slots.
  - **NYY lineup_platoon_index = 0.69**
- NYY starter weaker vs LHB too, but BOS concentrates some of that advantage in fewer impact slots and has less depth behind it.
  - **BOS lineup_platoon_index = 0.58**

#### Step 4 — Starter fragility versus this exact lineup

Combining starter core skill, lineup fit, shape, and platoon pressure:

- **BOS starter_fragility_vs_lineup = 0.66**
- **NYY starter_fragility_vs_lineup = 0.55**

Key point: this is where the confirmed lineup meaningfully moves the forecast. A generic team-average model might have NYY only modestly above baseline, but the actual confirmed NYY order creates:
- more lefty pressure in top slots,
- better fit to the specific cutter/change profile,
- higher early pitch-count risk for the BOS starter.

#### Step 5 — Bullpen stress

- BOS bullpen: moderate fatigue, usable -> **bullpen_stress = 0.46**
- NYY bullpen: fresher, slightly better quality -> **bullpen_stress = 0.34**

#### Step 6 — Scenario construction

From the live reasoning pipeline, I generate six lineup-native scenarios:

1. **Neutral conversion**
   Base lineup-specific expectation with no extreme starter survival deviation.

2. **Top-order early damage (NYY)**
   NYY's top four cash the platoon + cutter/change fit early.

3. **Starter survives weak bottom**
   BOS SP bends early but gets through NYY 7–9 twice, limiting damage.

4. **Bullpen exposure after high pitch count**
   BOS SP is forced out by the fifth because the confirmed NYY order runs counts and creates baserunners.

5. **Platoon edge realized**
   The left/switch NYY cluster specifically converts BOS starter's split weakness.

6. **Low-contact stall path**
   NYY creates some traffic but doesn't fully convert; BOS keeps game in midrange total.

#### Step 7 — Weights from Method 2 rules

Using the declared weighting logic for the focal offense (NYY vs BOS starter):

- neutral conversion = 0.30
- top-order early damage = `0.16 + 0.20*0.67 = 0.294`
- starter survives weak bottom = `0.15 + 0.14*(1-0.67) = 0.1962`
- bullpen exposure path = `0.16 + 0.18*0.66 = 0.2788`
- platoon edge realized = `0.11 + 0.16*0.69 = 0.2204`
- low-contact stall path = `0.12 + 0.12*(1-0.71) = 0.1548`

Adjustments:
- `lineup_platoon_index > 0.65`, so platoon edge realized `+0.04` -> `0.2604`
- `starter_fragility_vs_lineup` is 0.66, so the >0.68 fragility trigger does **not** fire
- `lineup_shape_index` is 0.67, so the low-shape trigger does **not** fire

Unnormalized sum = `1.4842`

Normalized weights:
- neutral conversion = `0.2021`
- top-order early damage = `0.1981`
- bullpen exposure path = `0.1878`
- platoon edge realized = `0.1755`
- starter survives weak bottom = `0.1322`
- low-contact stall path = `0.1043`

These are not a cosmetic clone of Method 1: the lineup-specific early-damage and platoon scenarios carry materially more weight because of the **confirmed handedness cluster and arsenal fit**.

#### Step 8 — Scenario run values

Run values below reflect the lineup-adjusted mean, not generic team averages:

- Neutral conversion: NYY 5.1, BOS 4.3
- Top-order early damage: NYY 6.2, BOS 4.1
- Bullpen exposure after high pitch count: NYY 6.5, BOS 4.4
- Platoon edge realized: NYY 5.8, BOS 4.2
- Starter survives weak bottom: NYY 4.2, BOS 4.1
- Low-contact stall path: NYY 3.9, BOS 4.0

Weighted mean total:
- `0.2021*9.4 + 0.1981*10.3 + 0.1878*10.9 + 0.1755*10.0 + 0.1322*8.3 + 0.1043*7.9`
- approximately **9.66 total runs**

Weighted total-run SD from scenario table:
- approximately **0.98**
- verdict = **OK**

#### Final JSON output

```json
{
  "game_id": "NYY@BOS_2026-06-18_1905",
  "dispersion_verdict": "OK",
  "scenarios": [
    {
      "scenario_id": 1,
      "title": "Neutral conversion",
      "weight": 0.2021,
      "team_a_runs": 5.1,
      "team_b_runs": 4.3,
      "total_runs": 9.4,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 2,
      "title": "Top-order early damage",
      "weight": 0.1981,
      "team_a_runs": 6.2,
      "team_b_runs": 4.1,
      "total_runs": 10.3,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 3,
      "title": "Bullpen exposure after high pitch count",
      "weight": 0.1878,
      "team_a_runs": 6.5,
      "team_b_runs": 4.4,
      "total_runs": 10.9,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 4,
      "title": "Platoon edge realized",
      "weight": 0.1755,
      "team_a_runs": 5.8,
      "team_b_runs": 4.2,
      "total_runs": 10.0,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 5,
      "title": "Starter survives weak bottom",
      "weight": 0.1322,
      "team_a_runs": 4.2,
      "team_b_runs": 4.1,
      "total_runs": 8.3,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 6,
      "title": "Low-contact stall path",
      "weight": 0.1043,
      "team_a_runs": 3.9,
      "team_b_runs": 4.0,
      "total_runs": 7.9,
      "winner_flag_team_a": 0
    }
  ]
}
```

## Section 10 — Calibration reporting

I would optimize live primarily for **Brier score** and **reliability curve quality**, because lineup-specific edges are only useful if not overstated. Expected raw bias: occasional **overreaction to extreme lineup news** when the actual bottom-third still suppresses sustained run creation; a future calibrator would likely shrink the most aggressive lineup-driven side moves.

## Feature importance ranking

1. **Lineup arsenal fit** (`batter_vs_pitchtype_daily` × `pitch_arsenal_daily`)
2. **Lineup shape / top-5 concentration vs bottom-3 drag**
3. **Starter platoon splits vs confirmed handedness distribution**
4. **Starter core skill**
5. **Bullpen fatigue/quality**
6. **Park/weather environment**
7. **Generic per-slot hitter quality**
