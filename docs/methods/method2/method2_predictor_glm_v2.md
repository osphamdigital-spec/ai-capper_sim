# method2_predictor_glm_v2.md

> **HELD:** glm has no api_model_settings.json entry yet — this predictor is authored and
> verified but will NOT fire live until glm's API is wired (per CLAUDE.md / OPEN_ITEMS).

## Section 1 — Philosophy
Method 2 leverages the actual confirmed batting order and granular arsenal matchup data to uncover edges hidden by team-level aggregates. The market often prices teams as monolithic offenses, but a lineup stacked with same-handed platoon advantages against a starter with specific pitch-type weaknesses can materially alter expected run expectancy. This predictor thrives on the timing of confirmed lineups to exploit these structural matchup advantages.

## Section 2 — Layer 1 Feature Manifest
| source | transformation | purpose | historical_safe | leakage_rule |
|---|---|---|---|---|
| `lineups.batting_order` | Raw passthrough | Confirm lineup construction | FALSE | `captured_at` <= prediction time |
| `players.bat_hand` | Raw passthrough | Platoon advantage mapping | FALSE | Static identity |
| `pitcher_stats_daily.xwoba_vs_lhb` | Raw passthrough | Starter platoon split adjustment | TRUE | `stat_date <= stats_through_date` |
| `pitcher_stats_daily.xwoba_vs_rhb` | Raw passthrough | Starter platoon split adjustment | TRUE | `stat_date <= stats_through_date` |
| `pitch_arsenal_daily.usage_pct` | Raw passthrough | Weighting matchup importance | TRUE | `stat_date <= stats_through_date` |
| `batter_vs_pitchtype_daily.xwoba` | Raw passthrough | Per-slot matchup run expectancy | FALSE | `stat_date <= stats_through_date` |
| `hitter_stats_daily.wrc_plus` | Team aggregate | Base offense fallback | TRUE | `stat_date <= stats_through_date` |
| `pitcher_stats_daily.fip` | Raw passthrough | Base pitching fallback | TRUE | `stat_date <= stats_through_date` |
| `games.park_factor_runs` | Raw passthrough | Park adjustment | TRUE | `year = <games season> - 1` |
| `bullpen_usage.pen_fip` | Raw passthrough | Bullpen runs allowed | TRUE | `game_id` match |

## Section 3 — Layer 2 Method + Pipeline
**Method:** LLM Estimation (Option A).
**Pipeline Stages:**
1. **Extract Confirmed Lineup**: Parse the `lineups` table for both teams to retrieve the 9 confirmed batters and their `bat_hand` from `players`.
2. **Retrieve Starter Arsenal**: Pull `pitch_arsenal_daily` for both starters, filtering the top 3 pitch types by `usage_pct`.
3. **Calculate Matchup xwOBA**: For each batter, retrieve their `batter_vs_pitchtype_daily.xwoba` against the starter's top pitch types. Weight these xwOBAs by `usage_pct` to generate a specific matchup xwOBA for each batting slot.
4. **Apply Platoon Splits**: If the batter's hand provides a platoon advantage, adjust the matchup xwOBA using the starter's `xwoba_vs_lhb` or `xwoba_vs_rhb`.
5. **Lineup Run Expectancy**: Convert the 9 batters' adjusted xwOBAs into an expected run total for the first 6 innings (expected starter IP).
6. **Bullpen Transition**: For innings 7-9, calculate expected runs using `bullpen_usage.pen_fip` against the lineup's aggregate strength.
7. **Park & Environment**: Apply `games.park_factor_runs` to the final expected runs.
8. **Scenario Generation**: Create 3 scenarios based on the lineup-arsenal matrix.

## Section 4 — Weighting Logic
Weights are derived from lineup-arsenal matchups:
- `matchup_dom_w`: If >4 batters in a lineup possess a favorable platoon advantage AND their matchup xwOBA exceeds .340, weight is 0.45.
- `lineup_pressure_w`: If the aggregate lineup `bb_pct` (from `hitter_stats_daily`) > 10%, indicating high pitch counts and early exits, weight is 0.30.
- `neutral_w`: Fallback weight set to 0.25, adjusted so all weights sum strictly to 1.0.
If neither condition is met, `neutral_w` increases to 0.50, `matchup_dom_w` drops to 0.25, and `lineup_pressure_w` drops to 0.25.

## Section 5 — Layer 3 Calibration
Method 2 calibration defaults to `identity`. If a live or historical pick-time lineup feed enables historical fitting in the future, I would most want **win-probability** calibrated to correct the LLM's tendency to overvalue platoon advantages in specific small-sample matchups.

## Section 6 — Edge Gate (Layer 4 Thresholds)
```
3u: edge >= 0.05    1u: 0.03 <= edge < 0.05    LEAN: 0.015 <= edge < 0.03    PASS: edge < 0.015
```
Price-ceiling rule: PASS if implied probability > 0.75.

## Section 7 — Totals Gate
```
3u: gap >= 1.5    1u: 1.0 <= gap < 1.5    LEAN: 0.5 <= gap < 1.0    PASS: gap < 0.5
```
Environmental modifiers: If `wind_effect` in ('out_to_lf', 'out_to_rf'), reduce gap threshold by 0.25. If `temp_f` < 50, increase gap threshold by 0.25.

## Section 8 — Dispersion Rules
**Metric:** Weighted Standard Deviation of `total_runs` across the scenario table.
- `PASS` if weighted SD > 2.5
- `CAP` if 1.5 < weighted SD <= 2.5
- `OK` if weighted SD <= 1.5

## Section 9 — Execution Declaration
**Option A — LLM Estimation**
The pipeline executes via structured reasoning over the inputs:
1. Identify the 9 batters for the away and home teams from `lineups`.
2. Extract `bat_hand` for each batter.
3. Pull the opposing starter's top 3 pitch types by `usage_pct`.
4. For each batter, compute weighted matchup xwOBA: `(xwOBA_vs_pt1 * usage_pct1) + (xwOBA_vs_pt2 * usage_pct2) + (xwOBA_vs_pt3 * usage_pct3)`.
5. Apply platoon adjustment: If batter is LHB and pitcher is RHB, multiply matchup xwOBA by (`xwoba_vs_lhb` / `xwoba_allowed`).
6. Sum the 9 matchup xwOBAs, divide by 9, and multiply by a linear weight converter (e.g., 2.0) to estimate Runs/9 for the starter.
7. Estimate Starter Runs = (Runs/9) * (Expected IP / 9).
8. Estimate Bullpen Runs = `pen_fip` * ((9 - Expected IP) / 9) * Park Factor.
9. Total Expected Runs = Starter Runs + Bullpen Runs.
10. Generate Scenarios:
    - *Matchup Dominance*: Scale expected runs by 0.75 (Starter dominates the specific lineup).
    - *Lineup Pressure*: Scale expected runs by 1.20 (Lineup forces early exit).
    - *Neutral Flow*: Scale expected runs by 1.00.
11. Apply dynamic weights from Section 4. Ensure no ties by adding 0.1 runs to the home team in the Neutral Flow scenario if runs are equal.

### Worked Game Example
**Context:** Away team (LAD) faces Home team (NYY). LAD lineup features 4 LHBs with strong matchup xwOBAs (> .340) against the NYY right-handed starter's slider/fastball combo. NYY lineup has moderate matchup values. LAD expected runs calculated at 4.80, NYY at 4.20.

**Execution:**
- **Scenario 1 (Matchup Dominance):** LAD exploits platoon advantage heavily. LAD runs = 4.80 * 1.15 = 5.52 -> rounded 5.50. NYY runs = 4.20 * 0.85 = 3.57 -> rounded 3.60. Total = 9.10. Weight = 0.45.
- **Scenario 2 (Lineup Pressure):** High pitch count forces NYY pen early. LAD runs = 4.80 * 1.10 = 5.28 -> rounded 5.30. NYY runs = 4.20 * 1.05 = 4.41 -> rounded 4.40. Total = 9.70. Weight = 0.30.
- **Scenario 3 (Neutral Flow):** Standard progression. LAD runs = 4.80 -> 4.80. NYY runs = 4.20 -> 4.20. Total = 9.00. Weight = 0.25.
*All weights sum to 1.00. No ties. Totals within 6-11 range.*

**Output JSON:**
```json
{
  "game_id": "2024-06-15-LAD-NYY",
  "dispersion_verdict": "OK",
  "scenarios": [
    {
      "scenario_id": 1,
      "title": "Matchup Dominance",
      "weight": 0.4500,
      "team_a_runs": 5.50,
      "team_b_runs": 3.60,
      "total_runs": 9.10,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 2,
      "title": "Lineup Pressure",
      "weight": 0.3000,
      "team_a_runs": 5.30,
      "team_b_runs": 4.40,
      "total_runs": 9.70,
      "winner_flag_team_a": 1
    },
    {
      "scenario_id": 3,
      "title": "Neutral Game Flow",
      "weight": 0.2500,
      "team_a_runs": 4.80,
      "team_b_runs": 4.20,
      "total_runs": 9.00,
      "winner_flag_team_a": 1
    }
  ]
}
```

## Section 10 — Calibration Reporting
I am optimizing for **Brier score** and **reliability curve**. I expect the shared calibrator (if applied later) to correct overconfidence in matchup-driven scenarios, particularly shrinking the extreme edges created by favorable platoon configurations.

## Feature Importance Ranking (Documentation Only)
1. `batter_vs_pitchtype_daily.xwoba` (Primary driver of matchup edge)
2. `lineups.batting_order` (Determines who participates in the matchup)
3. `pitch_arsenal_daily.usage_pct` (Weights the batter's specific xwOBA)
4. `pitcher_stats_daily.xwoba_vs_lhb` / `xwoba_vs_rhb` (Platoon split magnitude)
5. `players.bat_hand` (Platoon key)
6. `pitcher_stats_daily.fip` (Baseline pitching fallback)
7. `hitter_stats_daily.wrc_plus` (Baseline offense fallback)
8. `games.park_factor_runs` (Environmental multiplier)
9. `bullpen_usage.pen_fip` (Late-game run allowance)
