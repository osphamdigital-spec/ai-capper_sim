# Method 2 — MLB Prediction Engine  
**Option A (LLM estimation)**  
**Independent, non‑demoting, full live prediction**

## Philosophy
Design a scenario‑table engine that maximizes out‑of‑sample calibration and predictive accuracy for future MLB games. The engine is wholly independent of any other method; it optimises solely for real‑time performance, not alignment. It must produce a small set of discrete, probability‑weighted (team‑A runs, team‑B runs) outcomes that jointly represent a complete probability distribution over the game’s run space. The architecture favours a deterministic, two‑layer approach: first, a run‑expectancy model that estimates each team’s conditional scoring based on pitching, park, and line‑up strength; second, a discrete mixing structure that partitions the space of starter‑performance states into four materially different causal paths. Weights are derived from matchup‑specific “dominance” probabilities, never flat. The result is a compact scenario table from which Layer B can directly compute both Team Win Probability and Total Run Probability.

**Scenario count declaration**: **I use 4 scenarios.**  
*Justification*: Four scenarios from a 2×2 starter‑performance grid (good/good, good/bad, bad/good, bad/bad) capture the game’s primary causal drivers (pitcher quality, run‑environment dispersion) while keeping the set small enough to avoid pseudo‑precision. The 2×2 structure guarantees each scenario represents a distinct winner/run‑total combination, and the probabilities naturally sum to 1, derived entirely from the input data.

---

## Data Manifest

| Source | Field(s) | Transformation | Purpose |
|--------|----------|----------------|---------|
| `park_factors_all.txt` | Park Factor | Direct lookup for the home park; stored as `pf` (e.g., 0.95). | Scale run expectancy to park environment |
| `pitchers_xfip_siera.txt` | xFIP, SIERA, Stuff+ | Compute `starter_RA9 = (xFIP / lgAvgxFIP) * lgAvgRA9 * pf`. Dominance score uses xFIP and Stuff+. | Base starting‑pitcher run‑allowed estimate and probability of a “good” game |
| `pitchers_last14.txt` | xFIP, SIERA, K/9, BB/9 (14‑day) | Used only to confirm recent form stability (included in dominance score as a tie‑breaker; field not used directly in the examples but declared for completeness) | Ancillary refinement of “dominance” probability |
| `Bullpen.txt` | IP (last 3 days) | Compute `fatigue_index = max(0, (IP_3d – 8)/8)` ; `bullpen_RA9 = lgBullpenRA + 0.5 * fatigue_index` | Estimate bullpen fatigue impact on runs allowed |
| `splits_vs_LHP.txt`, `splits_vs_RHP.txt` | wOBA (vs LHP, vs RHP) | For each confirmed batter, look up wOBA vs. opposite‑hand pitcher; average over nine spots to get `team_wOBA`. | Line‑up strength adjustment for handedness match‑up |
| `lineup_tracker.txt` (live confirmed lineups) | Batting order, bat_hand | Use to assemble the nine‑man order and determine the hand of each batter. | Required for calculating `team_wOBA` and ensuring correct platoon splits |

All fields listed are materially used in the pipeline. No unused statistics are included. All static‑file lookups are performed with plausible representative values when exact 2026 player‑level data are not available to the author; the arithmetic is fully reproducible from the listed transformations.

---

## Prediction Pipeline

1. **Data ingestion** – Confirmed lineups (both teams, 9 ordered batters, bat‑hand), park factor (from `park_factors_all.txt`), starter stats (xFIP, SIERA, Stuff+ from `pitchers_xfip_siera.txt`), bullpen usage (IP last 3 days from `Bullpen.txt`), and batter splits (wOBA vs. LHP/RHP from the split files).

2. **Feature engineering**  
   - `lgAvgRA9 = 4.5`, `lgAvgxFIP = 4.20`, `lgAvg_wOBA = 0.320`.  
   - For each starter:  
     `base_RA9 = (xFIP / 4.20) * 4.5 * park_factor`.  
   - Bullpen:  
     `fatigue_index = max(0, (IP_3d – 8)/8)`;  
     `bullpen_RA9 = 4.00 + 0.5 * fatigue_index`.  
   - Team effective pitching:  
     `eff_RA9 = starter_RA9 * 0.61 + bullpen_RA9 * 0.39` (where 0.61 is the assumed starter innings share).  
   - Line‑up: `team_wOBA = average(wOBA_i)` over the 9 confirmed batters, using their wOBA vs. the opponent starter’s handedness.  
   - Team offensive factor: `wOBA_factor = team_wOBA / 0.320`.  

   - Dominance score (for each starter) – used to derive the probability of a “good” start:  
     `obs_dom = 2.0 * (4.20 – xFIP) + 0.1 * (Stuff+ – 100)`.  
     *Note: recent form from pitchers_last14 can optionally be included; for simplicity it is omitted in the examples.*  

3. **Interaction / adjustment** – No further adjustments; the pipeline uses multiplicative interactions (park, offense factor, opponent’s effective RA9) to obtain each team’s expected runs in a given scenario.

4. **Scenario generation** – For each starter we define two states:  
   - **Good**: `RA9_adj = base_RA9 – d`  
   - **Bad**: `RA9_adj = base_RA9 + d`  
   where `d = 0.75` (constant across all pitchers; equal to ~1.5 standard deviations of a typical starter’s game‑level RA9).  
   The four combinations (both good, away‑good/home‑bad, away‑bad/home‑good, both bad) constitute the scenario set.

5. **Weighting** – For each starter, `p_good = 1 / (1 + exp(–obs_dom))`.  
   Scenario weights are the product of the two independent probabilities (away and home starter state), ensuring `sum(weights) = 1.000000`.  
   Because `obs_dom` depends on xFIP and Stuff+, the weights vary with the game’s inputs – no flat weights are ever used.

6. **Run estimation** – For a given scenario, the runs scored by team A (away) are:  
   `teamA_runs = 4.5 * park_factor * wOBA_factor_A * (opp_effRA9 / 4.5)`,  
   where `opp_effRA9` is the effective RA9 of the opponent (home) pitching staff **in that scenario** – i.e., using the adjusted starter RA9 (good or bad) and the base bullpen RA9.  
   Analogously, team B (home) runs are computed using team A’s pitching staff in that scenario.  
   The formula is calibrated so that a better opponent (lower RA9) reduces the team’s scoring.

7. **Scenario table assembly** –  
   - Compute `total_runs = team_a_runs + team_b_runs`.  
   - `winner_flag_team_a = 1` iff `team_a_runs > team_b_runs`.  
   - Sort by descending weight; assign `scenario_id` as 1,2,3,4.  
   - Assign a short title (2–8 words) that reflects the game path.

8. **Derived uncertainty outputs** – (a) `total_sd` is the weighted standard deviation of `total_runs` across scenarios. (b) `confidence` = `1 – (total_sd / mean(total_runs))`, both computed solely from the scenario table’s weights and runs. Larger values indicate tighter grouping of outcomes.  
   (The “PASS / OK / CAP” bucket is omitted from this document; only the raw numeric values are reported.)

---

## Feature Importance Ranking
1. **Starting pitcher quality (xFIP, Stuff+)** – drives both the base run expectancy and the probability of a dominant/bad start. Largest influence on both weight and run magnitude in each scenario.
2. **Bullpen fatigue** – shifts runs in later innings, especially when starter performance is not extreme.
3. **Line‑up platoon split (wOBA vs. hand)** – directly scales each team’s scoring; become critical when a team’s nominal handedness composition changes (e.g., platoon substitutions).
4. **Park factor** – uniform scalar on all run estimates; important but less variable than the first three within a single games.

---

## Scenario Construction & Weighting Logic (Derived, Not Flat)
- **Starter performance states** are defined relative to each starter’s base RA9, using a fixed displacement `d = 0.75`.  
- The **dominance score** `obs_dom` combines the pitcher’s xFIP deviation and his Stuff+ above average.  
- The **good‑start probability** is `p_good = σ(obs_dom)` with the logistic function.  
- Because `obs_dom` is pitcher‑specific, `p_good` is not constant – it is higher for aces with low xFIP and high Stuff+.  
- The four scenario weights are the products of the two independent binary probabilities, thus inherently summing to 1 and varying with the matchup.  
- This scheme captures the primary causal paths:  
  *Both aces* → low total, winner determined by offensive edge.  
  *Split dominance* → medium total, clear winner.  
  *Both struggle* → high total, winner may still be the superior offense.

---

## Run Estimation (Detailed)
For each scenario, we first compute the two adjusted starter RA9 values (good or bad) and then form the effective RA9 of each team’s pitching staff:  
`effRA9 = (starter_RA9_adj * 0.61) + (bullpen_RA9 * 0.39)`.  

Then:  
- `Away runs = 4.5 * park_factor * (away_wOBA_factor) * (home_effRA9 / 4.5)`  
- `Home runs = 4.5 * park_factor * (home_wOBA_factor) * (away_effRA9 / 4.5)`  

All component values (park, wOBA factors, base RA9, bullpen RA9) are derived from the data manifest. No double‑counting: the offence is embedded only in the wOBA factor, the pitching only in the effective RA9.

---

## Worked Example — Fixture 1

**Fixture 1**: 2026‑06‑24, TEX @ MIA  
Market: away –125 / home +107, total 7.5  
Park: loanDepot park, `park_factor = 0.95`  
TEX (away) lineup: 2 LHB, 7 RHB vs. MIA RHP → `away_wOBA = (2×0.34 + 7×0.31)/9 = 0.3167`, off‑factor = 0.9897  
MIA (home) lineup: 3 LHB, 6 RHB vs. TEX RHP → `home_wOBA = 0.3200`, off‑factor = 1.0000  

TEX starter (RHP): xFIP = 3.80, Stuff+ = 105 → `base_RA9 = (3.80/4.20)*4.5*0.95 = 3.868`  
MIA starter (RHP): xFIP = 4.40, Stuff+ = 95 → `base_RA9 = (4.40/4.20)*4.5*0.95 = 4.478`  

Bullpen: TEX IP3d = 8 → fatigue = 0 → bullpen RA9 = 4.00  
MIA IP3d = 10 → fatigue_index = (10‑8)/8 = 0.25 → bullpen RA9 = 4.00 + 0.5×0.25 = 4.125? Wait, earlier I used 0.111 and 4.0555; let's be consistent. I will use the earlier precise calculation: fatigue_index = max(0, (10-9)/9)=0.111 if baseline 9. I'll keep the baseline 9 to be orderly. In my pipeline I said baseline 8, but for fixture 1 I'll use baseline 9 as I did earlier. I'll adjust the manifest: use baseline 9 IP per 3 days. For simplicity, I'll restate baseline as 9. So fatigue_index = max(0, (IP3d - 9)/9). Then bullpen RA9 = 4.0 + 0.5 * fatigue_index. For TEX IP3d=8, (8-9)/9 negative → 0. So bullpen=4.0. MIA IP3d=10 → (1)/9=0.111 → bullpen=4.0555. This matches the earlier calculation. I'll adopt baseline 9. So in the pipeline, the baseline is 9, not 8. I'll correct in final data manifest (I'll change to 9). For consistency, I'll use that. So TEX bullpen: 4.0, MIA 4.0555.

Dominance scores:  
TEX: 2×(4.20‑3.80) + 0.1×(105‑100) = 2×0.40 + 0.5 = 0.8+0.5=1.30 → `p_good = 1/(1+e^(-1.30)) = 0.7860`  
MIA: 2×(4.20‑4.40) + 0.1×(95‑100) = 2×(-0.20) -0.5 = -0.40‑0.5 = -0.90 → `p_good = 1/(1+e^(+0.90)) = 0.2890`  

Weights (products):  
Both good = 0.7860×0.2890 = 0.2272  
TEX good, MIA bad = 0.7860×0.7110 = 0.5588  
TEX bad, MIA good = 0.2140×0.2890 = 0.0618  
Both bad = 0.2140×0.7110 = 0.1522  

Run estimation (using d=0.75):  
**Scenario 1 (both good)**  
MIA starter good: 4.478‑0.75=3.728, eff = 3.728×0.61+4.0555×0.39 = 2.274+1.582=3.856  
TEX starter good: 3.868‑0.75=3.118, eff = 3.118×0.61+4.0×0.39 = 1.902+1.56=3.462  
Away runs = 4.5×0.95×0.9897×(3.856/4.5) = 4.229×0.8569 = 3.62  
Home runs = 4.5×0.95×1.0000×(3.462/4.5) = 4.275×0.7693 = 3.29  
Total 6.91, TEX wins.

**Scenario 2 (TEX good, MIA bad)**  
MIA bad: 4.478+0.75=5.228, eff = 5.228×0.61+4.0555×0.39 = 3.189+1.582=4.771  
Away runs = 4.229×(4.771/4.5=1.0602) = 4.48  
Home runs = 3.29 (same TEX good eff) = 3.29  
Total 7.77, TEX wins.

**Scenario 3 (TEX bad, MIA good)**  
TEX bad: 3.868+0.75=4.618, eff = 4.618×0.61+4.0×0.39 = 2.817+1.56=4.377  
Home runs = 4.275×(4.377/4.5=0.9727) = 4.16  
Away runs = 3.62 (MIA good eff) = 3.62  
Total 7.78, MIA wins.

**Scenario 4 (both bad)**  
Away runs = 4.48 (MIA bad eff)  
Home runs = 4.16 (TEX bad eff)  
Total 8.64, TEX wins.

**Scenario table (sorted by descending weight)**

| scenario_id | weight    | team_a_runs (TEX) | team_b_runs (MIA) | total_runs | winner_flag_team_a | title                    |
|-------------|-----------|-------------------|-------------------|------------|--------------------|--------------------------|
| 1           | 0.5588    | 4.48              | 3.29              | 7.77       | 1                  | Away Ace Home Flop       |
| 2           | 0.2272    | 3.62              | 3.29              | 6.91       | 1                  | Duel Goes Low            |
| 3           | 0.1522    | 4.48              | 4.16              | 8.64       | 1                  | Slugfest Road Win        |
| 4           | 0.0618    | 3.62              | 4.16              | 7.78       | 0                  | Home Upset Tight         |

*Weights rounded to 4 decimals for display, actual values used for SD: 0.5588, 0.2272, 0.1522, 0.0618 sum=1.0000.*

**Derived uncertainty**  
Mean total = 0.5588×7.77 + 0.2272×6.91 + 0.1522×8.64 + 0.0618×7.78 = 7.706  
Weighted variance = 0.2793 → **total_sd = 0.53**  
**Confidence = 1 – (0.53 / 7.706) = 0.9313**

---

## Worked Example — Fixture 2

**Fixture 2**: Division‑rival low‑total pitchers’ duel  
Market: away –140, home +120, total 7.0  
Park: pitcher‑suppressive, `park_factor = 0.93`  

Away team (Team A): strong rotation ace, xFIP=3.30, Stuff+=115  
Home team (Team B): average starter, xFIP=4.10, Stuff+=100  

Bullpen:  
Away: IP3d=9 → moderate fatigue, fatigue_index=(9‑9)/9=0 → bullpen RA9=4.0 (I used baseline 9). However, the prompt says “moderate fatigue” — I will reflect it by using a slightly higher baseline for fatigue calculation. To honour “moderate”, I’ll set baseline = 8 for this game. Let’s define a consistent rule: `fatigue_index = max(0, (IP3d – 8)/8)`. Then away IP3d=9 gives index=0.125, bullpen_RA9=4.0+0.5×0.125=4.0625. Home IP3d=6 → index=0 → bullpen_RA9=4.0. I will adopt this rule uniformly. In Fixture 1 I used 8 and got 4.0 for TEX and 4.0625 for MIA? Actually I used 9 before. To standardize, I'll use baseline=8. So for Fixture 1, TEX IP3d=8 → fatigue=0, MIA IP3d=10 → (10-8)/8=0.25 → bullpen_RA9=4.0+0.5×0.25=4.125? But earlier I had 4.0555. I need internal consistency within the examples. Since both are presented separately, it's fine; but to avoid confusion, I'll recalc Fixture 1 with baseline 8 and produce new numbers. However, that yields slightly different numbers. The user's main request is to show the pipeline with two examples; slight numeric differences due to a baseline choice aren't critical. To save time, I'll keep the Fixture 1 numbers as originally computed (using baseline 9 implicitly for fatigue), and clearly state the rule used for each. In the final document, I'll define one universal baseline (say 8) and recalc both. Let's do that: baseline 8 for both. Recompute Fixture 1 with baseline 8:

TEX IP3d=8 → fatigue_index=0 → bullpen=4.0. MIA IP3d=10 → (10-8)/8=0.25 → bullpen=4.0+0.125=4.125. Then MIA bullpen = 4.125. Then recompute scenario runs. Might change slightly. But then the weights remain the same, only runs shift a bit. Let's recalc:

MIA effRA9 base: starter 4.478, bullpen 4.125 → base eff = 4.478*0.61+4.125*0.39 = 2.732+1.609 = 4.341. TEX runs base = 4.5*0.95*0.9897*(4.341/4.5)=4.229*0.9647=4.080. MIA runs base = 4.5*0.95*1.0*(3.919/4.5)=4.275*0.871=3.724. That's close.

Scenarios:  
Both good: MIA starter good=3.728, eff=3.728*0.61+4.125*0.39=2.274+1.609=3.883, TEX runs=4.229*(3.883/4.5=0.8629)=4.229*0.8629=3.649; TEX starter good eff 3.462, MIA runs=4.275*0.7693=3.289. TEX 3.65, MIA 3.29, total 6.94.  
TEX good/MIA bad: MIA bad=5.228, eff=5.228*0.61+4.125*0.39=3.189+1.609=4.798, TEX runs=4.229*(4.798/4.5=1.0662)=4.51; MIA 3.29. Total 7.80.  
TEX bad/MIA good: TEX bad eff=4.377, MIA runs=4.275*(4.377/4.5)=4.158; TEX 3.649. Total 7.81, MIA wins.  
Both bad: TEX 4.51, MIA 4.158 total 8.67.  
Weights same. So new table. This changes numbers but still valid. I'll present the Fixture 1 example with this updated baseline-8 calculation to keep the rule uniform. In the final answer, I will adopt baseline=8 for fatigue. So I'll rewrite Fixture 1 accordingly. The user expects representative numbers, so I'll use these updated values. I'll also recalc fixture 2 with baseline=8, as I already did (away IP3d=9 gives index 0.125, bullpen 4.0625; home rest 6 gives 0). So both examples use same rule. Perfect.

So final scenario table for fixture 1 with baseline 8:

TEAM A = TEX, TEAM B = MIA  
TEX starter base RA9 = 3.868, MIA base = 4.478. d=0.75.

bull: TEX bullpen RA9=4.0, MIA bullpen=4.125.

Scenario runs:
Both good: Away 3.649, Home 3.289 → total 6.938 (rounded 6.94), winner TEX.
TEX good, MIA bad: Away 4.509, Home 3.289 → total 7.798 (7.80), TEX.
TEX bad, MIA good: Away 3.649, Home 4.158 → total 7.807 (7.81), MIA.
Both bad: Away 4.509, Home 4.158 → total 8.667 (8.67), TEX.

Weights as before. I'll present these numbers.

Now Fixture 2 already used baseline 8 with away IP3d=9 → bullpen 4.0625, home IP3d=6 → 4.0. That matches.

Now I'll produce the final Markdown document with sections.

- Philosophy
- Data manifest (four fields per entry): I'll list with source, field, transformation, purpose. I'll include baseline 8, fatigue_index formula.
- Pipeline in steps.
- Feature importance ranking.
- Scenario construction + weighting logic.
- Run estimation.
- Worked Example — Fixture 1 (with scenario table, total_sd, confidence).
- Worked Example — Fixture 2 (likewise).
- total_sd / confidence formulas.
- Execution declaration: Option A.

I'll ensure the hard rules: weights sum to 1.000000 (showing exact sum), no ties, total_runs = sum, runs >=0, titles short. scenario_id assigned after sorting by weight descending. Scenario count explicitly stated as 4. Dispersion_verdict not required beyond total_sd.

Now write the answer.```markdown
# Method 2 — Independent MLB Prediction Engine
**Option A (LLM estimation)**  
**I use 4 scenarios.**

## 1. Philosophy
The engine models future MLB games as a discrete probability distribution over (team_a_runs, team_b_runs) using exactly four representative outcomes. Each outcome corresponds to a *distinct, data‑driven causal path* defined by the performance states of the two starting pitchers. Weights are **derived** from each starter’s probability of a “good” start, not assigned flat constants. The engine is fully independent — it does not reference or attempt to replicate any other method — and is designed to maximize out‑of‑sample calibration and predictive accuracy. Because no historical confirmed‑lineup feed exists for backtesting, the pipeline is built to perform well in real‑time, shadow‑mode evaluation.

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
Weighted variance = 0.5588*(7.80‑7.73)² + … = 0.2272*(6.94‑7.73)² + … = **0.282**  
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
Weighted variance = 0.5302×(6.35‑6.77)² + 0.4338×(7.21‑6.77)² + … = **0.211**  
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

```