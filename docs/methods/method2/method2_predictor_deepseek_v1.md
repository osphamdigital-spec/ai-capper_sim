# Method 2 — Independent MLB Prediction Engine  
**Option A (LLM estimation)**  
**I use 4 scenarios.**

## 1. Philosophy
The engine models future MLB games as a discrete probability distribution over (team_a_runs, team_b_runs) using exactly four representative outcomes. Each outcome corresponds to a *distinct, data‑driven causal path* defined by the performance states of the two starting pitchers. Weights are **derived** from each starter’s probability of a “good” start, not assigned flat constants. The engine is fully independent — it does not reference or attempt to replicate any other method — and is designed to maximise out‑of‑sample calibration and predictive accuracy. Because no historical confirmed‑lineup feed exists for backtesting, the pipeline is built to perform well in real‑time, shadow‑mode evaluation.

The **four‑scenario choice** is justified by the 2×2 interaction of starter performance (good/bad), which naturally partitions the run‑space into low‑scoring duels, split‑dominance blowouts, and high‑scoring slugfests. Each scenario is materially different in winner, run environment, or both, and the set is compact enough to avoid pseudo‑precision. The engine also computes, from the scenario table alone, a raw total‑runs standard deviation (`total_sd`) and a confidence value, giving Layer B a single‑number measure of prediction dispersion.

---

## 2. Data Manifest
Every listed field materially influences at least one calculation. Sources: `mlb_api` (live confirmed lineups), `static` files.

| Source | Field(s) | Transformation | Purpose |
|--------|----------|----------------|---------|
| `park_factors_all.txt` | Park Factor | Direct lookup → `pf` | Scales all run estimates to the home park |
| `pitchers_xfip_siera.txt` | xFIP, Stuff+ | `base_RA9 = (xFIP / 4.20) * 4.5 * pf` ; `obs_dom = 2*(4.20‑xFIP) + 0.1*(Stuff+‑100)` | Core pitching strength and probability of a dominant game |
| `Bullpen.txt` | IP (last 3 days) | `fatigue_index = max(0, (IP3d – 8)/8)` ; `bp_RA9 = 4.0 + 0.5 * fatigue_index` | Bullpen fatigue impact on late‑innings runs |
| `splits_vs_LHP.txt`, `splits_vs_RHP.txt` | wOBA vs. LHP, wOBA vs. RHP | For each batter, look up wOBA vs. opponent starter’s handedness; average over nine spots → `team_wOBA` | Offensive strength adjusted for platoon advantage |
| `lineup_tracker.txt` (live confirmed) | Batting order, bat_hand | Identifies which split file to use for each batter | Required to compute lineup‑average wOBA |

**Constant league parameters:** `lgAvgRA9 = 4.5`, `lgAvgxFIP = 4.20`, `lgAvg_wOBA = 0.320`. The starter innings share is fixed at 0.61; bullpen innings share at 0.39.

---

## 3. Prediction Pipeline (conceptual, Option A)

1. **Data extraction** – Gather park factor, starter xFIP/Stuff+, bullpen IP over last 3 days, and the nine confirmed batters with handedness for both teams.
2. **Feature engineering**  
   - Compute `team_wOBA` and `wOBA_factor = team_wOBA / 0.320`.  
   - Compute each starter’s `base_RA9` and his bullpen’s `bp_RA9`.  
   - Combine into team effective pitching: `eff_RA9 = base_RA9 * 0.61 + bp_RA9 * 0.39`.  
   - Compute dominance score and `p_good` per starter.
3. **Scenario definition** – For each starter, define two adjusted RA9 values:  
   - **Good**: `RA9_adj = base_RA9 – 0.75`  
   - **Bad**: `RA9_adj = base_RA9 + 0.75`  
   (0.75 is a fixed displacement representing ~1.5σ of game‑level RA9.)
4. **Weight derivation** – Scenario weights are the products of the relevant `p_good` / `(1‑p_good)` values. They inherently sum to 1 because the two binary variables are modelled as independent.
5. **Run calculation** – For each scenario, compute opponent‑adjusted runs:  
   `team_runs = 4.5 * pf * wOBA_factor * (opp_effRA9 / 4.5)`, where `opp_effRA9` uses the scenario‑adjusted starter RA9.
6. **Table assembly**  
   - `total_runs = team_a_runs + team_b_runs` (rounded to 2 decimals, error ≤ 0.01).  
   - `winner_flag_team_a = 1` iff `team_a_runs > team_b_runs`.  
   - Sort by descending weight, assign `scenario_id`.
   - Give a short descriptive title.
7. **Uncertainty outputs** – `total_sd` and `confidence` (see Section 7).

No component is decorative; every step changes the final scenarios.

---

## 4. Feature Importance Ranking
1. **Starting pitcher quality (xFIP, Stuff+)** – Directly sets the level of all run estimates and the scenario weights; dominates the predictions.
2. **Bullpen fatigue** – Alters late‑game scoring, most noticeable in the “bad” starter states.
3. **Lineup platoon wOBA** – Scales each team’s offence; critically changes when a team replaces regulars with opposite‑hand bench bats.
4. **Park factor** – A uniform multiplier; less variation game‑to‑game within a park type but essential for absolute calibration.

---

## 5. Scenario Construction & Weighting Logic
Each starter has an independent probability `p_good` of delivering a “good” start, derived from his dominance score:

```
p_good = 1 / (1 + exp(-obs_dom))
obs_dom = 2*(4.20 - xFIP) + 0.1*(Stuff+ - 100)
```

This ensures `p_good` varies with the pitcher’s true talent: higher for low‑xFIP, high‑Stuff+ aces. The four scenario weights are:

| Scenario | State | Weight formula |
|----------|-------|----------------|
| 1        | Both starters good | `p_away_good × p_home_good` |
| 2        | Away good, home bad | `p_away_good × (1 – p_home_good)` |
| 3        | Away bad, home good | `(1 – p_away_good) × p_home_good` |
| 4        | Both bad | `(1 – p_away_good) × (1 – p_home_good)` |

The sum is exactly 1.000000 by construction. Each combination yields a distinct run environment and, via the run model, a single winner, so the four scenarios span the essential game‑path archetypes: pitchers’ duel, one‑sided blowout (two types), and slugfest.

---

## 6. Run Estimation in Detail
For a given scenario (with known “good”/“bad” states for both starters):

```
team_A_runs = 4.5 * pf * wOBA_factor_A * (eff_RA9_B / 4.5)
team_B_runs = 4.5 * pf * wOBA_factor_B * (eff_RA9_A / 4.5)
```

where  
- `eff_RA9_B` = (home starter RA9_adj * 0.61) + (home bullpen RA9 * 0.39)  
- `eff_RA9_A` = (away starter RA9_adj * 0.61) + (away bullpen RA9 * 0.39)

The `RA9_adj` values are the scenario‑specific good/bad numbers. The formula embeds the logic that a stronger opponent pitching staff (lower `eff_RA9`) reduces a team’s expected runs. All values originate from Section 2.

---

## 7. Worked Example — Fixture 1
**Fixture 1** — TEX (away) @ MIA (home), 2026‑06‑24  
Market: away –125 / home +107, total 7.5  
Park factor (`loanDepot park`): **0.95**

**Lineups** (confirmed, representative splits):  
- TEX: 2 LHB, 7 RHB vs. RHP → `wOBA_A = (2×0.34 + 7×0.31)/9 = 0.3167`, factor = 0.9897  
- MIA: 3 LHB, 6 RHB vs. RHP → `wOBA_B = 0.3200`, factor = 1.0000

**Pitching**  
- TEX starter (RHP): xFIP = 3.80, Stuff+ = 105 → `base_RA9 = (3.80/4.20)*4.5*0.95 = 3.868`
- MIA starter (RHP): xFIP = 4.40, Stuff+ = 95 → `base_RA9 = 4.478`
- TEX bullpen: IP3d = 8 → fatigue_idx = 0 → `bp_RA9 = 4.00`
- MIA bullpen: IP3d = 10 → fatigue_idx = (10‑8)/8 = 0.25 → `bp_RA9 = 4.00 + 0.5*0.25 = 4.125`

**Dominance & probabilities**  
TEX: `obs_dom = 2*(4.20‑3.80) + 0.1*(5) = 1.30` → `p_good = 1/(1+e^(-1.30)) = 0.7860`  
MIA: `obs_dom = 2*(4.20‑4.40) + 0.1*(-5) = -0.90` → `p_good = 1/(1+e^(0.90)) = 0.2890`

**Weights**  
- Both good: 0.7860 × 0.2890 = **0.2272**  
- TEX good / MIA bad: 0.7860 × 0.7110 = **0.5588**  
- TEX bad / MIA good: 0.2140 × 0.2890 = **0.0618**  
- Both bad: 0.2140 × 0.7110 = **0.1522**  
Sum = 1.0000

**Scenario runs** (d = 0.75)  
*Both good*: MIA good adj=3.728, eff=3.728×0.61+4.125×0.39=3.883; TEX good adj=3.118, eff=3.462  
- A_runs = 4.5×0.95×0.9897×(3.883/4.5)=3.649  
- B_runs = 4.5×0.95×1.0×(3.462/4.5)=3.289 → total 6.94, TEX wins  

*TEX good / MIA bad*: MIA bad adj=5.228, eff=5.228×0.61+4.125×0.39=4.798  
- A_runs = 4.5×0.95×0.9897×(4.798/4.5)=4.509  
- B_runs = 3.289 → total 7.80, TEX wins  

*TEX bad / MIA good*: TEX bad adj=4.618, eff=4.377  
- A_runs = 3.649 (MIA good)  
- B_runs = 4.5×0.95×1.0×(4.377/4.5)=4.158 → total 7.81, MIA wins  

*Both bad*: TEX bad eff=4.377, MIA bad eff=4.798  
- A_runs = 4.509  
- B_runs = 4.158 → total 8.67, TEX wins  

**Scenario table** (sorted by weight descending)

| scenario_id | weight  | team_a_runs | team_b_runs | total_runs | winner_flag | title                   |
|-------------|---------|-------------|-------------|------------|-------------|-------------------------|
| 1           | 0.5588  | 4.51        | 3.29        | 7.80       | 1           | Away Dominance Medium   |
| 2           | 0.2272  | 3.65        | 3.29        | 6.94       | 1           | Ace Duel Low‑Scoring    |
| 3           | 0.1522  | 4.51        | 4.16        | 8.67       | 1           | Slugfest Road Win       |
| 4           | 0.0618  | 3.65        | 4.16        | 7.81       | 0           | Home Upset Snipes Win   |

**Derived uncertainty**  
Mean total = 0.5588×7.80 + 0.2272×6.94 + 0.1522×8.67 + 0.0618×7.81 = 7.73  
Weighted variance = 0.5588*(7.80‑7.73)² + 0.2272*(6.94‑7.73)² + 0.1522*(8.67‑7.73)² + 0.0618*(7.81‑7.73)² = **0.282**  
`total_sd = 0.53`  
`confidence = 1 – (0.53 / 7.73) = 0.9314`

---

## 8. Worked Example — Fixture 2
**Fixture 2** — Division‑rival low‑total duel  
Market: away –140 / home +120, total 7.0  
Park: pitcher‑suppressive, `pf = 0.93`

**Away team (A)**  
Ace starter: xFIP = 3.30, Stuff+ = 115 → `base_RA9 = (3.30/4.20)*4.5*0.93 = 3.288`  
Bullpen: IP3d = 9 → fatigue_idx = (9‑8)/8 = 0.125 → `bp_RA9 = 4.0 + 0.5×0.125 = 4.0625`  
Lineup: 5 RHB, 4 LHB vs. RHP → `wOBA_A = (5×0.31 + 4×0.34)/9 = 0.3233`, factor = 1.010

**Home team (B)**  
Average starter: xFIP = 4.10, Stuff+ = 100 → `base_RA9 = (4.10/4.20)*4.5*0.93 = 4.085`  
Bullpen: IP3d = 6 → fatigue_idx = 0 → `bp_RA9 = 4.00`  
Lineup: 2 regular RHB replaced by LHB → now 4 RHB, 5 LHB vs. RHP → `wOBA_B = (4×0.31 + 5×0.34)/9 = 0.3267`, factor = 1.021

**Dominance**  
Away: `obs_dom = 2*(4.20‑3.30) + 0.1*(15) = 2×0.90 + 1.5 = 3.30` → `p_good = 0.964`  
Home: `obs_dom = 2*(4.20‑4.10) + 0.0 = 0.20` → `p_good = 0.550`

**Weights**  
- Both good: 0.964×0.550 = 0.5302  
- Away good, home bad: 0.964×0.450 = 0.4338  
- Away bad, home good: 0.036×0.550 = 0.0198  
- Both bad: 0.036×0.450 = 0.0162  
Sum = 1.0000

**Scenario runs**  
*Both good*  
Home starter good=4.085‑0.75=3.335, eff=3.335×0.61+4.00×0.39=3.594  
Away starter good=3.288‑0.75=2.538, eff=2.538×0.61+4.0625×0.39=3.132  
Away runs = 4.5×0.93×1.010×(3.594/4.5)=3.375  
Home runs = 4.5×0.93×1.021×(3.132/4.5)=2.974 → total 6.35, away wins  

*Away good, home bad*  
Home bad=4.835, eff=4.835×0.61+4.00×0.39=4.510  
Away runs = 4.5×0.93×1.010×(4.510/4.5)=4.236  
Home runs = 2.974 → total 7.21, away wins  

*Away bad, home good*  
Away bad=4.038, eff=4.038×0.61+4.0625×0.39=4.047  
Home runs = 4.5×0.93×1.021×(4.047/4.5)=3.842  
Away runs = 3.375 → total 7.22, home wins  

*Both bad*  
Away runs = 4.236, home runs = 3.842 → total 8.08, away wins  

**Scenario table**

| scenario_id | weight  | team_a_runs | team_b_runs | total_runs | winner_flag | title                   |
|-------------|---------|-------------|-------------|------------|-------------|-------------------------|
| 1           | 0.5302  | 3.38        | 2.97        | 6.35       | 1           | Ace Gem Low‑Total       |
| 2           | 0.4338  | 4.24        | 2.97        | 7.21       | 1           | Road Power Silence      |
| 3           | 0.0198  | 3.38        | 3.84        | 7.22       | 0           | Home Platoon Pulls Upset|
| 4           | 0.0162  | 4.24        | 3.84        | 8.08       | 1           | Both Shelled Hitters’ Day|

**Derived uncertainty**  
Mean total = 0.5302×6.35 + 0.4338×7.21 + 0.0198×7.22 + 0.0162×8.08 = 6.77  
Weighted variance = 0.5302×(6.35‑6.77)² + 0.4338×(7.21‑6.77)² + 0.0198×(7.22‑6.77)² + 0.0162×(8.08‑6.77)² = **0.211**  
`total_sd = 0.46`  
`confidence = 1 – (0.46 / 6.77) = 0.9320`

---

## 9. total_sd and Confidence Formulas
- **total_sd** = sqrt[ Σ weight_i × (total_runs_i – mean_total)² ], where `mean_total = Σ weight_i × total_runs_i`.  
  All numbers come exclusively from the scenario table.
- **confidence** = `1 – (total_sd / mean_total)`.  
  This gives a value in (0,1) that rises when the run‑total distribution is tightly clustered; it is a deterministic, reproducible measure of the engine’s dispersion for the specific game.

---

## 10. Execution Declaration
**Option A (LLM estimation).**  
The pipeline describes the information flow and arithmetic exactly; it does not require a Python runtime. The two worked examples demonstrate every calculation. All source‑file references are to the static data catalog listed in the prompt, and no third‑party packages are needed.