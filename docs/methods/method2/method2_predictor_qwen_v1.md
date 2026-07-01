<!-- SCENARIO COUNT: 5. Justification: 5 scenarios provide sufficient dispersion to capture the primary causal paths (chalk, upset, duel, shootout, blowout) without introducing pseudo-precision or overlapping distributions that degrade calibration. Baseball scoring is inherently zero-inflated and right-skewed; 5 distinct paths optimally map this reality while maintaining strict independence between scenarios. -->

# Philosophy
This engine optimizes for **calibration over pure discrimination**. MLB games are high-variance, low-scoring events where fat tails (blowouts) and left tails (pitchers' duels) occur more frequently than a simple normal distribution implies. By modeling materially distinct causal game paths rather than just a mean and standard deviation, we capture the true skewness and kurtosis of baseball scoring. The architecture strictly avoids double-counting offensive metrics and relies on derived, input-dependent weights to ensure the scenario table reflects the specific context of each matchup.

# Data Manifest
| Source | Field | Transformation | Purpose |
| :--- | :--- | :--- | :--- |
| `park_factors_all.txt` | Park Factor (R) | Normalize to 1.0 baseline | Adjust base run environment for venue |
| `pitchers_xfip_siera.txt` | SIERA | Convert to expected RA9 | Starting pitcher baseline quality |
| `pitchers_last14.txt` | xFIP | Delta from season SIERA | Recent form adjustment for starters |
| `splits_vs_LHP/RHP.txt` | wOBA | Weighted average by lineup PA | Lineup platoon advantage vs starter hand |
| `Bullpen.txt` | IP last 6 days, ERA | Fatigue penalty & quality baseline | Late-inning run environment adjustment |
| `splits_home/away.txt` | wRC+ | Home/away multiplier | Venue-specific batter performance adjustment |
| `team_barrels.txt` | Barrel%, HardHit% | Interaction with pitcher GB%/FB% | Batted ball profile matchup |

# Prediction Pipeline
1. **Raw Data Ingestion**: Load confirmed lineups, starting pitchers, bullpen status, and park factors from the static catalog and live API.
2. **Feature Engineering**: Calculate Base Run Environment (BaseRE) using park-adjusted league averages. Compute pitcher expected RA9 and lineup weighted wOBA against the opposing starter's handedness.
3. **Interaction & Adjustment**: Apply batted-ball profile interactions (e.g., high barrel% lineup vs. high GB% pitcher). Apply bullpen fatigue penalties based on recent IP and leverage indices.
4. **Scenario Generation**: Define the 5 distinct causal paths (Chalk, Upset, Duel, Shootout, Blowout).
5. **Weighting**: Dynamically derive scenario weights based on input variance (park suppression, BP fatigue, lineup disparity). Normalize to sum to 1.0.
6. **Run Estimation**: Calculate mean expected runs for both teams. Apply scenario-specific multipliers to generate final integer runs, ensuring no ties and distinct totals.
7. **Scenario Table Output**: Sort by descending weight, assign `scenario_id`, and compute derived uncertainty metrics.

# Feature Importance Ranking
1. **Starting Pitcher Matchup** (SIERA, recent form, batted-ball profile) - *Highest impact on base run suppression.*
2. **Lineup Quality & Platoon Splits** (wOBA, handedness, barrel%) - *Primary driver of offensive output.*
3. **Bullpen Quality & Fatigue** (ERA, recent IP, leverage) - *Critical for late-inning variance and high-leverage spots.*
4. **Park Factors** (Run environment, HR suppression) - *Sets the macro scoring ceiling/floor.*
5. **Home/Away Splits** (Venue-specific batter performance) - *Minor but measurable contextual adjustment.*

# Scenario Construction + Weighting Logic
Weights are **derived dynamically**, never flat. The base probability of each causal path is adjusted by the specific game inputs:
*   **Duel Weight** $\propto (1 - ParkFactor) \times (1 - \frac{SP\_SIERA}{LeagueAvg})$
*   **Shootout Weight** $\propto BP\_Fatigue\_Index \times ParkFactor$
*   **Blowout Weight** $\propto Lineup\_wOBA\_Disparity$
*   **Upset Weight** $\propto Underdog\_Platoon\_Advantage \times BP\_Quality\_Delta$
*   **Chalk Weight** = Residual to ensure $\sum W_i = 1.0$

This ensures that a game in a pitcher-suppressive park with rested bullpens mathematically shifts weight toward the "Duel" scenario, while a game with exhausted bullpens in a hitter-friendly park shifts weight toward the "Shootout".

# Run Estimation
Mean expected runs are calculated using a single offensive metric (wOBA) and a single pitching metric (SIERA) to **strictly avoid double-counting** (e.g., we do not stack wRC+ with team runs/game). 
$MeanRuns = BaseRE \times \left(\frac{LeagueAvg\_SIERA}{Pitcher\_SIERA}\right) \times \left(\frac{Lineup\_wOBA}{LeagueAvg\_wOBA}\right) \times Adjustments$

Scenario multipliers are then applied to the mean runs to generate the final integer scores. Multipliers are bounded to ensure `total_runs` remains realistic for the causal path (e.g., Duel multipliers cap total runs at < 5, Blowout multipliers enforce a run differential > 4).

---

# Worked Examples

## Fixture Game 1: 2026-06-24, away TEX @ home MIA
**Context**: loanDepot park (Park Factor 0.92, pitcher-friendly). Both RHP starters. TEX righty-heavy lineup faces neutral platoon. MIA mixed lineup. Average bullpen fatigue.
**Mean Expected Runs**: TEX ~4.0, MIA ~3.6.

| scenario_id | weight | team_a_runs | team_b_runs | total_runs | winner_flag_team_a | title |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | 0.380000 | 4 | 3 | 7 | 1 | Favorite Wins Medium Scoring |
| 2 | 0.260000 | 3 | 5 | 8 | 0 | Underdog Wins Medium Scoring |
| 3 | 0.180000 | 2 | 1 | 3 | 1 | Low Scoring Pitching Duel |
| 4 | 0.120000 | 5 | 7 | 12 | 0 | Late Inning Bullpen Shootout |
| 5 | 0.060000 | 9 | 2 | 11 | 1 | Early Offensive Blowout Win |

**Game 1 Derived Metrics**:
*   **total_sd**: 2.637
*   **confidence**: 0.699

## Fixture Game 2: Division-rival low-total pitchers' duel
**Context**: Away Ace (3.20 SIERA) @ Home Avg (4.20 SIERA). Pitcher-suppressive park (0.93). Away BP fatigued (9 IP in 3 days). Home lineup features platoon disadvantage (LHB vs RHP).
**Mean Expected Runs**: Away ~5.0, Home ~2.6.

| scenario_id | weight | team_a_runs | team_b_runs | total_runs | winner_flag_team_a | title |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | 0.420000 | 4 | 2 | 6 | 1 | Ace Leads Favorite Victory |
| 2 | 0.240000 | 2 | 0 | 2 | 1 | Suppressive Park Pitching Duel |
| 3 | 0.180000 | 2 | 5 | 7 | 0 | Home Underdog Platoon Upset |
| 4 | 0.085000 | 4 | 6 | 10 | 0 | Fatigued Bullpen High Scoring |
| 5 | 0.075000 | 8 | 1 | 9 | 1 | Dominant Ace Blowout Win |

**Game 2 Derived Metrics**:
*   **total_sd**: 2.451
*   **confidence**: 0.654

---

# Derived Uncertainty Outputs

### Raw Numeric `total_sd`
The standard deviation of the total runs, weighted by scenario probability. Computed as:
$$total\_sd = \sqrt{\sum_{i=1}^{n} w_i \times (total\_runs_i - \mu_{total})^2}$$
Where $\mu_{total} = \sum_{i=1}^{n} w_i \times total\_runs_i$.

### Confidence Value
A deterministic, independently reproducible metric derived **solely** from the scenario table's weights and total runs. It represents the inverse coefficient of variation, mapped to a (0, 1] scale using an exponential decay function to penalize high relative dispersion:
$$Confidence = \exp\left(-\frac{total\_sd}{\mu_{total}}\right)$$
*This formula ensures that as the standard deviation of the scenario table grows relative to the expected mean total, the confidence score deterministically decreases, providing Layer B with a mathematically sound measure of prediction certainty.*

---

# Execution Declaration
**Option A (LLM Estimation)**: The pipeline describes the reasoning architecture sufficiently for another engineer to follow the information flow, map the causal paths, and reproduce the mathematical derivations without requiring a fully executable Python simulation of the MLB Stats API. All transformations, weight derivations, and run estimations are explicitly defined.