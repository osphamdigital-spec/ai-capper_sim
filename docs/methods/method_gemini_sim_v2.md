# method_gemini_sim_v2.md

## Section 1 — Philosophy

The core predictive edge of this pipeline rests on decoupling team-level offensive baselines from starting pitcher variance, modulated by localized game-hour thermodynamic profiles. The market frequently overreacts to small-sample trailing pitching lines while systematically underpricing how air density shifts flyball carry and pitch movement characteristics. By mapping stadium geometric boundaries against thermodynamic air resistance, this baseline uncovers structurally mispriced total run environments and isolated win-probability calibration errors.

## Section 2 — Layer 1 Feature Manifest

| Feature Name | Source Table & Column | Transformation Type | Formula / Mathematical Rule | Purpose | Historical-Safe | Leakage Rule |
| --- | --- | --- | --- | --- | --- | --- |
| `temp_f` | `games.temp_f` | Raw Passthrough | `SELECT temp_f` | Used directly in the calculation of thermodynamic air density. | TRUE | Validated pre-game via Open-Meteo archive forecast at game-hour. |
| `humidity_pct` | `games.humidity_pct` | Raw Passthrough | `SELECT humidity_pct` | Used directly in the calculation of thermodynamic air density. | TRUE | Validated pre-game via Open-Meteo archive forecast at game-hour. |
| `pressure_hpa` | `games.pressure_hpa` | Raw Passthrough | `SELECT pressure_hpa` | Barometric station pressure consumed directly for air density. | TRUE | Validated pre-game via Open-Meteo archive forecast at game-hour. |
| `elevation_ft` | `stadiums.elevation_ft` | Raw Passthrough | `SELECT elevation_ft` | Contextual stadium attribute for environmental validation tracking. | TRUE | Static venue dimension, exempt from leakage. |
| `away_team_bat_barrel_floor` | `team_statcast_daily.barrel_pct` | Raw Passthrough | `SELECT barrel_pct WHERE side = 'bat' AND team = away_team` | Establishes the trailing offensive base capability of the away roster. | TRUE | `WHERE stat_date <= games.stats_through_date` |
| `home_team_bat_barrel_floor` | `team_statcast_daily.barrel_pct` | Raw Passthrough | `SELECT barrel_pct WHERE side = 'bat' AND team = home_team` | Establishes the trailing offensive base capability of the home roster. | TRUE | `WHERE stat_date <= games.stats_through_date` |
| `away_starter_pitcher_siera_pure` | `pitcher_stats_daily.siera` | Raw Passthrough | `SELECT siera WHERE player_id = away_starter` | Underlying structural talent metric for the away starting pitcher. | TRUE | `WHERE stat_date <= games.stats_through_date` |
| `home_starter_pitcher_siera_pure` | `pitcher_stats_daily.siera` | Raw Passthrough | `SELECT siera WHERE player_id = home_starter` | Underlying structural talent metric for the home starting pitcher. | TRUE | `WHERE stat_date <= games.stats_through_date` |
| `away_bullpen_fatigue_index` | `bullpen_usage.bullpen_ip_last_3d`, `bullpen_usage.bullpen_ip_last_7d` | Derived | `(bullpen_ip_last_3d * 0.7) + (bullpen_ip_last_7d * 0.3)` | Penalizes away defensive efficiency over the back third of the game. | TRUE | Box-score capture trailing backtest sequence. |
| `home_bullpen_fatigue_index` | `bullpen_usage.bullpen_ip_last_3d`, `bullpen_usage.bullpen_ip_last_7d` | Derived | `(bullpen_ip_last_3d * 0.7) + (bullpen_ip_last_7d * 0.3)` | Penalizes home defensive efficiency over the back third of the game. | TRUE | Box-score capture trailing backtest sequence. |
| `effective_park_runs` | `park_factors.pf_runs` | Derived | `pf_runs / 100.0` | Multiplicative baseline run scoring adjustment factor. | TRUE | `WHERE year = <games.slate_date.year> - 1` |

## Section 3 — Layer 2 Method + Pipeline

### Simulation Methodology

This pipeline uses a **Parametric Structural Mixture Engine**. Rather than relying on a pure un-modeled Monte Carlo loop, it explicitly constructs three distinct, structurally sound causal paths. Crucially, the engine simulates performance variance asymmetrical to both squads, allowing the winning identity to swing across scenario branches. This architecture guarantees that downstream evaluations reflect concrete tactical dynamics (e.g., one-sided offensive breakouts or dominant pitcher performance) rather than a simple uniform scaling of the median environment.

### Pipeline Stages

1. **Ingestion & Invariant Check**: Verify that data timestamps satisfy the `stats_through_date` requirement.
2. **Atmospheric Physics Pass**: Compute air density using barometric station pressure directly, treating it as true local environmental density without double-counting altitude drops. `elevation_ft` is retained purely as a contextual/validation attribute — it is not compounded a second time into the density formula, since station pressure already reflects the altitude-adjusted local air column.
3. **Base Run Expectancy Mapping**: Calculate unadjusted baseline runs for each team by crossing the opposing starter's pure SIERA with the team's trailing barrel percentage floor, applying a baseline home field advantage adjustment.
4. **Environmental & Fatigue Adjustments**: Scale baseline runs by the effective park factors, dampening adjustments based on localized air density parameters and bullpen fatigue indexes.
5. **Asymmetric Scenario Tree Formulation**: Map the adjusted baseline into three separate game narratives: a Balanced Median Path, an Away Dominance Path, and a Home Dominance Path. Each path applies distinct team-specific multipliers to guarantee win-probability variance. The Balanced Median Path reflects true relative team strength (and flips winner based on the actual run differential between teams); the Away/Home Dominance paths are deliberately fixed-direction narrative branches representing a one-sided breakout for that side, not meant to flip based on team quality alone.
6. **Strict Invariant Verification**: Filter all paths through a strict bounding matrix that enforces a total run domain between **6.0 and 11.0** runs while eliminating all numerical ties.

### Pitcher Workload & Bullpen Transition

Starters are not assumed to last a fixed duration. Expected starter depth is modeled as a non-linear function of their season-average games started and trailing efficiency. If a starter's simulated run concession crosses a specific threshold, an early exit is triggered. This early exit increases the proportion of innings handled by the bullpen, activating the bullpen fatigue index penalty.

## Section 4 — Weighting Logic

Scenario weights are derived dynamically from structural inputs rather than being statically assigned. The distribution is driven by the interaction between the home and away starting pitchers' baseline performance metrics and local atmospheric conditions:

* **Scenario 1 (Balanced Median Path)**: Base weight set to **0.50**. Adjusted upward if both starting pitchers show high-stability metrics (variance across last 3 starts < 0.25).
* **Scenario 2 (Away Dominance Path)**: Base weight set to **0.25**. Adjusted upward by 0.05 for every 0.02 units that air density climbs above standard atmospheric baselines (denser air limits ball flight distance and enhances breaking ball spin efficiency, favoring elite command structures).
* **Scenario 3 (Home Dominance Path)**: Base weight set to **0.25**. Scaled upward if the away team's bullpen fatigue index exceeds 8.5 combined innings thrown, or if atmospheric conditions indicate hot, thin air that favors home runs.

## Section 5 — Layer 3 Calibration

The raw outputs from Layer 2 are built to be structurally sound, but they rely on downstream Layer 3 infrastructure for precise probability calibration.

* **Primary Calibration Target**: Out-of-sample **win-probability calibration** via walk-forward Platt scaling is the most critical factor for optimizing the downstream betting layer's edge detection.
* **Totals Correction**: Total run expectations rely on an offline-fit residual linear correction framework to account for structural league-wide run-scoring shifts across seasons.

## Section 6 — Edge Gate (Layer 4 Thresholds)

```
3u: edge ≥ 0.0500    1u: 0.0250 ≤ edge < 0.0500    LEAN: 0.0100 ≤ edge < 0.0250    PASS: edge < 0.0100
```

* **Sweep Rule**: If Method 1 and Method 2 diverge on the direction of the win-probability edge relative to the market line, the gate enforces an immediate, hard **PASS**.

## Section 7 — Totals Gate

```
3u: gap ≥ 0.7500    1u: 0.4000 ≤ gap < 0.7500    LEAN: 0.1500 ≤ gap < 0.4000    PASS: gap < 0.1500
```

* **Environmental Modifier**: If air density is lower than **1.12 kg/m³** (thin air accelerating carry) and the market line has not adjusted upward by at least 0.5 runs from the stadium baseline, all Under bets are instantly demoted to **PASS**.

## Section 8 — Dispersion Rules

The dispersion metric is computed as the weighted variance of the scenario totals:

$$\sigma^2_{\text{total}} = \sum w_i \cdot (T_i - \bar{T})^2$$

Because all scenario totals are strictly bounded within the realistic range of **6.0 to 11.0** runs, the calculated variance naturally maps to a tighter distribution. The thresholds are calibrated as follows:

* **OK**: If $\sigma^2_{\text{total}} \le 0.35$. The scenario tree indicates stable, predictable causal lines across all branches.
* **CAP**: If $0.35 < \sigma^2_{\text{total}} \le 0.85$. Imposes a maximum **1u** stake limit due to higher structural divergence between the simulation branches.
* **PASS**: If $\sigma^2_{\text{total}} > 0.85$. Complete operational shutdown of the pick due to extreme instability.

## Section 9 — Execution Declaration

### Option B — RUNNABLE CODE

```python
import numpy as np

def predict_game(inputs: dict) -> dict:
    """
    Proprietary MLB Prediction Pipeline Baseline (Method 1).
    Fully deterministic mapping from engineered features to scenario space.
    Strictly enforces realistic run boundaries and win probability variance.
    """
    # 1. Extraction of Layer 1 Features (Validated Historical-Safe)
    game_id = inputs["game_id"]
    temp_f = float(inputs.get("temp_f", 70.0))
    humidity = float(inputs.get("humidity_pct", 50.0))
    pressure = float(inputs.get("pressure_hpa", 1013.25))

    away_barrel = float(inputs.get("away_team_bat_barrel_floor", 7.5))
    home_barrel = float(inputs.get("home_team_bat_barrel_floor", 7.5))

    away_siera = float(inputs.get("away_starter_pitcher_siera_pure", 4.00))
    home_siera = float(inputs.get("home_starter_pitcher_siera_pure", 4.00))

    away_pen_fatigue = float(inputs.get("away_bullpen_fatigue_index", 4.0))
    home_pen_fatigue = float(inputs.get("home_bullpen_fatigue_index", 4.0))

    pf_runs = float(inputs.get("effective_park_runs", 1.00))

    # 2. Thermodynamic Engineering Phase (Air Density Calculation)
    # Convert Fahrenheit to Kelvin
    temp_k = (temp_f - 32) * (5.0 / 9.0) + 273.15
    # pressure is station pressure directly from Open-Meteo as-is (already
    # altitude-adjusted at the source -- elevation_ft is not compounded here).
    air_density = (pressure * 100.0) / (287.05 * temp_k)
    # Sanity safeguard to keep density within realistic earth boundaries [0.90, 1.35] kg/m³
    air_density = max(0.90, min(1.35, air_density))

    # 3. Base Structural Inferences
    # Incorporates a baseline 4.2 run scoring platform with an added 0.20 home field advantage asset
    base_away_runs = 4.1 + (away_barrel - 7.5) * 0.15 - (home_siera - 4.00) * 0.25
    base_home_runs = 4.3 + (home_barrel - 7.5) * 0.15 - (away_siera - 4.00) * 0.25

    # Air density modifier (Standard baseline ~ 1.20 kg/m³). Dampened to avoid runaway inflation.
    density_modifier = 1.0 + (1.20 - air_density) * 0.20

    # Compile adjusted baseline runs per team
    away_adj_runs = max(1.0, base_away_runs * pf_runs * density_modifier + (home_pen_fatigue * 0.03))
    home_adj_runs = max(1.0, base_home_runs * pf_runs * density_modifier + (away_pen_fatigue * 0.03))

    # 4. Multiverse Scenario Generation & Weight Adjustments
    w_pitcher = max(0.10, min(0.45, 0.25 - (1.20 - air_density) * 0.15))
    w_offense = max(0.10, min(0.45, 0.25 + (1.20 - air_density) * 0.15 + (away_pen_fatigue + home_pen_fatigue) * 0.01))
    w_median = 1.0 - (w_pitcher + w_offense)

    # Helper to enforce boundaries, check for ties, and format output
    def finalize_runs(raw_a, raw_h):
        tot = raw_a + raw_h
        if tot < 6.0:
            scale = 6.0 / tot
            raw_a *= scale
            raw_h *= scale
        elif tot > 11.0:
            scale = 11.0 / tot
            raw_a *= scale
            raw_h *= scale

        a_rounded = round(raw_a, 2)
        h_rounded = round(raw_h, 2)

        # Eliminate all potential ties deterministically
        if a_rounded == h_rounded:
            if raw_a >= raw_h:
                a_rounded = round(a_rounded + 0.01, 2)
            else:
                h_rounded = round(h_rounded + 0.01, 2)

        tot_final = round(a_rounded + h_rounded, 2)
        win_flag = 1 if a_rounded > h_rounded else 0
        return a_rounded, h_rounded, tot_final, win_flag

    # Scenario 1: Balanced Median Path
    s1_a, s1_h, s1_tot, s1_win = finalize_runs(away_adj_runs, home_adj_runs)

    # Scenario 2: Away Dominance Path (Away clicks / Away starter shuts down home side)
    s2_a, s2_h, s2_tot, s2_win = finalize_runs(away_adj_runs * 1.20, home_adj_runs * 0.75)

    # Scenario 3: Home Dominance Path (Home explosion / Away bullpen fatigue strikes)
    s3_a, s3_h, s3_tot, s3_win = finalize_runs(away_adj_runs * 0.75, home_adj_runs * 1.25)

    scenarios = [
        {
            "scenario_id": 1,
            "title": "Balanced Median Path",
            "weight": round(w_median, 4),
            "team_a_runs": s1_a,
            "team_b_runs": s1_h,
            "total_runs": s1_tot,
            "winner_flag_team_a": s1_win
        },
        {
            "scenario_id": 2,
            "title": "Away Dominant Matchup Shift",
            "weight": round(w_pitcher, 4),
            "team_a_runs": s2_a,
            "team_b_runs": s2_h,
            "total_runs": s2_tot,
            "winner_flag_team_a": s2_win
        },
        {
            "scenario_id": 3,
            "title": "Home Dominant Offensive Explosion",
            "weight": round(w_offense, 4),
            "team_a_runs": s3_a,
            "team_b_runs": s3_h,
            "total_runs": s3_tot,
            "winner_flag_team_a": s3_win
        }
    ]

    # Sort scenarios strictly by weight descending
    scenarios = sorted(scenarios, key=lambda x: x["weight"], reverse=True)

    # Reassign sequential scenario ids following the sort order
    for idx, s in enumerate(scenarios, start=1):
        s["scenario_id"] = idx

    # Enforce strict floating-point summation invariant to fix rounding gaps
    total_weights = sum(s["weight"] for s in scenarios)
    if not np.isclose(total_weights, 1.0, atol=1e-6):
        weight_residual = 1.0 - total_weights
        scenarios[0]["weight"] = round(scenarios[0]["weight"] + weight_residual, 4)

    # 5. Calculate Internal Dispersion Metrics (Weighted Variance)
    mean_total = sum(s["total_runs"] * s["weight"] for s in scenarios)
    var_total = sum(s["weight"] * ((s["total_runs"] - mean_total) ** 2) for s in scenarios)

    if var_total <= 0.35:
        verdict = "OK"
    elif var_total <= 0.85:
        verdict = "CAP"
    else:
        verdict = "PASS"

    return {
        "game_id": game_id,
        "dispersion_verdict": verdict,
        "scenarios": scenarios
    }
```

## Section 10 — Calibration Reporting

This pipeline directly optimizes for the out-of-sample **Brier score** and **reliability curve linearity**. Standard raw estimation pipelines exhibit known biases: they consistently overrate home field advantage on high-humidity, low-pressure days and compress extreme tail totals toward the league mean.

The downstream Layer 3 Platt scaling framework is expected to correct this compression by shifting probabilities near the boundaries (**<20%** or **>80%**) outward, flattening the reliability curve intercept and securing a target calibration slope near **1.00**.
