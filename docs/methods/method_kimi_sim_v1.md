# Method Document - APEX Simulation v1.0

## 1. PHILOSOPHY
Betting edge in MLB is not in the mean; it is in the conditional shape of run distributions. Markets efficiently price central tendencies but systematically underweight path-dependent asymmetries: cascading platoon advantages, non-linear bullpen fatigue, weather-park interaction tails, and travel-schedule equity drifts. We simulate plausible game states rather than project a single outcome. Positive unit-weighted ROI is harvested by forcing the market line to compete against our full distribution, not a point estimate.

## 2. SCENARIO ENGINE
Generate exactly 11 scenarios (IDs 0–10). Scenario 0 is the base state; Scenarios 1–5 are Team A–favorable states; Scenarios 6–10 are Team B–favorable states. Each scenario produces deterministic floats for `team_a_runs`, `team_b_runs`, `total_runs`, and an integer `winner_flag_team_a` (1 or 0).

**Scenario 0 — Base State**  
Both teams score their regressed true-talent expected runs adjusted for the opposing starting pitcher’s handedness, ballpark factor, and league-average bullpen coverage. Compute Base_Runs_A and Base_Runs_B via BaseRuns using regressed wOBA splits (60% current-season / 40% prior-season, stabilized at 250 PA), the opponent SP’s blended xFIP/SIERA projection, and the park-adjusted run environment. Assume 5.2 IP for the starter and 3.8 IP of league-average relief.

**Scenarios 1–5 — Team A Favorable / Positive Skew**  
1. **SP Disadvantage (Team B):** If Team B SP faces a heavy opposite-hand lineup (>55% of projected PA) and his regressed platoon wOBA allowed split exceeds league average by ≥30 points, OR if he threw >100 pitches with <5 days rest, scale Base_Runs_A by +10% and Base_Runs_B by −2%. If neither condition is met, scale Base_Runs_A by +3%.  
2. **Bullpen Meltdown (Team B):** If Team B’s top 3 leverage relievers have thrown >80 pitches over the last 2 days or fewer than 2 high-leverage arms are fully rested, scale Base_Runs_A by +12% in relief innings (net +4.5% total). If rested normally, scale Base_Runs_A by +2%.  
3. **Weather/Park Amplification:** If wind is blowing out at ≥10 mph, temperature ≥75°F, and park HR factor ≥1.05, scale both teams by +6%, then add +4% to Team A if Team A’s flyball rate exceeds Team B’s. If conditions are neutral, scale Base_Runs_A by +2%.  
4. **Umpire Zone Shrink:** If the home plate umpire’s historical called-strike rate is >1.5 SD below league mean and Team A’s lineup BB% is above league average, scale Base_Runs_A by +6% and Base_Runs_B by −3%. If umpire is neutral, scale Base_Runs_A by +2%.  
5. **Travel/Schedule Edge (Team A):** If Team B is on its 3rd game in a 3rd city within 5 days, or crossed >2 time zones without an off day while Team A has not, scale Base_Runs_A by +7% and Base_Runs_B by −5%. Otherwise scale Base_Runs_A by +2%.

**Scenarios 6–10 — Team B Favorable / Negative Skew**  
Mirror 1–5 with direction reversed:  
6. **SP Disadvantage (Team A):** Scale Base_Runs_B by +10% (or +3% if neutral); Base_Runs_A by −2% if conditions met.  
7. **Bullpen Meltdown (Team A):** Scale Base_Runs_B by +12% in relief (or +2% if neutral).  
8. **Weather/Park Suppression:** Wind blowing in ≥10 mph, temp ≤55°F, or precipitation probability >40%. Scale both teams by −6%, with extra −4% to Team A if Team A is more flyball-heavy. Neutral: −2% to Team A.  
9. **Umpire Zone Expand:** Umpire called-strike rate >1.5 SD above mean benefiting Team B pitching. Scale Team A by −6%, Team B by +3%. Neutral: −2% to Team A.  
10. **Travel/Schedule Edge (Team B):** Mirror #5. Scale Base_Runs_B by +7%, Base_Runs_A by −5%. Neutral: −2% to Team A.

**Tie-Breaking for `winner_flag_team_a`**  
If `team_a_runs` equals `team_b_runs` after rounding to two decimals, add 0.01 to the home team’s run total, then set `winner_flag_team_a = 1` if Team A is home; otherwise `0`. This preserves a strict binary flag. `total_runs` must be recalculated after any tie-break adjustment.

**Scenario Titles**  
0: BASE  
1: SP_DISADV_B  
2: PEN_MELT_B  
3: WEATHER_AMP  
4: UMP_SHRINK  
5: TRAVEL_EDGE_A  
6: SP_DISADV_A  
7: PEN_MELT_A  
8: WEATHER_SUP  
9: UMP_EXPAND  
10: TRAVEL_EDGE_B

## 3. WEIGHTING LOGIC
Weights must sum to 1.000 (±0.001) and are grounded in the empirical strength of each narrative, not a symmetric default.

Let Base_Runs_A and Base_Runs_B be the Scenario 0 outputs.  
For i=1–5, define Delta_A_i = `team_a_runs_i` − Base_Runs_A.  
For i=6–10, define Delta_B_i = `team_b_runs_i` − Base_Runs_B.  

Signal score: s_i = min(3, floor(|delta_i| / 0.35)), where delta_i uses Delta_A_i for i=1–5 and Delta_B_i for i=6–10. This maps run deviation to an ordinal 0–3 strength. Scenarios that trigger the “neutral/minimal” branch will naturally yield |delta| < 0.35, so s_i = 0.

Sum_S_pos = Σ s_i for i=1..5  
Sum_S_neg = Σ s_i for i=6..10  

Base weight: w_0 = 0.28.  
Remaining pool: 0.72.  

Apply a minimum prior of 0.4 to each side to prevent zeroing out tail scenarios:  
Effective_pos = Sum_S_pos + 0.4  
Effective_neg = Sum_S_neg + 0.4  
Total_eff = Effective_pos + Effective_neg  

Pool_pos = 0.72 × (Effective_pos / Total_eff)  
Pool_neg = 0.72 × (Effective_neg / Total_eff)  

Distribute within pools proportionally by signal strength:  
For i=1..5: w_i = Pool_pos × (s_i + 0.1) / (Sum_S_pos + 0.5)  
For i=6..10: w_i = Pool_neg × (s_i + 0.1) / (Sum_S_neg + 0.5)  

The +0.1 epsilon guarantees non-zero weight for every scenario, preserving tail risk in the distribution.

## 4. EDGE GATE
The backend computes `model_p` = Σ(w_i × winner_flag_team_a_i). Convert the market moneyline to fair implied probability (remove vig equally from both sides). Let `raw_edge` = |model_p − fair_implied| for the side with positive edge. If neither side has positive edge, PASS.

Compute `consensus_score` = Σ w_i for all scenarios where `winner_flag_team_a` matches the chosen side’s outcome (sum flags=1 if betting Team A; sum flags=0 if betting Team B).

Adjust `raw_edge` by the Favorite-Longshot deduction in Section 5 to produce `net_edge`.

Gate thresholds (evaluated in order; if `dispersion_verdict` = "PASS", override to PASS immediately; if "CAP", downgrade any 3u to 1u):  
- **3u:** `net_edge` ≥ 8.0%, `consensus_score` ≥ 0.60, and the chosen side’s price is not shorter than -200 (implied ≤ 66.7%) if a favorite, nor longer than +250 (implied ≥ 28.6%) if an underdog.  
- **1u:** `net_edge` ≥ 4.5% and `consensus_score` ≥ 0.53.  
- **LEAN:** `net_edge` ≥ 2.5% and `consensus_score` ≥ 0.51.  
- **PASS:** All other cases.

## 5. FAVORITE-LONGSHOT HANDLING
MLB moneylines exhibit a structural tax at the extremes due to retail flow and hold concentration. Deduct the following from `raw_edge` to arrive at `net_edge` before the Edge Gate. Apply only the single highest applicable bracket; do not stack deductions.

- Chosen side implied probability ≥ 62.5% (price ≤ -167): **deduct 2.0%**.  
- Chosen side implied probability ≥ 58.3% (price ≤ -140): **deduct 1.0%**.  
- Chosen side implied probability ≤ 30.0% (price ≥ +233): **deduct 1.5%**.  
- Chosen side implied probability ≤ 25.0% (price ≥ +300): **deduct 2.5%**.

No deduction is applied when implied probability is between 30.0% and 58.3%. Rationale: heavy favorites and lottery longshots are systematically overpriced by the market; we demand excess edge to compensate for the friction.

## 6. DISPERSION RULES
`dispersion` is the weighted standard deviation of `total_runs` across all 11 scenarios:  
`dispersion = sqrt( Σ [ w_i × (total_runs_i − mean_total)^2 ] )`  
where `mean_total = Σ (w_i × total_runs_i)`.

Emit a single global `dispersion_verdict` string mapped as follows:  
- **"OK":** `dispersion` ≤ 1.70 runs. No stake restriction beyond the Edge Gate.  
- **"CAP":** 1.70 < `dispersion` ≤ 2.90 runs. If the Edge Gate returns 3u, downgrade the bet stake to 1u. 1u and LEAN stand.  
- **"PASS":** `dispersion` > 2.90 runs. Force PASS. Scenario divergence is too wide; the mean outcome is not actionable.

## 7. TOTALS
Use `mean_total` supplied by the backend. Compare to the market total line. If `dispersion_verdict` = "PASS", PASS on totals.

Compute `delta = mean_total − market_total`.  
- If `delta` ≥ +0.70 and `dispersion_verdict` = "OK": **OVER 1u**.  
- If `delta` ≥ +0.40: **OVER LEAN**.  
- If `delta` ≤ −0.70 and `dispersion_verdict` = "OK": **UNDER 1u**.  
- If `delta` ≤ −0.40: **UNDER LEAN**.  
- If |`delta`| < 0.40: **PASS**.

If `dispersion_verdict` = "CAP", totals are capped at LEAN regardless of delta magnitude (no 1u on totals under elevated dispersion). No 3u is ever wagered on totals.

## OUTPUT CONTRACT
The engine must output:  
- A JSON array of 11 scenario objects, each containing exactly: `scenario_id` (integer 0–10), `title` (string per Section 2), `weight` (float), `team_a_runs` (float), `team_b_runs` (float), `total_runs` (float), `winner_flag_team_a` (integer 1 or 0).  
- One global string field `dispersion_verdict` with value `"OK"`, `"CAP"`, or `"PASS"`.  
- `weight` values must sum to 1.000 (±0.001).  
- Ties in `winner_flag_team_a` are resolved by the deterministic home-team +0.01 rule in Section 2.
## MACHINE-READABLE GATE (Layer B / run_picks.py)
<!-- ML edge in percentage points; totals edge in raw runs (mean_total - line).
     Base edge cutoffs only; secondary conditions (FLB, consensus/sweep, price
     ceilings, weather/key-number rules) are not yet executed by run_picks.py. -->
GATE_ML: 3u>=8.0 1u>=4.5 lean>=2.5
GATE_TOTALS: 3u>=99 1u>=0.70 lean>=0.40
