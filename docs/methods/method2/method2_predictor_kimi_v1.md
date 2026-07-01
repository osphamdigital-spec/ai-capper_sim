# Method 2 Independent MLB Prediction Engine — Option A (LLM Estimation)

## Philosophy
Maximize calibrated out-of-sample accuracy by building a matchup-specific **Runs-Allowed / Runs-Scored** engine rather than a black-box classifier. The core insight is that a baseball game is a sequence of plate appearances whose outcome distribution is governed by three independent causal layers:  
1. **Batter-Platoon Talent** (TOI) — how good is this specific lineup against the handedness of today’s starter?  
2. **Pitching + Park + Bullpen** (PDI) — how many runs should this team’s pitching staff allow in this park, accounting for fatigue?  
3. **Game-State Variance** — the five most common causal departures from median (baseline, ace dominance, underdog slugfest, bullpen meltdown, park suppression).

By deriving scenario weights from observable volatility inputs (ace quality, bullpen fatigue, park extremity, lineup volatility) via a deterministic softmax, the model produces a scenario table whose dispersion is itself a signal of confidence. No market lines are fed into the model; it is structurally independent.

---

## Data Manifest

| source | field | transformation | purpose |
|---|---|---|---|
| `static/pitchers_xfip_siera.txt` | `SIERA` | Multiply by park factor and Stuff+ adjustment: `SIERA * pf_runs * (1 - 0.002*(Stuff+ - 100))` | Estimate true-talent starter runs allowed per 9 in today’s park |
| `static/pitchers_xfip_siera.txt` | `Stuff+` | Convert to run multiplier `(1 - 0.002*(Stuff+ - 100))` applied to SIERA | Capture underlying pitch quality not yet in outcome stats |
| `static/splits_vs_RHP.txt` / `splits_vs_LHP.txt` | `wOBA` | Regress to league wOBA if PA<50; compute `(wOBA / league_wOBA)^1.8` weighted by batting-order PA shares | Build matchup-specific **Team Offense Index (TOI)** vs starter hand |
| `static/splits_home.txt` / `splits_away.txt` | `wOBA` | Compute team home/away scalar (`split_wOBA / season_wOBA`) and multiply into TOI | Capture home-field hitting advantage/disadvantage |
| `static/park_factors_all.txt` | `Park Factor (Runs)` | Use directly as ratio multiplier on pitching runs and as input to suppression scenario | Scale run environment to venue |
| `static/Bullpen.txt` | `ERA`, `IP_last_6d` | `fatigue_penalty = max(0, IP_last_6d - 6) * 0.08`; `(ERA + fatigue_penalty) * pf_runs` | Estimate bullpen runs allowed accounting for recent workload |
| `static/pitchers_last14.txt` | `xFIP` | Compare to season SIERA; `delta * 0.2` added to expected starter IP | Adjust starter stamina expectation for recent form |
| `mlb_api` | `confirmed_lineup` (`bat_hand`, batting order) | Map each slot to correct platoon split lookup; assign PA shares `[0.123,0.120,0.117,0.114,0.111,0.108,0.105,0.102,0.099]` | Enable accurate TOI calculation and lineup volatility estimation |

---

## Feature Importance Ranking
Ranked by marginal impact on predicted runs and scenario dispersion:

1. **Batter platoon-split wOBA vs starter hand** — drives the bulk of TOI; single biggest determinant of expected runs scored.  
2. **Starter SIERA** — primary input to opponent runs allowed; nonlinear exponent applied.  
3. **Park Factor (Runs)** — scales every pitching component and triggers the suppression scenario.  
4. **Bullpen ERA + fatigue-adjusted IP** — determines late-inning run leakage and the meltdown scenario weight.  
5. **Stuff+ adjustment to SIERA** — material de-biasing of ERA estimators (~0.2–0.4 runs).  
6. **Lineup volatility (std-dev of wOBA splits)** — used to modulate underdog-slugfest scenario weight.  
7. **Home/away wOBA split scalar** — marginal but consistent ~2–3% run swing.  
8. **Recent starter xFIP (last 14)** — adjusts expected starter IP by ±0.3 innings; lower impact.

---

## Prediction Pipeline

**Stage 1 — Batter Offense Index (TOI)**  
For each confirmed batter `i` vs the starter’s hand:  
`wOBA_eff_i = wOBA_vs_hand_reg * (split_home_or_away / league_wOBA)`  
`BOI_i = (wOBA_eff_i / league_wOBA)^1.8`  
`TOI = 4.5 * Σ(BOI_i * PA_share_i)`

**Stage 2 — Pitching & Defense Index (PDI)**  
`starter_skill = SIERA * pf_runs * (1 - 0.002*(Stuff+ - 100))`  
`starter_ip = 5.5 + (4.5 - SIERA)*0.8 + (season_SIERA - last14_xFIP)*0.2`  
`bullpen_skill = (ERA + max(0, IP_6d - 6)*0.08) * pf_runs`  
`bullpen_ip = 9 - starter_ip`  
`PDI = (starter_skill * starter_ip + bullpen_skill * bullpen_ip) / 9`

**Stage 3 — Base Expectation**  
`Team_A_exp = TOI_A * (PDI_B / 4.5)^1.1`  
`Team_B_exp = TOI_B * (PDI_A / 4.5)^1.1`

**Stage 4 — Scenario Construction (5 scenarios)**  
| Scenario | Causal Path | Run Adjustment |
|---|---|---|
| S1 — Baseline Median | Both teams perform to talent | `round(base_exp)` |
| S2 — Favorite Pitching Dominance | Favorite starter overperforms; opponent offense suppressed 30% | Opp runs `* 0.70`; favorite runs `* 0.90` |
| S3 — Underdog Offensive Surge | Underdog lineup positive variance | Underdog runs `* 1.30`; favorite runs `* 1.05` |
| S4 — Bullpen Meltdown | Weaker/fatigued bullpen leaks runs | Team facing stressed bullpen `+2.0` runs; opponent `+0.5` |
| S5 — Park/Contact Suppression | Extreme environmental deadening | `floor(base_exp * 0.75)` with minimum 2 runs |

*Tie-breaking rule:* If rounding produces a tie, add 1 run to the team with higher base expectation.

**Stage 5 — Derived Weighting (Volatility-Adjusted Softmax)**  
Raw scenario scores `R` are functions of game-state inputs (not flat constants):  
`R_base = 1.0`  
`R_dominance = exp(0.4 * max(0, 4.5 - favorite_SIERA))`  
`R_surge = exp(2.0 * (underdog_TOI / 4.5 - 1))`  
`R_melt = exp(0.6 * max(0, (stressed_bullpen_IP_6d / 6) - 1))`  
`R_suppress = exp(3.0 * (1.0 - pf_runs))`  

`w_s = R_s / Σ(R_t)`  
Weights therefore automatically concentrate toward the base when volatility is low, and shift toward tails when an ace, a fatigued pen, or an extreme park is present.

---

## Scenario Count Justification
**Five scenarios** are used. Three scenarios would under-represent the asymmetric tails created by platoon advantages and bullpen fatigue. Six or more invites pseudo-precision given that we are projecting a single game from lineup-level aggregates. Five captures the essential causal regimes—median, elite pitching, offensive tail, relief failure, and environmental floor—without overfitting.

---

## Run Estimation
Runs are estimated as **integer outcomes** derived from the continuous base expectation via deterministic scenario multipliers (Stage 4). Total runs are the exact integer sum of the two team run values. No ties are permitted; the tie-breaker awards the extra run to the team with the higher base expectation.

---

## Derived Uncertainty Outputs

**Raw numeric `total_sd`**  
`mean_total = Σ_s w_s * total_runs_s`  
`total_sd = sqrt( Σ_s w_s * (total_runs_s - mean_total)^2 )`

**Confidence**  
Let `favorite = team with higher base_exp`.  
`win_prob_favorite = Σ_s w_s * I[winner_flag_favorite = 1]`  
`decisiveness = sqrt( 2 * |win_prob_favorite - 0.5| )`  
`confidence = decisiveness * exp( -total_sd / 6 )`  

Confidence is therefore high when the model is decisive about the winner *and* the scenario dispersion is low. It collapses toward zero when scenarios are split or total-run variance is high.

---

## Worked Example -- Fixture 1

**Fixture:** 2026-06-24, Away TEX @ Home MIA  
**Context:** Righty-heavy Rangers (2 LHB) vs Marlins RHP; mixed Marlins order (3 LHB) vs Rangers RHP. Market total 7.5.

### Representative Input Values
| Input | TEX (Away) | MIA (Home) |
|---|---|---|
| Avg wOBA vs RHP (regressed) | .330 | .300 |
| Home/Away split scalar | 0.99 | 1.01 |
| Starter SIERA | 3.80 | 4.20 |
| Stuff+ | 105 | 95 |
| last14 xFIP | 3.90 | 4.30 |
| Bullpen ERA | 3.80 | 4.00 |
| Bullpen IP last 6d | 7 | 8 |
| Park Factor (Runs) | 0.96 | 0.96 |

### Intermediate Computations
- **TOI_TEX** = 4.5 * (.330/.320)^1.8 * 0.99 = **4.71**
- **TOI_MIA** = 4.5 * (.300/.320)^1.8 * 1.01 = **4.06**
- **TEX starter_skill** = 3.80 * 0.96 * 0.99 = 3.61; IP = 5.5 + 0.56 + 0.02 = **6.08**
- **MIA starter_skill** = 4.20 * 0.96 * 1.01 = 4.07; IP = 5.5 + 0.24 - 0.02 = **5.72**
- **TEX bullpen_skill** = (3.80 + 0.08) * 0.96 = 3.72; IP = 2.92
- **MIA bullpen_skill** = (4.00 + 0.16) * 0.96 = 3.99; IP = 3.28
- **PDI_TEX** = (3.61*6.08 + 3.72*2.92) / 9 = **3.65**
- **PDI_MIA** = (4.07*5.72 + 3.99*3.28) / 9 = **4.04**
- **TEX expected runs** = 4.71 * (4.04 / 4.5)^1.1 = **4.19**
- **MIA expected runs** = 4.06 * (3.65 / 4.5)^1.1 = **3.24**

### Scenario Generation
| Scenario | Adjustment | TEX Runs | MIA Runs | Total | Winner |
|---|---|---|---|---|---|
| Baseline Median | round(exp) | 4 | 3 | 7 | TEX |
| Texas Starter Dominates | MIA *0.70, TEX *0.90 | 4 | 2 | 6 | TEX |
| Miami Offensive Surge | MIA *1.30, TEX *1.05 | 4 | 5 | 9 | MIA |
| Marlins Bullpen Crumbles | MIA allows +2, TEX +0.5 | 6 | 4 | 10 | TEX |
| Park Suppresses Offense | floor(exp*0.75) | 3 | 2 | 5 | TEX |

### Derived Weights
`R = [1.000, exp(0.4*0.70)=1.323, exp(2.0*(4.06/4.5-1))=0.823, exp(0.6*(8/6-1))=1.221, exp(3.0*0.04)=1.127]`  
`ΣR = 5.494` → weights:

| scenario_id | title | weight | team_a_runs | team_b_runs | total_runs | winner_flag_team_a |
|---|---:|---:|---:|---:|---:|:---:|
| 1 | Texas Starter Dominates | 0.2409 | 4 | 2 | 6 | 1 |
| 2 | Marlins Bullpen Crumbles | 0.2222 | 6 | 4 | 10 | 1 |
| 3 | Park Suppresses Offense | 0.2051 | 3 | 2 | 5 | 1 |
| 4 | Baseline Median Projection | 0.1820 | 4 | 3 | 7 | 1 |
| 5 | Miami Offensive Surge | 0.1498 | 4 | 5 | 9 | 0 |

*Sum of weights = 1.0000*

### Uncertainty
- `mean_total` = 0.2409*6 + 0.2222*10 + 0.2051*5 + 0.1820*7 + 0.1498*9 = **7.31**
- `total_sd` = sqrt( 0.2409*(6-7.31)² + 0.2222*(10-7.31)² + 0.2051*(5-7.31)² + 0.1820*(7-7.31)² + 0.1498*(9-7.31)² ) = **1.89**
- `win_prob_TEX` = 0.2409 + 0.2222 + 0.2051 + 0.1820 = **0.8502**
- `decisiveness` = sqrt(2 * 0.3502) = **0.837**
- `confidence` = 0.837 * exp(-1.89 / 6) = **0.611**

---

## Worked Example -- Fixture 2

**Fixture:** Division-rival low-total pitchers’ duel  
**Context:** Away ace (sub-3.50 xFIP) vs home average starter; home park factor 0.93; away bullpen 9 IP in last 3 days (12 IP in last 6); home lineup weakened by 2 bench LHB vs RHP ace. Market total 7.0.

### Representative Input Values
| Input | Away (Ace) | Home (Avg) |
|---|---|---|
| Avg wOBA vs RHP (regressed) | .325 | .300* |
| Home/Away split scalar | 0.99 | 1.01 |
| Starter SIERA | 3.20 | 4.40 |
| Stuff+ | 115 | 100 |
| last14 xFIP | 3.10 | 4.50 |
| Bullpen ERA | 3.90 | 4.00 |
| Bullpen IP last 6d | 12 | 5 |
| Park Factor (Runs) | 0.93 | 0.93 |

*\*Home lineup weakened by bench bats; equivalent wOBA depressed to .300.*

### Intermediate Computations
- **TOI_Away** = 4.5 * (.325/.320)^1.8 * 0.99 = **4.58**
- **TOI_Home** = 4.5 * (.300/.320)^1.8 * 1.01 = **4.06**
- **Away starter_skill** = 3.20 * 0.93 * 0.97 = 2.89; IP = 5.5 + 1.04 + 0.06 = **6.60**
- **Home starter_skill** = 4.40 * 0.93 = 4.09; IP = 5.5 + 0.08 - 0.02 = **5.56**
- **Away bullpen_skill** = (3.90 + 0.48) * 0.93 = 4.07; IP = 2.40
- **Home bullpen_skill** = (4.00 + 0.00) * 0.93 = 3.72; IP = 3.44
- **PDI_Away** = (2.89*6.60 + 4.07*2.40) / 9 = **3.20**
- **PDI_Home** = (4.09*5.56 + 3.72*3.44) / 9 = **3.95**
- **Away expected runs** = 4.58 * (3.95 / 4.5)^1.1 = **3.96**
- **Home expected runs** = 4.06 * (3.20 / 4.5)^1.1 = **2.83**

### Scenario Generation
| Scenario | Adjustment | Away Runs | Home Runs | Total | Winner |
|---|---|---|---|---|---|
| Baseline Median | round(exp) | 4 | 3 | 7 | Away |
| Ace Pitching Showcase | Home *0.65, Away *0.90 | 4 | 2 | 6 | Away |
| Home Lineup Surge | Home *1.30, Away *1.05 | 4 | 5 | 9 | Home |
| Away Bullpen Meltdown | Home +2.0, Away +0.5 | 4 | 6 | 10 | Home |
| Extreme Pitcher Park | floor(exp*0.75) | 3 | 2 | 5 | Away |

### Derived Weights
`R = [1.000, exp(0.4*1.30)=1.682, exp(2.0*(4.06/4.5-1))=0.823, exp(0.6*(12/6-1))=1.822, exp(3.0*0.07)=1.234]`  
`ΣR = 6.561` → weights:

| scenario_id | title | weight | team_a_runs | team_b_runs | total_runs | winner_flag_team_a |
|---|---:|---:|---:|---:|---:|:---:|
| 1 | Away Bullpen Meltdown | 0.2777 | 4 | 6 | 10 | 0 |
| 2 | Ace Pitching Showcase | 0.2564 | 4 | 2 | 6 | 1 |
| 3 | Extreme Pitcher Park | 0.1881 | 3 | 2 | 5 | 1 |
| 4 | Baseline Median Outcome | 0.1525 | 4 | 3 | 7 | 1 |
| 5 | Home Lineup Surge | 0.1253 | 4 | 5 | 9 | 0 |

*Sum of weights = 1.0000*

### Uncertainty
- `mean_total` = 0.2777*10 + 0.2564*6 + 0.1881*5 + 0.1525*7 + 0.1253*9 = **7.45**
- `total_sd` = sqrt( 0.2777*(10-7.45)² + 0.2564*(6-7.45)² + 0.1881*(5-7.45)² + 0.1525*(7-7.45)² + 0.1253*(9-7.45)² ) = **2.19**
- `win_prob_Away` = 0.2564 + 0.1881 + 0.1525 = **0.5970**
- `decisiveness` = sqrt(2 * 0.0970) = **0.440**
- `confidence` = 0.440 * exp(-2.19 / 6) = **0.306**

---

## Execution Declaration
**Option A (LLM estimation).** The pipeline, formulas, and scenario tables above are fully specified and deterministic, but the numerical values in the worked examples are generated via structured estimation using representative static-file values rather than executed code against a live database.