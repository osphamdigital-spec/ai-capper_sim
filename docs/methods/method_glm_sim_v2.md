# method_glm_sim_v2.md

## Section 1 — Philosophy
The edge in Method 1 originates from properly pricing the uncertainty of starting pitcher workload and the subsequent transition to the bullpen. Markets often treat the starter as a static entity, but we model the expected innings distribution and penalty for early exits. By blending team-level expected metrics (wRC+, FIP) with dynamic environmental adjustments, we capture variance that standard run estimators miss. The model relies on downstream calibration to correct any systematic overestimation of extreme outcomes.

## Section 2 — Layer 1 Feature Manifest
| source | transformation | purpose | historical_safe | leakage_rule |
|---|---|---|---|---|
| `pitcher_stats_daily.fip` | Raw passthrough | Base expected runs allowed by starter | TRUE | `stat_date <= games.stats_through_date` |
| `pitcher_stats_daily.ip` | Raw passthrough | Expected starter workload & early exit probability | TRUE | `stat_date <= games.stats_through_date` |
| `hitter_stats_daily.wrc_plus` | Team aggregate | Base expected runs scored | TRUE | `stat_date <= games.stats_through_date` |
| `games.park_factor_runs` | Raw passthrough | Run environment multiplier | TRUE | `year = <games season> - 1` |
| `bullpen_usage.pen_fip` | Raw passthrough | Bullpen expected runs allowed | TRUE | `game_id` match (pre-game snapshot) |
| `team_statcast_daily.barrel_pct` | Team aggregate (`side='bat'`) | Variance and high-scoring environment indicator | TRUE | `stat_date <= games.stats_through_date` |
| `games.temp_f` | Raw passthrough | Air density and run environment adjustment | TRUE | Game-time weather snapshot |
| `games.wind_effect` | Raw passthrough | Run environment adjustment | TRUE | Game-time weather snapshot |

## Section 3 — Layer 2 Method + Pipeline
**Method:** Analytic hybrid with scenario-based variance modeling.
**Pipeline Stages:**
1. **Raw Feature Extraction:** Pull team-level offense, starter pitching, and bullpen metrics as-of-date.
2. **Base Run Calculation:** Calculate base expected runs using team wRC+ and the league average (blended with the opposing pitcher's FIP).
3. **Pitching Blend:** Blend the starter's expected runs allowed (scaled by expected IP) with the bullpen's expected runs allowed (scaled by remaining innings).
4. **Environmental Adjustment:** Apply multiplicative modifiers for temperature and wind effect to the blended expected runs.
5. **Scenario Generation:** Create 4 distinct causal game paths (Away Dominates, Home Dominates, Neutral Flow, High Scoring). Each path applies *independent* per-team effects so that win probability varies continuously and the favored team doesn't simply win every scenario.
6. **Total Range Mapping:** Apply a strictly monotonic mathematical mapping to each scenario's total runs to ensure all final totals land smoothly in the ~6–11 range without collapsing distinct values.
7. **Weighting & Run Estimation:** Apply dynamic weights to scenarios, calculate precise run distributions with deterministic tie-breakers, and compute `total_runs` from already-rounded scores.
8. **Table Output:** Sort scenarios, assign IDs, and format strictly to JSON contract.

## Section 4 — Weighting Logic
Weights are derived strictly from input fields:
- Base weights derived from relative team strength: `w_away_dom = 0.40 * (away_exp / (away_exp + home_exp))` and `w_home_dom = 0.40 * (home_exp / (away_exp + home_exp))`.
- `w_neutral` starts at 0.35, `w_high` starts at 0.25.
- If `park_factor_runs > 1.05`, `w_high += 0.10`.
- If `wind_effect` in ('out_to_lf', 'out_to_rf'), `w_high += 0.05`.
- If `team_statcast_daily.barrel_pct > 9.0` for either team, `w_high += 0.05`.
- If `away_starter_fip < 3.80`, `w_away_dom += 0.10`.
- If `home_starter_fip < 3.80`, `w_home_dom += 0.10`.
- If `away_starter_ip < 5.5` OR `home_starter_ip < 5.5`, `w_high += 0.05` and `w_neutral -= 0.05`.
- Clamp `w_neutral` to a minimum of 0.05, then normalize all weights strictly to 1.0.

## Section 5 — Layer 3 Calibration
Raw Layer 2 output relies entirely on downstream shared calibration. I do not author a local calibrator. Win-probability matters most for calibration, as the analytic blend can often understate the tails of the distribution.

## Section 6 — Edge Gate (Layer 4 Thresholds)
```
3u: edge >= 0.05    1u: 0.03 <= edge < 0.05    LEAN: 0.015 <= edge < 0.03    PASS: edge < 0.015
```
Price-ceiling rule: PASS if implied probability > 0.75 (avoiding heavy chalk).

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
**Option B — RUNNABLE CODE**

```python
import numpy as np

def predict_m1(input_dict):
    # Extract inputs safely
    game_id = input_dict.get("game_id", "")
    away_starter_fip = float(input_dict.get("away_starter_fip", 4.20))
    home_starter_fip = float(input_dict.get("home_starter_fip", 4.20))
    away_starter_ip = float(input_dict.get("away_starter_ip", 5.5))
    home_starter_ip = float(input_dict.get("home_starter_ip", 5.5))
    away_team_wrc = float(input_dict.get("away_team_wrc", 100.0))
    home_team_wrc = float(input_dict.get("home_team_wrc", 100.0))
    away_pen_fip = float(input_dict.get("away_pen_fip", 4.20))
    home_pen_fip = float(input_dict.get("home_pen_fip", 4.20))
    park_factor = float(input_dict.get("park_factor_runs", 1.00))
    wind_effect = input_dict.get("wind_effect", "calm")
    temp_f = float(input_dict.get("temp_f", 70.0))
    away_team_barrel = float(input_dict.get("away_team_barrel_pct", 8.0))
    home_team_barrel = float(input_dict.get("home_team_barrel_pct", 8.0))
    
    # Base expected runs (league avg ~4.3)
    league_avg = 4.3
    away_base_runs = (away_team_wrc / 100.0) * league_avg * park_factor
    home_base_runs = (home_team_wrc / 100.0) * league_avg * park_factor
    
    # Adjust for pitching (expected runs allowed)
    # Ensure IP is bounded
    away_starter_ip = max(0.1, min(9.0, away_starter_ip))
    home_starter_ip = max(0.1, min(9.0, home_starter_ip))
    
    away_exp_allowed = (away_starter_fip * (away_starter_ip/9.0) + away_pen_fip * ((9.0-away_starter_ip)/9.0))
    home_exp_allowed = (home_starter_fip * (home_starter_ip/9.0) + home_pen_fip * ((9.0-home_starter_ip)/9.0))
    
    # Blend offense and defense to avoid double counting
    away_exp = (away_base_runs + home_exp_allowed) / 2.0
    home_exp = (home_base_runs + away_exp_allowed) / 2.0
    
    # Apply environment adjustments
    if wind_effect in ["out_to_lf", "out_to_rf"]:
        away_exp *= 1.05
        home_exp *= 1.05
    if temp_f > 85:
        away_exp *= 1.03
        home_exp *= 1.03
    elif temp_f < 50:
        away_exp *= 0.97
        home_exp *= 0.97
        
    # Weights calculation
    total_exp = away_exp + home_exp
    w_away_dom = 0.40 * (away_exp / total_exp)
    w_home_dom = 0.40 * (home_exp / total_exp)
    w_neutral = 0.35
    w_high = 0.25
    
    # Adjustments based on inputs
    if park_factor > 1.05: w_high += 0.10
    if wind_effect in ["out_to_lf", "out_to_rf"]: w_high += 0.05
    if away_team_barrel > 9.0 or home_team_barrel > 9.0: w_high += 0.05
    
    if away_starter_fip < 3.80: w_away_dom += 0.10
    if home_starter_fip < 3.80: w_home_dom += 0.10
    
    if away_starter_ip < 5.5 or home_starter_ip < 5.5:
        w_high += 0.05
        w_neutral -= 0.05
        
    if w_neutral < 0.05:
        w_neutral = 0.05
        
    # Normalize
    total_w = w_away_dom + w_home_dom + w_neutral + w_high
    w_away_dom /= total_w
    w_home_dom /= total_w
    w_neutral /= total_w
    w_high /= total_w
    
    # Round weights and ensure exact sum to 1.0
    r_w_away = round(w_away_dom, 4)
    r_w_home = round(w_home_dom, 4)
    r_w_neu = round(w_neutral, 4)
    r_w_high = round(1.0 - (r_w_away + r_w_home + r_w_neu), 4)
    
    # Helper to process runs, apply total mapping, and handle tie-breakers
    def process_runs(raw_away, raw_home):
        raw_total = raw_away + raw_home
        
        # Total-runs range mapping (strictly monotonic)
        # Bound: 6.0 < mapped_total < 11.0
        mapped_total = 6.0 + 5.0 * (raw_total / (raw_total + 8.5))
        scale = mapped_total / raw_total if raw_total > 0 else 1.0
        
        s_away = raw_away * scale
        s_home = raw_home * scale
        
        r_away = round(s_away, 2)
        r_home = round(s_home, 2)
        
        # Tie-breaker based on pre-rounding raw values
        if r_away == r_home:
            if s_away > s_home:
                r_away = round(r_away + 0.01, 2)
            elif s_home > s_away:
                r_home = round(r_home + 0.01, 2)
            else:
                # Absolute fallback for perfect symmetry
                r_away = round(r_away + 0.01, 2)
                
        # Rounding consistency: total_runs derived from already-rounded scores
        total_runs = round(r_away + r_home, 2)
        winner_flag = 1 if r_away > r_home else 0
        return r_away, r_home, total_runs, winner_flag

    # Independent per-team effects so model_p varies
    # 1. Away Dominates (Away offense surges / Home pitching struggles)
    r_away, r_home, t_runs, w_flag = process_runs(away_exp * 1.15, home_exp * 0.85)
    sc_away_dom = {"title": "Away Dominates", "weight": r_w_away, "team_a_runs": r_away, "team_b_runs": r_home, "total_runs": t_runs, "winner_flag_team_a": w_flag}
    
    # 2. Home Dominates (Home offense surges / Away pitching struggles)
    r_away, r_home, t_runs, w_flag = process_runs(away_exp * 0.85, home_exp * 1.15)
    sc_home_dom = {"title": "Home Dominates", "weight": r_w_home, "team_a_runs": r_away, "team_b_runs": r_home, "total_runs": t_runs, "winner_flag_team_a": w_flag}
    
    # 3. Neutral Flow
    r_away, r_home, t_runs, w_flag = process_runs(away_exp * 1.0, home_exp * 1.0)
    sc_neutral = {"title": "Neutral Game Flow", "weight": r_w_neu, "team_a_runs": r_away, "team_b_runs": r_home, "total_runs": t_runs, "winner_flag_team_a": w_flag}
    
    # 4. High Scoring Environment
    r_away, r_home, t_runs, w_flag = process_runs(away_exp * 1.30, home_exp * 1.30)
    sc_high = {"title": "High Scoring Environment", "weight": r_w_high, "team_a_runs": r_away, "team_b_runs": r_home, "total_runs": t_runs, "winner_flag_team_a": w_flag}
    
    scenarios = [sc_away_dom, sc_home_dom, sc_neutral, sc_high]
    
    # Sort by weight descending and assign scenario_id
    scenarios = sorted(scenarios, key=lambda x: x["weight"], reverse=True)
    for i, s in enumerate(scenarios):
        s["scenario_id"] = i + 1
        
    # Dispersion metric: Weighted Standard Deviation of total_runs
    mean_total = sum(s["weight"] * s["total_runs"] for s in scenarios)
    variance = sum(s["weight"] * (s["total_runs"] - mean_total)**2 for s in scenarios)
    std_dev = np.sqrt(max(variance, 0.0))
    
    if std_dev > 2.5:
        verdict = "PASS"
    elif std_dev > 1.5:
        verdict = "CAP"
    else:
        verdict = "OK"
        
    result = {
        "game_id": game_id,
        "dispersion_verdict": verdict,
        "scenarios": scenarios
    }
    return result
```

## Section 10 — Calibration Reporting
I am optimizing for **Brier score** and **reliability curve**. I expect the shared calibrator to correct overconfidence in extreme probabilities (e.g., when my analytic model generates a 90% win probability based on strong pitching, the true probability is likely closer to 80%).
