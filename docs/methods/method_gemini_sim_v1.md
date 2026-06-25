# Method Document - OMNI-CLASSIC MLB Simulation v1.0

## 1. PHILOSOPHY
Market efficiency in Major League Baseball is highly pronounced in average baseline projections, but breaks down significantly in the tail ends of the probability distribution. Standard market pricing anchors heavily on season-long mean performance indicators (e.g., FIP, wOBA, BaseRuns) adjusted for static park factors. 

The OMNI-CLASSIC methodology operates on the premise that betting edge is found in the *dynamic, state-dependent variance* of individual games. Rather than predicting a single mean outcome, this approach treats each game as a branching path of conditional probabilities. The primary drivers of our edge are:
*   **Platoon Splice Vulnerabilities:** Exploiting extreme starter platoon splits when facing highly optimized, non-standard opposing lineups that the market evaluates using aggregated team vs. hand stats.
*   **Bullpen Cascades:** Modeling the compounding negative performance impact on middle relief when high-pitch-count starters are pulled early, particularly when key high-leverage arms are unavailable due to recent usage.
*   **Micro-Climate Trajectories:** Capitalizing on the non-linear relationship between temperature, humidity, air density, and wind vectors relative to specific stadium geometries.
*   **Asymmetric Volatility:** Identifying matchups where the variance of potential outcomes is heavily skewed toward one team, allowing us to find mispriced expected value even when the raw win probability is lower than the market consensus.

---

## 2. SCENARIO ENGINE
To capture non-linear variance without over-parameterizing the model, the simulation engine generates exactly **five (5) discrete scenarios** per game matchup. This specific count is mathematically optimized to capture both standard deviation baselines and tail-risk volatility while avoiding weight dilution.

### Scenario Narratives and Matchup Variables
Each scenario represents a distinct physical and strategic path of the game, constructed from the integration of pitching, bullpen, platoon, weather, park, umpire, and travel variables:

1.  **Scenario 1: Baseline Consensus (The Mean)**
    *   *Narrative:* Both starting pitchers perform to their 30-day rolling baselines. Normal bullpen rotations occur with standard leverage availability. Weather, umpire, and travel fatigue factors are applied at their baseline values.
2.  **Scenario 2: Team A Dominant / Team B Structural Failure**
    *   *Narrative:* Team A's starting pitcher exploits Team B's strikeout vulnerabilities or platoon weaknesses. Alternatively, Team A's offense exposes Team B's starter's high fly-ball rate in a high-temperature, wind-blowing-out stadium environment. Team B is forced into early, low-leverage bullpen usage.
3.  **Scenario 3: Team B Dominant / Team A Structural Failure**
    *   *Narrative:* The symmetric inversion of Scenario 2. Team B's starter dominates using specific split-finger/breaking configurations against Team A's high-whiff lineup profiles. Team A's starter suffers from early command issues, exacerbated by a tight umpire strike zone.
4.  **Scenario 4: High-Volatility Attrition (Bullpen/Fatigue Melt)**
    *   *Narrative:* High pitch counts for both starters driven by a combination of tight umpire zones, high-humidity run-scoring environments, and travel-fatigued defenses committing mistakes. Both teams are forced deep into fatigued middle relief, resulting in a high-scoring, high-variance game.
5.  **Scenario 5: Pitcher’s Duel (Under-Run Compression)**
    *   *Narrative:* Both starting pitchers excel under favorable conditions: cool temperatures, high air density, wind blowing in, a wide umpire strike zone, and two highly rested bullpens available to shut down late-inning rallies. Runs are severely suppressed.

---

## 3. WEIGHTING LOGIC
Each of the 5 scenarios is assigned a probability weight ($W_i$) grounded in real event likelihood. These weights do not default to symmetric values (e.g., 0.20 each). Instead, they are dynamically adjusted based on the following rules and must always sum to exactly 1.0 ($\sum W_i = 1.0$).

*   **Establishing the Baseline ($W_1$):** Starts at a default of 0.40. It is systematically reduced (to a floor of 0.30) if the travel fatigue gap between teams is $> 2$ standard deviations, or if the wind vector deviates from the stadium baseline by $> 10\text{ mph}$.
*   **Asymmetric Dominance Weighting ($W_2$ and $W_3$):** Adjusted based on the Matchup Vulnerability Index (MVI). If Team A's starter has a rolling 15-day xFIP that is $1.5\text{ runs}$ better than Team B's starter, and Team B's lineup features $\ge 5$ batters with strikeout rates $> 24\%$ against that starter's primary pitch type, $W_2$ is increased by up to 0.15, while $W_3$ is decreased proportionally.
*   **Attrition and Compression Weighting ($W_4$ and $W_5$):** 
    *   $W_4$ (Attrition) scales upward based on the combined bullpen fatigue index (3-day rolling pitch counts $> 120$ for key high-leverage arms) and extreme warm weather ($> 85^\circ\text{F}$).
    *   $W_5$ (Compression) scales upward based on cold weather ($< 55^\circ\text{F}$), high air density, wind blowing in ($> 8\text{ mph}$), and an umpire assignment with a historical Runs/Game bias of $< 9.0$.

---

## 4. EDGE GATE
The backend deterministically computes the simulated win probability (`model_p`) for Team A by summing the weights of all scenarios where `winner_flag_team_a == 1`. The market implied probability (`implied_p`) is extracted from the vig-free market moneyline.

The edge is defined as:
$$\text{Edge}_{\text{Team A}} = \text{model\_p} - \text{implied\_p}_{\text{Team A}}$$
$$\text{Edge}_{\text{Team B}} = (1 - \text{model\_p}) - \text{implied\_p}_{\text{Team B}}$$

The Layer B infrastructure accepts only four outputs: `3u`, `1u`, `LEAN`, or `PASS`. The computed edge must be routed through the following gate:

*   **PASS:** Absolute $\text{Edge} < 0.025$ (2.5%). No positive edge detected.
*   **LEAN:** Absolute $\text{Edge} \ge 0.025$ and $< 0.045$ (2.5% to 4.5%). Directional bias with insufficient margin.
*   **1u:** Absolute $\text{Edge} \ge 0.045$ and $< 0.080$ (4.5% to 8.0%), OR absolute $\text{Edge} \ge 0.035$ if the selected side is priced at plus-money ($> +100$ / decimal $> 2.00$).
*   **3u:** Absolute $\text{Edge} \ge 0.080$ (8.0%), provided the selected side is priced at $-150$ (decimal $1.67$) or better. 
    *   *Sweep Dominance Rule:* If the selected team wins in 4 out of the 5 generated scenarios, and the computed edge is $\ge 0.060$, the wager is upgraded to `3u` (subject to the same $-150$ price ceiling). If the price is worse than $-150$, it is capped at `1u`.

---

## 5. FAVORITE-LONGSHOT HANDLING
The MLB market exhibits a persistent Favorite-Longshot Bias (FLB) where heavy favorites (moneyline $< -200$) are systematically overvalued by public money, and road underdogs in the $+130$ to $+180$ range carry under-realized structural value.

Our simulation engine adjusts for FLB during the Edge Gate evaluation:
*   **Heavy Favorite Discount:** If a team is priced as a heavy favorite ($< -180$ / implied probability $> 64.3\%$), the engine subtracts $0.03$ from `model_p` before computing the final edge. This forces the model to show a significantly higher raw simulated probability to trigger a wager on high-chalk favorites.
*   **Moderate Underdog Premium:** If a team is priced as an underdog between $+130$ and $+180$, and the engine identifies a positive edge, the threshold for a `1u` bet is reduced from $0.045$ to $0.040$. This optimization capitalizes on the positive expected value of high-variance underdog money lines over a large sample size.

---

## 6. DISPERSION RULES
The backend computes dispersion using the run-differential variance across the 5 scenarios. We monitor both the standard deviation of the projected run margin ($SD_{\text{margin}}$) and the Win Probability Variance (WPV), which is the variance of the binary `winner_flag_team_a` across the weighted scenarios.

The engine must evaluate these metrics and output a single global `dispersion_verdict` key populated with one of three strings: `"OK"`, `"CAP"`, or `"PASS"`.

*   **`PASS` (Kills Bet):** Triggered if $SD_{\text{margin}} > 5.5\text{ runs}$ OR $\text{WPV} > 0.25$. This indicates radical, non-converging divergence among the scenarios (e.g., scenarios predicting extreme blowout wins for both sides simultaneously). The mean outcome under these conditions is highly unstable and un-bettable.
*   **`CAP` (Caps Stake at 1u):** Triggered if $4.0 < SD_{\text{margin}} \le 5.5\text{ runs}$ OR $0.20 < \text{WPV} \le 0.25$. This indicates structured volatility (e.g., highly fatigued bullpens or severe wind uncertainty). A `3u` signal generated by the Edge Gate under these parameters is automatically downgraded to a `1u` bet. `LEAN` and `1u` signals remain unaffected.
*   **`OK` (No Adjustments):** Triggered if $SD_{\text{margin}} \le 4.0\text{ runs}$ AND $\text{WPV} \le 0.20$. The scenarios cluster within normal distribution boundaries. Execute the exact output of the Edge Gate.

---

## 7. TOTALS
Totals are evaluated by comparing the weighted simulated run total (`mean_total` computed as $\sum [W_i \times \text{total\_runs}_i]$) against the market Over/Under line (`market_total`).

We evaluate the absolute variance: $\Delta = |\text{mean\_total} - \text{market\_total}|$.

The totals stake is determined as follows:
*   **PASS:** $\Delta < 0.6\text{ runs}$.
*   **LEAN:** $0.6 \le \Delta < 1.0\text{ runs}$.
*   **1u:** $1.0 \le \Delta < 1.6\text{ runs}$.
*   **3u:** $\Delta \ge 1.6\text{ runs}$.

### Totals Environmental Filters:
*   **Over Downgrade:** Any `3u` totals bet on the **Over** is automatically downgraded to `1u` if the wind vector points in (towards home plate at $> 8\text{ mph}$) or if the projected game temperature is $< 55^\circ\text{F}$.
*   **Under Downgrade:** Any `3u` totals bet on the **Under** is automatically downgraded to `1u` if the game is played at Coors Field or if the projected game temperature is $> 85^\circ\text{F}$ in an open-air stadium.

---

## 8. JSON OUTPUT STRUCTURE CONTEXT
To maintain stateless compatibility with the backend, the final output of the simulation engine must be structured as a JSON array containing exactly 5 objects (representing the 5 scenarios). 

Each scenario object must contain the following keys, with the global `dispersion_verdict` uniform across all objects:

```json
[
  {
    "scenario_id": 1,
    "title": "Baseline Consensus",
    "weight": 0.40,
    "team_a_runs": 4.2,
    "team_b_runs": 3.8,
    "total_runs": 8.0,
    "winner_flag_team_a": 1,
    "dispersion_verdict": "OK"
  },
  {
    "scenario_id": 2,
    "title": "Team A Dominant / Team B Structural Failure",
    "weight": 0.20,
    "team_a_runs": 6.5,
    "team_b_runs": 2.1,
    "total_runs": 8.6,
    "winner_flag_team_a": 1,
    "dispersion_verdict": "OK"
  },
  {
    "scenario_id": 3,
    "title": "Team B Dominant / Team A Structural Failure",
    "weight": 0.15,
    "team_a_runs": 1.8,
    "team_b_runs": 5.9,
    "total_runs": 7.7,
    "winner_flag_team_a": 0,
    "dispersion_verdict": "OK"
  },
  {
    "scenario_id": 4,
    "title": "High-Volatility Attrition (Bullpen/Fatigue Melt)",
    "weight": 0.15,
    "team_a_runs": 8.2,
    "team_b_runs": 7.5,
    "total_runs": 15.7,
    "winner_flag_team_a": 1,
    "dispersion_verdict": "OK"
  },
  {
    "scenario_id": 5,
    "title": "Pitcher's Duel (Under-Run Compression)",
    "weight": 0.10,
    "team_a_runs": 2.1,
    "team_b_runs": 1.9,
    "total_runs": 4.0,
    "winner_flag_team_a": 1,
    "dispersion_verdict": "OK"
  }
]
```
## MACHINE-READABLE GATE (Layer B / run_picks.py)
<!-- ML edge in percentage points; totals edge in raw runs (mean_total - line).
     Base edge cutoffs only; secondary conditions (FLB, consensus/sweep, price
     ceilings, weather/key-number rules) are not yet executed by run_picks.py. -->
GATE_ML: 3u>=8.0 1u>=4.5 lean>=2.5
GATE_TOTALS: 3u>=1.6 1u>=1.0 lean>=0.6
