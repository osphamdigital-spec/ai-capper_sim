### SECTION 1 — PHILOSOPHY
The market systematically overreacts to recent starting pitcher ERA while under-pricing the compounding effect of bullpen fatigue (`bullpen_ip_last_3d`) and specific atmospheric variables (`wind_effect`, `temp_f`). My edge comes from structurally weighting contact-quality metrics (`gb_pct`, `hr9`) against team power (`team_iso`) within precise environmental contexts, exploiting the market's tendency to apply blanket park factors rather than game-specific weather adjustments.

### SECTION 2 — SCENARIO CONSTRUCTION
I use exactly 10 scenarios to cover the discrete variance paths of an MLB game. By using symmetric, fixed run offsets that are scaled by game uncertainty, the scenarios naturally produce a smooth, monotonically increasing `model_p` curve as the run-expectation gap widens, avoiding binary step-functions. This large number of finely weighted scenarios ensures that `model_p` graduates precisely (e.g., 0.50 -> 0.60 -> 0.70) rather than jumping in crude blocks.
1. "Home Blowout Victory" - Extreme negative offset for team_a.
2. "Home Starter Dominates" - Strong negative offset for team_a.
3. "Home Team Controls Game" - Moderate negative offset for team_a.
4. "Home Team Late Lead" - Slight negative offset for team_a.
5. "Home Team Slight Edge" - Minimal negative offset for team_a.
6. "Away Team Slight Edge" - Minimal positive offset for team_a.
7. "Away Team Late Lead" - Slight positive offset for team_a.
8. "Away Team Controls Game" - Moderate positive offset for team_a.
9. "Away Starter Dominates" - Strong positive offset for team_a.
10. "Away Blowout Victory" - Extreme positive offset for team_a.

### SECTION 3 — WEIGHTING LOGIC
All 10 scenarios are assigned an equal weight of `0.10`. Because the scenarios are constructed with strictly increasing fixed offsets that span both sides of the expected run gap, the weight distribution naturally yields `model_p` = 0.50 when teams are even, and scales smoothly to 1.00 as the gap widens and more scenarios fall on the favored team's side. This fixed distribution guarantees monotonic progression without complex, error-prone weight shifting.

### SECTION 4 — RUN ENVIRONMENT MODEL
1. **Base Expected Runs**: `Ea = team_a.offense.runs_per_game`, `Eb = team_b.offense.runs_per_game`. (Single offense path — no double-counting with wOBA/ISO).
2. **Pitcher Quality Adjustment**: `Ea += (team_b.starter.era - team_b.starter.fip) * 0.5`. `Eb += (team_a.starter.era - team_a.starter.fip) * 0.5`. (A pitcher with ERA > FIP is due for regression, yielding more runs to the *opposing* offense).
3. **Park Adjustment**: Multiply both `Ea` and `Eb` by `park.park_factor_runs`.
4. **Weather Multiplier**: If `weather.available` is true: multiply both by 1.05 if `wind_effect` is out and `wind_speed_mph >= 12`; multiply by 0.95 if `wind_effect` is "in" and `wind_speed_mph >= 12`; multiply by 1.03 if `temp_f >= 90`.
5. **Bullpen Fatigue Penalty**: If `bullpen.available` is true and `bullpen_ip_last_3d > 8.0`, add `(ip - 8.0) * 0.15` runs to the *opposing* team's expected runs.
6. **Clamp**: Bound `Ea` and `Eb` to `[1.5, 9.0]` to keep totals realistic.
7. **Uncertainty Scaling**: `uncertainty = max(0.1, 1.0 - min(1.0, abs(gap) / 5.0))`. This scales the scenario offsets inversely with the run gap, ensuring tight games have high outcome variance and lopsided games have low outcome variance.
8. **Scenario Generation**: For each scenario `i`, apply a fixed offset `off_i` scaled by `uncertainty`, a total multiplier `mult_i`, and an uncertainty spread `spr_i`. The offset range is widened to `[-2.4, 2.4]` to ensure the winning margin SD can structurally reach the `PASS` threshold on highly uncertain games:
   - `Ea_i = avg * mult_i + half_gap + (off_i * uncertainty / 2.0) + (spr_i * uncertainty / 2.0)`
   - `Eb_i = avg * mult_i - half_gap - (off_i * uncertainty / 2.0) + (spr_i * uncertainty / 2.0)`

### SECTION 5 — EDGE GATE
3u: edge >= 0.06
1u: edge >= 0.03 and < 0.06
LEAN: edge >= 0.015 and < 0.03
PASS: edge < 0.015
Price-ceiling: If implied_p > 0.65, downgrade by one tier (3u -> 1u, 1u -> LEAN, LEAN -> PASS).

### SECTION 6 — DISPERSION RULES
Metric: Weighted Standard Deviation of the Winning Margin (`team_a_runs - team_b_runs`). This explicitly isolates outcome uncertainty from the baseline scoring level, ensuring the metric reflects genuine disagreement among scenarios about the winner rather than just the game's average total.
- SD < 0.8: dispersion_verdict = "OK" (Low variance, confident outcome)
- 0.8 <= SD < 1.2: dispersion_verdict = "CAP" (Elevated volatility)
- SD >= 1.2: dispersion_verdict = "PASS" (High variance, kill pick)

Because the scenario offset spread is `[-2.4, 2.4]` and `uncertainty` scales inversely with the run gap (up to 1.0 for tight games), tight games yield a margin SD up to ~1.36, successfully triggering `PASS` for the highest-variance matchups. Lopsided games drop the uncertainty factor, pulling the SD below 0.8 into `OK`.

### SECTION 7 — TOTALS GATE
3u: gap >= 1.2
1u: gap >= 0.6 and < 1.2
LEAN: gap >= 0.3 and < 0.6
PASS: gap < 0.3
Environmental sweep-override: IF `wind_effect` in ["out_to_lf", "out_to_rf", "out_to_cf"] AND `wind_speed_mph` >= 15, the minimum output for Over is LEAN if gap >= 0.3, ignoring PASS.

### SECTION 8 — EXECUTION DECLARATION
Option B — RUNNABLE CODE

```python
import math
from typing import Dict, Any

def handicap(game: Dict[str, Any]) -> Dict[str, Any]:
    team_a = game["team_a"]
    team_b = game["team_b"]
    park = game["park"]
    weather = game.get("weather", {})
    
    # Base Runs
    ea_base = team_a["offense"]["runs_per_game"]
    eb_base = team_b["offense"]["runs_per_game"]
    
    # Pitcher Adjustment (opposing starter's era vs fip)
    pa_a = (team_b["starter"]["era"] - team_b["starter"]["fip"]) * 0.5
    pa_b = (team_a["starter"]["era"] - team_a["starter"]["fip"]) * 0.5
    
    ea = ea_base + pa_a
    eb = eb_base + pa_b
    
    # Park Factor
    pf = park["park_factor_runs"]
    ea *= pf
    eb *= pf
    
    # Weather Adjustment
    wm = 1.0
    if weather.get("available", False):
        wind_effect = weather.get("wind_effect", "")
        wind_speed = weather.get("wind_speed_mph", 0)
        temp = weather.get("temp_f", 70)
        
        if wind_effect in ["out_to_lf", "out_to_rf", "out_to_cf"] and wind_speed >= 12:
            wm *= 1.05
        elif wind_effect == "in" and wind_speed >= 12:
            wm *= 0.95
        
        if temp >= 90:
            wm *= 1.03
            
    ea *= wm
    eb *= wm
    
    # Bullpen Fatigue
    pen_a = team_a.get("bullpen", {})
    pen_b = team_b.get("bullpen", {})
    
    if pen_b.get("available", False):
        ip_3d_b = pen_b.get("bullpen_ip_last_3d", 0)
        if ip_3d_b > 8.0:
            ea += (ip_3d_b - 8.0) * 0.15
            
    if pen_a.get("available", False):
        ip_3d_a = pen_a.get("bullpen_ip_last_3d", 0)
        if ip_3d_a > 8.0:
            eb += (ip_3d_a - 8.0) * 0.15
            
    # Clamp runs to plausible bounds
    ea = max(1.5, min(9.0, ea))
    eb = max(1.5, min(9.0, eb))
    
    avg = (ea + eb) / 2.0
    half_gap = (ea - eb) / 2.0
    gap = ea - eb
    uncertainty = max(0.1, 1.0 - min(1.0, abs(gap) / 5.0))
    
    # Scenario configurations (10 scenarios for smooth probability graduation)
    weights = [0.10] * 10
    offsets = [-2.4, -1.5, -1.0, -0.5, -0.1, 0.1, 0.5, 1.0, 1.5, 2.4]
    base_mults = [0.85, 0.90, 0.95, 0.98, 0.99, 1.01, 1.02, 1.05, 1.10, 1.15]
    spreads = [-1.5, -0.8, -0.4, -0.2, 0.0, 0.0, 0.2, 0.4, 0.8, 1.5]
    titles = [
        "Home Blowout Victory",
        "Home Starter Dominates",
        "Home Team Controls Game",
        "Home Team Late Lead",
        "Home Team Slight Edge",
        "Away Team Slight Edge",
        "Away Team Late Lead",
        "Away Team Controls Game",
        "Away Starter Dominates",
        "Away Blowout Victory"
    ]
    
    scenarios = []
    margins_for_sd = []
    
    for i in range(10):
        w = weights[i]
        off = offsets[i]
        mult = base_mults[i]
        spr = spreads[i]
        
        # Adjust offset and spread by uncertainty
        adj_off = off * uncertainty
        adj_spr = spr * uncertainty
        
        ea_i = avg * mult + half_gap + (adj_off / 2.0) + (adj_spr / 2.0)
        eb_i = avg * mult - half_gap - (adj_off / 2.0) + (adj_spr / 2.0)
        
        # Ensure non-negative
        ea_i = max(0.1, ea_i)
        eb_i = max(0.1, eb_i)
        
        # Rounding to 2 decimal places
        ra = round(ea_i, 2)
        rb = round(eb_i, 2)
        
        # Tie guard: post-rounding nudge to guarantee distinctness
        if ra == rb:
            if ea_i > eb_i:
                ra = round(ra + 0.01, 2)
            else:
                rb = round(rb + 0.01, 2)
                
        total_i = round(ra + rb, 2)
        
        # Winner flag strictly from final rounded values
        winner_a = 1 if ra > rb else 0
        
        margins_for_sd.append(ra - rb)
        
        scenarios.append({
            "scenario_id": i + 1,
            "title": titles[i],
            "weight": w,
            "team_a_runs": ra,
            "team_b_runs": rb,
            "total_runs": total_i,
            "winner_flag_team_a": winner_a
        })
        
    # Dispersion calculation: Weighted SD of the Winning Margin
    # Isolates outcome uncertainty from baseline scoring level
    weighted_mean_margin = sum(w * m for w, m in zip(weights, margins_for_sd))
    variance = sum(w * (m - weighted_mean_margin)**2 for w, m in zip(weights, margins_for_sd))
    margin_sd = math.sqrt(variance)
    
    if margin_sd >= 1.2:
        verdict = "PASS"
    elif margin_sd >= 0.8:
        verdict = "CAP"
    else:
        verdict = "OK"
        
    # Sort scenarios by weight descending (stable sort maintains relative order for ties)
    scenarios.sort(key=lambda x: x["weight"], reverse=True)
    for i, s in enumerate(scenarios):
        s["scenario_id"] = i + 1
        
    return {
        "game_id": game["game_id"],
        "dispersion_verdict": verdict,
        "scenarios": scenarios
    }
```
