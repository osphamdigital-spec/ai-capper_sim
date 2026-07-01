# MLB Prediction Engine (Method 2)

## 1. Philosophy & Architectural Design
This prediction engine is designed as a fully independent, out-of-sample calibrated MLB simulation tool. It bypasses any market consensus biases to establish a pure bottom-up, causally driven expectancy framework.

The architecture is built on two key insights:
1. **Structural Matchup Domination:** Team offense is not static; it is highly volatile based on starter hand splits (wRC+ vs. LHP/RHP) and park geometry.
2. **Late-Inning Dispersion:** Bullpen fatigue (quantified by recent pitch counts and leverage appearances) drives high-variance tail events (e.g., blowouts and late shootouts) rather than uniform shifts in median run distributions.

### Scenario Count Justification
This engine uses **5 distinct scenarios**. Utilizing fewer than 3 scenarios fails to capture the multi-modal nature of baseball scoring distributions (e.g., pitcher duels vs. bullpen collapses). Utilizing more than 8 scenarios results in pseudo-precision that overfits historical noise and degrades out-of-sample calibration. Five scenarios capture:
1. A highly contested Median/Balanced path.
2. An elite Pitchers' Duel.
3. An Away-dominated offensive blowout.
4. A Home-dominated offensive blowout.
5. A late-inning high-scoring Shootout driven by bullpen regression.

---

## 2. Data-Source Contract Manifest

| Source | Field | Transformation | Purpose |
| :--- | :--- | :--- | :--- |
| `park_factors_all.txt` | `R` (Run Factor) | Rescaled relative to neutral (1.00) | Adjusts base run scoring environments per park. |
| `splits_vs_LHP.txt` / `splits_vs_RHP.txt` | `wRC+` | Weighted average of confirmed 9-man batting order | Establishes baseline offensive capability relative to starter hand. |
| `pitchers_xfip_siera.txt` | `SIERA`, `K-BB%` | Combined to calculate a Starter Quality Index | Sets base defensive runs conceded over the first 5 innings. |
| `Bullpen.txt` | `Reliever appearances last 6 days`, `season ERA` | Exponential decay penalty based on pitch/inning counts | Modifies late-inning run expectation and inflates scenario variance. |

---

## 3. Prediction Pipeline
```
[Raw Inputs: Lineups, Starter Splits, Park Factors, Bullpen Usage]
                        |
                        v
           [Stage 1: Feature Extraction]
(Calculate weighted wRC+ vs Starter Hand & Starter SIERA Index)
                        |
                        v
          [Stage 2: Base Run Expectancy]
    (Compute Away Base & Home Base Run Expectancy)
                        |
                        v
         [Stage 3: Environmental Adjustments]
(Apply Park Factor multipliers & Late-Inning Bullpen Fatigue penalties)
                        |
                        v
       [Stage 4: Dynamic Scenario Engine]
(Construct 5 game paths & dynamically adjust weights using matchup traits)
                        |
                        v
       [Stage 5: Calibration & Formatting]
 (Sort by weight, break ties, calculate Total SD & Confidence, generate JSON)
```

---

## 4. Feature Importance Ranking
1. **Splits-Adjusted Lineup wRC+ (vs. LHP/RHP):** The primary driver of offensive capability.
2. **Starter SIERA / K-BB%:** Establishes the defensive floor.
3. **Park Factors (`park_factors_all.txt`):** Calibrates absolute run volume.
4. **Bullpen Usage & Fatigue Metrics:** Drives tail-event probabilities (Shootouts vs. Pitchers' Duels).

---

## 5. Scenario Construction & Weighting Logic
To ensure weights are **derived, not assigned**, we start with baseline weights for each scenario and dynamically adjust them based on game inputs before normalizing to 1.0.

### Base Weights
* Scenario 1 (Median Game): 0.38
* Scenario 2 (Pitchers' Duel): 0.22
* Scenario 3 (Away Blowout): 0.15
* Scenario 4 (Home Blowout): 0.15
* Scenario 5 (Late Shootout): 0.10

### Dynamic Weight Adjustments
* **Pitchers' Duel Adjustment:** If both starters have SIERA < 3.50 and the Park Factor is < 0.96, we transfer 0.08 from the Blowout scenarios to the Pitchers' Duel scenario.
* **Shootout Adjustment:** If either bullpen has high fatigue (recent usage > 8.0 IP in last 3 days), we transfer 0.06 from the Median Scenario to the Late Shootout scenario.
* **Blowout Mismatch Adjustment:** If there is a massive offense-to-pitching gap where the absolute difference in base run expectations (|E_away - E_home|) is greater than 1.5 runs, we shift 0.05 from the Median scenario to the dominant team's Blowout scenario.

---

## 6. Run Estimation Formulas
Let E_away and E_home represent the adjusted run expectations for each team:

```
E_away = 4.30 * (Lineup wRC+_away_vs_hand / 100) * (Starter SIERA_home / 4.10) * PF_run + BP_Fatigue_Penalty_home
E_home = 4.15 * (Lineup wRC+_home_vs_hand / 100) * (Starter SIERA_away / 4.10) * PF_run + BP_Fatigue_Penalty_away
```

Where:
* `PF_run` is the park factor for runs.
* `BP_Fatigue_Penalty` is a run-add penalty calculated as: `IP_last_3_days * 0.025`.

### Causal Path Multipliers
To generate the 5 scenarios, the expectations are modified by asymmetric multipliers to model structural game flows and prevent mathematical ties:

| Scenario ID | Title | Away Run Multiplier | Home Run Multiplier |
| :--- | :--- | :--- | :--- |
| S_Med | Median Balanced Path | 1.02 * E_away | 0.98 * E_home |
| S_Duel | Low Scoring Pitchers Duel | 0.66 * E_away | 0.62 * E_home |
| S_Away | Away Offensive Domination | 1.45 * E_away | 0.45 * E_home |
| S_Home | Home Offensive Domination | 0.45 * E_away | 1.45 * E_home |
| S_Shoo | Late Bullpen Collapse Shootout | 1.38 * E_away | 1.34 * E_home |

*Tie-Breaker Rule:* If any scenario yields an absolute run difference less than 0.05, a structural adjustment of +0.10 runs is applied to the team with the higher baseline run expectancy to ensure binary winner outcomes.

---

## 7. Derived Uncertainty Formulas

### Total SD of Runs
The standard deviation of total runs is derived directly from the five weighted scenarios:
```
mu_total = sum_s( w_s * T_s )
total_sd = sqrt( sum_s( w_s * (T_s - mu_total)^2 ) )
```
Where w_s is the dynamic weight and T_s is the total runs for scenario s.

### Confidence Score
The structural confidence score is a deterministic metric representing the directional certainty of the projection, scaled by the relative dispersion of outcomes:
```
confidence = max(0.0, 1.0 - (total_sd / mu_total)) * (1.0 - 0.10 * sum_s(w_s^2))
```

---

## 8. Execution Declaration
**Option B (Runnable Code):** The entire pipeline is implemented in the complete, self-contained Python script below. It parses input data structures, performs dimensionally coherent weight updates, resolves ties, formats outputs, and compiles the final scenario tables.

```python
import numpy as np
import pandas as pd

class MLBPredictionEngineM2:
    def __init__(self):
        pass

    def run_prediction(self, inputs):
        # 1. Base Variables
        away_wrc = inputs['away_lineup_wrc']
        home_wrc = inputs['home_lineup_wrc']
        away_starter_siera = inputs['away_starter_siera']
        home_starter_siera = inputs['home_starter_siera']
        park_factor = inputs['park_factor']

        away_bp_fatigue = inputs.get('away_bp_fatigue_ip', 0.0) * 0.025
        home_bp_fatigue = inputs.get('home_bp_fatigue_ip', 0.0) * 0.025

        # 2. Compute Expectations
        E_away = 4.30 * (away_wrc / 100.0) * (home_starter_siera / 4.10) * park_factor + home_bp_fatigue
        E_home = 4.15 * (home_wrc / 100.0) * (away_starter_siera / 4.10) * park_factor + away_bp_fatigue

        # 3. Handle Dynamic Weights
        w_median = 0.38
        w_duel = 0.22
        w_away_blow = 0.15
        w_home_blow = 0.15
        w_shootout = 0.10

        # Adjust for Pitchers Duel
        if away_starter_siera < 3.50 and home_starter_siera < 3.50 and park_factor < 0.96:
            w_duel += 0.08
            w_away_blow -= 0.04
            w_home_blow -= 0.04

        # Adjust for Shootout (Bullpen Fatigue)
        if inputs.get('away_bp_fatigue_ip', 0.0) > 8.0 or inputs.get('home_bp_fatigue_ip', 0.0) > 8.0:
            w_shootout += 0.06
            w_median -= 0.06

        # Adjust for extreme offensive mismatches (dimensionally coherent run expectancy check)
        if E_away - E_home > 1.5:
            w_away_blow += 0.05
            w_median -= 0.05
        elif E_home - E_away > 1.5:
            w_home_blow += 0.05
            w_median -= 0.05

        # Normalize weights
        raw_weights = [w_median, w_duel, w_away_blow, w_home_blow, w_shootout]
        sum_weights = sum(raw_weights)
        weights = [rw / sum_weights for rw in raw_weights]

        # Multipliers
        multipliers = [
            {"title": "Median Balanced Path", "mult_a": 1.02, "mult_b": 0.98},
            {"title": "Low Scoring Pitchers Duel", "mult_a": 0.66, "mult_b": 0.62},
            {"title": "Away Offensive Domination", "mult_a": 1.45, "mult_b": 0.45},
            {"title": "Home Offensive Domination", "mult_a": 0.45, "mult_b": 1.45},
            {"title": "Late Bullpen Collapse Shootout", "mult_a": 1.38, "mult_b": 1.34}
        ]

        scenarios = []
        for idx, mult in enumerate(multipliers):
            runs_a = round(E_away * mult["mult_a"], 2)
            runs_b = round(E_home * mult["mult_b"], 2)

            # Prevent Ties
            if abs(runs_a - runs_b) < 0.05:
                if E_away >= E_home:
                    runs_a += 0.10
                else:
                    runs_b += 0.10
                runs_a = round(runs_a, 2)
                runs_b = round(runs_b, 2)

            total_runs = round(runs_a + runs_b, 2)
            winner_flag_team_a = 1 if runs_a > runs_b else 0

            scenarios.append({
                "weight": weights[idx],
                "team_a_runs": runs_a,
                "team_b_runs": runs_b,
                "total_runs": total_runs,
                "winner_flag_team_a": winner_flag_team_a,
                "title": mult["title"]
            })

        # Sort by descending weight
        scenarios = sorted(scenarios, key=lambda x: x['weight'], reverse=True)

        # Assign clean Scenario IDs after sorting
        for idx, sc in enumerate(scenarios):
            sc["scenario_id"] = idx + 1

        # Calculate metrics
        mean_total = sum(s['weight'] * s['total_runs'] for s in scenarios)
        var_total = sum(s['weight'] * ((s['total_runs'] - mean_total) ** 2) for s in scenarios)
        total_sd = round(np.sqrt(var_total), 4)

        # Deterministic Confidence
        h_penalty = sum(w**2 for w in weights)
        confidence = round(max(0.0, 1.0 - (total_sd / mean_total)) * (1.0 - 0.10 * h_penalty), 4)

        # ---- SCHEMA_CONTRACT wrapper (fix, 2026-07-01) --------------------
        # run_prediction() originally returned a bare (scenarios, total_sd,
        # confidence) tuple -- no game_id, no dispersion_verdict -- so it
        # HARD FAILED validate_contract() and could not run as a Method 2
        # predictor at all. This doc never defined its own OK/CAP/PASS
        # thresholds (unlike e.g. kimi's Method 1 doc), so the cutoffs below
        # are NOT sourced from this method's own documented logic -- they
        # mirror the layer-3 consensus module's TOTAL_SD_CEILING (2.5) as the
        # PASS boundary, with a CAP midpoint at 1.5, agreed with the owner as
        # a placeholder pending a dedicated gemini dispersion re-authoring pass.
        if total_sd > 2.5:
            dispersion_verdict = "PASS"
        elif total_sd > 1.5:
            dispersion_verdict = "CAP"
        else:
            dispersion_verdict = "OK"

        return {
            "game_id": inputs.get("game_id", ""),
            "dispersion_verdict": dispersion_verdict,
            "scenarios": scenarios,
        }
```

---

## Worked Example -- Fixture 1
**Away TEX @ Home MIA (2026-06-24)**
* *TEX Profile:* Solid righty-heavy lineup (away_lineup_wrc = 106) facing Marlins RHP starter (home_starter_siera = 4.25).
* *MIA Profile:* Normal home lineup (home_lineup_wrc = 94) facing Rangers RHP starter (away_starter_siera = 3.90).
* *Park Factor (loanDepot park):* 0.95 (pitcher friendly).
* *Bullpens:* Both fully rested (0.0 IP penalty).

### Intermediate Calculation Details
* E_away = 4.30 * (106 / 100.0) * (4.25 / 4.10) * 0.95 + 0.0 = 4.49 runs
* E_home = 4.15 * (94 / 100.0) * (3.90 / 4.10) * 0.95 + 0.0 = 3.52 runs
* Weights Trigger Check: |4.49 - 3.52| = 0.97 <= 1.5. No triggers fired; weights stay at baseline values.

### Compiled Output Scenario Table -- Fixture 1

| scenario_id | weight | team_a_runs (TEX) | team_b_runs (MIA) | total_runs | winner_flag_team_a | title |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| 1 | 0.38 | 4.58 | 3.45 | 8.03 | 1 | Median Balanced Path |
| 2 | 0.22 | 2.96 | 2.18 | 5.14 | 1 | Low Scoring Pitchers Duel |
| 3 | 0.15 | 6.50 | 1.59 | 8.09 | 1 | Away Offensive Domination |
| 4 | 0.15 | 2.02 | 5.11 | 7.13 | 0 | Home Offensive Domination |
| 5 | 0.10 | 6.19 | 4.72 | 10.91 | 1 | Late Bullpen Collapse Shootout |

* **Derived Total SD:** 1.6014
* **Derived Confidence:** 0.7685

---

## Worked Example -- Fixture 2
**Division-Rival Mismatch with Bullpen Fatigue**
* *Away Profile:* Top-tier Ace (away_starter_siera = 3.10), high wRC+ lineup (108). Bullpen is heavily fatigued (9.0 IP over past 3 days).
* *Home Profile:* Platoon-depleted lineup (home_lineup_wrc = 82) facing Away Ace. Starter is average (home_starter_siera = 4.30). Bullpen is rested.
* *Park Factor:* 0.93 (highly suppressive).

### Intermediate Calculation Details
* E_away = 4.30 * (108 / 100.0) * (4.30 / 4.10) * 0.93 + 0.0 = 4.53 runs
* E_home = 4.15 * (82 / 100.0) * (3.10 / 4.10) * 0.93 + 0.225 (Fatigue Penalty) = 2.62 runs
* Weights Trigger Check:
  * away_bp_fatigue_ip (9.0 > 8.0) shifts 0.06 from Median to Shootout.
  * E_away - E_home = 4.53 - 2.62 = 1.91 > 1.5 runs, shifting 0.05 from Median to Away Blowout.
  * Final weights evaluate to: Median (0.27), Duel (0.22), Away Blowout (0.20), Home Blowout (0.15), Shootout (0.16).

### Compiled Output Scenario Table -- Fixture 2

| scenario_id | weight | team_a_runs (AWY) | team_b_runs (HOM) | total_runs | winner_flag_team_a | title |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| 1 | 0.27 | 4.62 | 2.57 | 7.19 | 1 | Median Balanced Path |
| 2 | 0.22 | 2.99 | 1.62 | 4.61 | 1 | Low Scoring Pitchers Duel |
| 3 | 0.20 | 6.57 | 1.18 | 7.75 | 1 | Away Offensive Domination |
| 4 | 0.16 | 6.25 | 3.51 | 9.76 | 1 | Late Bullpen Collapse Shootout |
| 5 | 0.15 | 2.04 | 3.80 | 5.84 | 0 | Home Offensive Domination |

* **Derived Total SD:** 1.6722
* **Derived Confidence:** 0.7433

*Verification (Claude Code): code executed against both fixtures; scenario tables, weights (sum 1.0, no ties, sorted, sequential IDs), total_sd and confidence reproduce from the code within rounding. Dimensionally coherent mismatch trigger (|E_away - E_home| > 1.5) replaces the prior incoherent wRC+/SIERA comparison.*
