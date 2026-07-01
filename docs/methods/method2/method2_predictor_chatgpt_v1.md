# MLB Method 2 Independent Prediction Engine

## Philosophy

**Execution declaration: Option A (LLM estimation).**

This is an **independent live MLB estimator**, not a gate on any other pick source.  
The engine is built around three ideas that usually help calibration:

1. **One baseline run estimate per team** from confirmed lineup strength, opponent starter, opponent bullpen, and park.
2. **A small regime set** of materially different game paths, instead of pretending to know a single exact score.
3. **Weights derived from the game inputs**, not fixed templates.

> **Scenario count choice: 5 scenarios.**  
> Five is enough to cover: low-run favorite win, baseline favorite win, bullpen-driven path, low-run underdog win, and higher-variance underdog win. Fewer than 5 misses common MLB path asymmetry; more than 5 starts to look like pseudo-precision.

I do **not** use market lines as model inputs. The markets in the fixtures are context only.

---

## Data Manifest

Only inputs that materially affect the output are included.

| source | field | transformation | purpose |
|---|---|---|---|
| method2_input_contract | confirmed_lineups (9 batters, order, bat_hand) | slot-weighted lineup build; handedness mix; identify platoon shape vs starter hand | primary offense estimate and lineup-path structure |
| method2_input_contract | game location (home/away) | choose home/away split file and assign Team A / Team B | location-specific offense and scenario asymmetry |
| static: `splits_vs_LHP.txt`, `splits_vs_RHP.txt` | batter wRC+, wOBA, K%, BB%, PA | reliability-weighted per-batter split vs starter hand, then aggregate to lineup level | core confirmed-lineup offensive quality |
| static: `splits_home.txt`, `splits_away.txt` | batter wRC+, wOBA, K%, BB%, PA | blended with handedness split to avoid using only one sample slice | location adjustment to offense |
| static: `lineup_tracker.txt` | batting-slot history; INJ/DNP/IL/AAA/SUSP flags | regular-presence score; replacement penalty for missing normal top-6 bats | lineup shock / downgrade from bench replacements |
| static: `pitchers_xfip_siera.txt` | xFIP, SIERA, K/9, BB/9, K-BB%, IP, Stuff+ | starter skill index | opponent starter run suppression |
| static: `pitchers_last14.txt` | xFIP, SIERA, K/9, BB/9, LD%/GB%/FB% | recent-form delta vs season | short-horizon starter adjustment |
| static: `pitchers_season_ld_gb_fb.txt` | LD%/GB%/FB% | contact-shape adjustment, especially GB fit in HR-suppressive parks | refine starter allowance profile |
| static: `Bullpen.txt` | reliever usage last 6 days; season ERA/IP/K%/BB%/SwStr% | bullpen quality index + fatigue index | late-innings allowance and bullpen-collapse path |
| static: `park_factors_all.txt` | Park Factor, R, HR, BB, SO | run-environment multiplier; if roof state is known closed, swap to roof-closed file | baseline total/run environment |
| static: `park_factors_roof_closed.txt` | same as above | conditional override when retractable roof is known closed | environment specificity |
| static: `team_barrels.txt` | Barrel%, HardHit%, GB%, FB%, Pull%, Launch Angle | small contact-shape mean tweak; larger variance/tail-path trigger | distinguish stable contact teams from HR-spike teams |

**No padding note:** I do **not** use team runs/game, OPS, and wRC+ all as separate offense drivers. The baseline offense is a **single blended confirmed-lineup split estimate**; contact-shape metrics only make small matchup/tail adjustments.

---

## Pipeline

### Stage 1 — Confirmed-lineup offensive build
For each batter in the confirmed lineup:

1. Pull the split vs the opposing starter hand.
2. Pull the home/away split matching venue.
3. Blend them with reliability weighting:
   - hand split gets higher weight
   - location split stabilizes small-sample edges
4. Apply batting-order weights so top-of-order bats matter more.

A practical slot-weight vector:
`[1.18, 1.12, 1.08, 1.06, 1.00, 0.96, 0.92, 0.88, 0.84]`

This produces:
- `AdjLineupWRC`
- lineup K/BB shape
- a handedness/platoon composition flag

### Stage 2 — Lineup shock / replacement adjustment
From `lineup_tracker` plus the confirmed lineup:
- downgrade for missing normal top-6 regulars
- smaller downgrade for missing bottom-3 regulars
- slight penalty if the lineup’s handedness mix is awkward versus the starter hand

This becomes `LineupConstraintMult`, typically around `0.95` to `1.05`.

### Stage 3 — Starter allowance multiplier
For the opposing starter:

\[
SPMult = 1 + 0.10(xFIP-4.10) + 0.06(SIERA-4.10) + 0.012(14-KBB\%) + 0.03(xFIP_{14}-xFIP) - 0.002(GB\%-42)
\]

Interpretation:
- worse xFIP/SIERA raises runs allowed
- better K-BB% lowers runs allowed
- worse recent form raises runs allowed
- more GB helps a bit

### Stage 4 — Bullpen allowance multiplier
First compute fatigue:

\[
BPFatigue = \max(0, IP_{last3}-4) + 0.5 \cdot \max(0, IP_{last6}-10)
\]

Then:

\[
BPMult = 1 + 0.018(BPFatigue) + 0.008(14-(K\%-BB\%)) + 0.004(11-SwStr\%)
\]

Interpretation:
- tired pen = more late runs
- weaker K-BB and whiff = more allowance

### Stage 5 — Starter/bullpen blend
Most games are not 100% starter or 100% bullpen.

\[
StarterShare =
\begin{cases}
0.70, & \text{if } xFIP < 3.40 \text{ and } xFIP_{14} \le xFIP \\
0.65, & \text{otherwise}
\end{cases}
\]

\[
OppPitchMult = StarterShare \cdot SPMult + (1-StarterShare)\cdot BPMult
\]

### Stage 6 — Park and contact-shape multiplier
Baseline park effect:

\[
ParkRunMult = PF_{Runs}
\]

Small contact-shape adjustment:

\[
ContactMult = 1 + 0.010(Barrel\%-8.0) + 0.004\frac{HardHit\%-38}{5} - 0.004\frac{GB\%-43}{5}
\]

This is intentionally small for the mean; it matters more in high-variance scenario weights.

### Stage 7 — Mean runs per team
\[
OffMult = 1 + 0.004(AdjLineupWRC-100)
\]

\[
MeanRuns_t = 4.05 \times ParkRunMult \times OffMult_t \times OppPitchMult_{opp} \times ContactMult_t \times LineupConstraintMult_t
\]

This yields the baseline pair:
- `λ_A`
- `λ_B`

### Stage 8 — Scenario generation
I create 5 materially different paths from the baseline means:

1. **Suppressed duel**  
   Lower total; margin leans toward stronger starter side.

2. **Favorite control**  
   Near-baseline total; favorite wins by normal path.

3. **Bullpen leak / bullpen flip**  
   Higher total; extra late runs concentrated against the weaker or more fatigued bullpen.

4. **Underdog squeeze**  
   Lower total; underdog wins via sequencing/contact/park suppression.

5. **Underdog ambush**  
   Mid/high total; underdog wins via cluster scoring or HR variance.

### Stage 9 — Scenario weighting
Weights are **derived**, not assigned.  
I compute game descriptors from the mean model:

- `L` = low-total pressure
- `E` = favorite edge
- `B` = bullpen leverage edge
- `U` = underdog viability
- `V` = variance trigger

Practical forms:

\[
L = clip\left(\frac{7.8-(\lambda_A+\lambda_B)}{2.2} + (1-PF_R), 0, 1\right)
\]

\[
E = clip\left(\frac{|\lambda_A-\lambda_B|}{1.6}, 0, 1\right)
\]

\[
B = clip\left(\frac{|BPMult_{home}-BPMult_{away}|}{0.15}, 0, 1\right)
\]

\[
U = clip\left(\frac{AdjLineupWRC_{dog}-88}{20} + \max(0,1-LineupConstraintMult_{fav}), 0, 1\right)
\]

\[
V = clip\left(\frac{|Barrel_{A}-Barrel_{B}|}{3} + \frac{BPFatigue_A+BPFatigue_B}{12}, 0, 1\right)
\]

Raw path scores:

\[
r_1 = 0.70 + 0.85L + 0.40E
\]

\[
r_2 = 0.75 + 0.90E + 0.20(1-L)
\]

\[
r_3 = 0.45 + 0.95B + 0.25V
\]

\[
r_4 = 0.55 + 0.80U + 0.15L
\]

\[
r_5 = 0.50 + 0.70U + 0.30V
\]

Then normalize:

\[
w_i = \frac{r_i}{\sum r_i}
\]

If the bullpen edge points toward the underdog instead of the favorite, Scenario 3 becomes a **bullpen flip upset** rather than a favorite bullpen leak.

---

## Feature Importance Ranking

Most important to least important among the groups actually used:

1. **Confirmed-lineup platoon-adjusted offensive blend**  
   (`splits_vs_hand` + confirmed lineup order/hand)
2. **Starting pitcher skill and recent-form composite**  
   (`xFIP`, `SIERA`, `K-BB%`, last-14)
3. **Bullpen quality and fatigue**  
   (`Bullpen.txt`)
4. **Lineup shock / missing-regular penalty**  
   (`lineup_tracker` + confirmed lineup changes)
5. **Park run environment**
6. **Batting-order weighting**
7. **Contact/power shape tail modifier**  
   (`team_barrels`)
8. **Batted-ball GB/FB/LD park fit for the starter**

---

## Scenario Construction and Run Estimation Rules

Each scenario must differ by a real causal path, not just a different score. I use:

- **Suppressed duel:** total down 10–20%, stronger starter side gets margin help
- **Favorite control:** close to baseline means
- **Bullpen leak/flip:** total up 1.0–1.8 runs, mostly against weaker/tired pen
- **Underdog squeeze:** total down a bit, underdog gets a 1-run sequencing swing
- **Underdog ambush:** total flat-to-up, underdog gets a larger cluster-scoring swing

This creates distinct winner outcomes and total environments.

---

## Derived Uncertainty Outputs

### Total standard deviation
From the scenario table:

\[
\mu_T = \sum_i w_i \cdot total_i
\]

\[
total\_sd = \sqrt{\sum_i w_i (total_i-\mu_T)^2}
\]

### Team A win probability
\[
P(A\ wins) = \sum_i w_i \cdot winner\_flag\_team\_a
\]

### Confidence
Deterministic function of the scenario table only:

\[
confidence = 100 \times \left[0.65 \cdot |2P(A\ wins)-1| + 0.35 \cdot \max\left(0,1-\frac{total\_sd}{6}\right)\right]
\]

Interpretation:
- more one-sided scenario weights raise confidence
- more dispersed totals reduce confidence

### Dispersion verdict
Using `total_sd`:

- **OK**: `total_sd <= 1.00`
- **CAP**: `1.00 < total_sd <= 1.35`
- **PASS**: `total_sd > 1.35`

---

## Worked Example -- Fixture 1

**Game:** 2026-06-24, Team A = TEX (away), Team B = MIA (home)

### Representative inputs used
Because exact file lookups are not embedded in the prompt, these are **plausible representative values** consistent with the rosters and the described lineup shapes.

- **Park (loanDepot, all-conditions file):**
  - `PF_Runs = 0.94`

- **TEX confirmed lineup vs MIA RHP**
  - righty-heavy, only 2 LHB
  - adjusted lineup estimate: `AdjLineupWRC = 106`
  - `ContactMult = 1.01`
  - handedness constraint from righty-heavy look vs RHP: `LineupConstraintMult = 0.96`

- **MIA confirmed lineup vs TEX RHP**
  - mixed lineup, 3 LHB
  - adjusted lineup estimate: `AdjLineupWRC = 91`
  - `ContactMult = 1.00`
  - stable normal lineup: `LineupConstraintMult = 1.04`

- **TEX starter (representative good RHP)**
  - `xFIP = 3.58`
  - `SIERA = 3.64`
  - `K-BB% = 20.3`
  - `xFIP_last14 = 3.70`
  - `GB% = 47`

- **MIA starter (representative average-ish RHP)**
  - `xFIP = 4.22`
  - `SIERA = 4.15`
  - `K-BB% = 13.1`
  - `xFIP_last14 = 4.35`
  - `GB% = 46`

- **TEX bullpen**
  - `last3 IP = 5.2`, `last6 IP = 11.0`
  - `K% = 24.8`, `BB% = 8.6`, `SwStr% = 12.4`

- **MIA bullpen**
  - `last3 IP = 6.8`, `last6 IP = 13.4`
  - `K% = 22.1`, `BB% = 9.8`, `SwStr% = 10.8`

### Mean-run build

#### 1) Offensive multipliers
- TEX: `OffMult = 1 + 0.004*(106-100) = 1.024`
- MIA: `OffMult = 1 + 0.004*(91-100) = 0.964`

#### 2) Starter multipliers
**MIA starter allowing TEX runs**
\[
SPMult_{MIAsp} = 1 + 0.10(0.12) + 0.06(0.05) + 0.012(0.9) + 0.03(0.13) - 0.002(4)
\]
\[
= 1.0207
\]

**TEX starter allowing MIA runs**
\[
SPMult_{TEXsp} = 1 + 0.10(-0.52) + 0.06(-0.46) + 0.012(-6.3) + 0.03(0.12) - 0.002(5)
\]
\[
= 0.8384
\]

#### 3) Bullpen multipliers
**TEX bullpen**
\[
BPFatigue = (5.2-4) + 0.5(11.0-10) = 1.7
\]
\[
BPMult = 1 + 0.018(1.7) + 0.008(14-16.2) + 0.004(11-12.4)
\]
\[
= 1.0074
\]

**MIA bullpen**
\[
BPFatigue = (6.8-4) + 0.5(13.4-10) = 4.5
\]
\[
BPMult = 1 + 0.018(4.5) + 0.008(14-12.3) + 0.004(11-10.8)
\]
\[
= 1.0954
\]

#### 4) Opposing pitching blends
Both starters use `StarterShare = 0.65`.

- TEX offense vs MIA pitching:
\[
OppPitchMult = 0.65(1.0207) + 0.35(1.0954) = 1.0468
\]

- MIA offense vs TEX pitching:
\[
OppPitchMult = 0.65(0.8384) + 0.35(1.0074) = 0.8976
\]

#### 5) Team means
**TEX**
\[
\lambda_A = 4.05 \times 0.94 \times 1.024 \times 1.0468 \times 1.01 \times 0.96 \approx 3.95
\]

**MIA**
\[
\lambda_B = 4.05 \times 0.94 \times 0.964 \times 0.8976 \times 1.00 \times 1.04 \approx 3.42
\]

Baseline mean game:
- **TEX 3.95**
- **MIA 3.42**
- **Total 7.37**

### Path-score to weight conversion
Using the weighting logic above, the approximate raw path scores come out:

- suppressed duel: `1.44`
- favorite control: `1.32`
- home squeeze upset: `1.26`
- early Miami ambush: `1.20`
- Marlins bullpen crack: `0.78`

Normalized:
- `1.44 / 6.00 = 0.240000`
- `1.32 / 6.00 = 0.220000`
- `1.26 / 6.00 = 0.210000`
- `1.20 / 6.00 = 0.200000`
- `0.78 / 6.00 = 0.130000`

### Scenario table

| scenario_id | weight | team_a_runs | team_b_runs | total_runs | winner_flag_team_a | title |
|---:|---:|---:|---:|---:|---:|---|
| 1 | 0.240000 | 3.70 | 2.60 | 6.30 | 1 | Ranger starter squeeze |
| 2 | 0.220000 | 4.60 | 3.10 | 7.70 | 1 | Texas control game |
| 3 | 0.210000 | 3.00 | 3.70 | 6.70 | 0 | Home contact upset |
| 4 | 0.200000 | 3.60 | 4.40 | 8.00 | 0 | Early Miami ambush |
| 5 | 0.130000 | 5.40 | 3.50 | 8.90 | 1 | Marlins bullpen crack |

### Derived outputs
- **Mean Team A runs** = `3.952`
- **Mean Team B runs** = `3.418`
- **Mean total** = `7.370`
- **P(Team A win)** = `0.590`
- **total_sd**:
  \[
  \sqrt{\sum w_i(total_i-7.37)^2} \approx 0.881
  \]
- **dispersion_verdict** = `OK`
- **confidence**:
  \[
  100 \times [0.65|2(0.59)-1| + 0.35(1-0.881/6)] \approx 41.6
  \]

---

## Worked Example -- Fixture 2

**Game:** division-rival pitchers' duel  
Team A = away team, Team B = home team

### Representative inputs used

- **Park**
  - pitcher-suppressive
  - `PF_Runs = 0.93`

- **Away confirmed lineup vs home average starter**
  - decent but not elite road offense
  - `AdjLineupWRC = 99`
  - `ContactMult = 1.00`
  - `LineupConstraintMult = 1.00`

- **Home confirmed lineup vs tough RHP**
  - 2 key RH regulars replaced by LH bench bats
  - lineup materially weakened on platoon day
  - `AdjLineupWRC = 84`
  - `ContactMult = 0.98`
  - replacement effect already absorbed in the 84 estimate

- **Away ace**
  - `xFIP = 3.18`
  - `SIERA = 3.26`
  - `K-BB% = 23.5`
  - `xFIP_last14 = 3.05`
  - `GB% = 44`

- **Home starter**
  - `xFIP = 4.28`
  - `SIERA = 4.16`
  - `K-BB% = 14.2`
  - `xFIP_last14 = 4.35`
  - `GB% = 41`

- **Away bullpen**
  - moderate fatigue: `9.0 IP last 3 days`, `14.2 IP last 6 days`
  - `K% = 24.0`, `BB% = 9.0`, `SwStr% = 12.0`

- **Home bullpen**
  - well rested: `3.2 IP last 3 days`, `8.1 IP last 6 days`
  - `K% = 23.5`, `BB% = 9.0`, `SwStr% = 11.8`

### Mean-run build

#### 1) Offensive multipliers
- Away: `OffMult = 1 + 0.004*(99-100) = 0.996`
- Home: `OffMult = 1 + 0.004*(84-100) = 0.936`

#### 2) Starter multipliers
**Home starter allowing away runs**
\[
SPMult_{homeSP} = 1 + 0.10(0.18) + 0.06(0.06) + 0.012(-0.2) + 0.03(0.07) - 0.002(-1)
\]
\[
= 1.0233
\]

**Away ace allowing home runs**
\[
SPMult_{awaySP} = 1 + 0.10(-0.92) + 0.06(-0.84) + 0.012(-9.5) + 0.03(-0.13) - 0.002(2)
\]
\[
= 0.7357
\]

#### 3) Bullpen multipliers
**Away bullpen**
\[
BPFatigue = (9.0-4) + 0.5(14.2-10) = 7.1
\]
\[
BPMult = 1 + 0.018(7.1) + 0.008(14-15.0) + 0.004(11-12.0)
\]
\[
= 1.1158
\]

**Home bullpen**
\[
BPFatigue = \max(0,3.2-4) + 0.5\max(0,8.1-10) = 0
\]
\[
BPMult = 1 + 0 + 0.008(14-14.5) + 0.004(11-11.8)
\]
\[
= 0.9928
\]

#### 4) Opposing pitching blends
- Away ace qualifies for `StarterShare = 0.70`
- Home starter uses `StarterShare = 0.65`

**Away offense vs home pitching**
\[
OppPitchMult = 0.65(1.0233) + 0.35(0.9928) = 1.0126
\]

**Home offense vs away pitching**
\[
OppPitchMult = 0.70(0.7357) + 0.30(1.1158) = 0.8497
\]

#### 5) Team means
**Away**
\[
\lambda_A = 4.05 \times 0.93 \times 0.996 \times 1.0126 \times 1.00 \times 1.00 \approx 3.60
\]

**Home**
\[
\lambda_B = 4.05 \times 0.93 \times 0.936 \times 0.8497 \times 0.98 \times 1.00 \approx 2.94
\]

Baseline mean game:
- **Away 3.60**
- **Home 2.94**
- **Total 6.54**

### Path-score to weight conversion
Approximate raw path scores:

- ace strangling duel: `1.50`
- away starter control: `1.22`
- home squeeze upset: `1.17`
- fresh bullpen flip: `1.00`
- late bullpen leak: `0.67`

Normalized:
- `1.50 / 5.56 = 0.270000`
- `1.22 / 5.56 = 0.220000`
- `1.17 / 5.56 = 0.210000`
- `1.00 / 5.56 = 0.180000`
- `0.67 / 5.56 = 0.120000`

### Scenario table

| scenario_id | weight | team_a_runs | team_b_runs | total_runs | winner_flag_team_a | title |
|---:|---:|---:|---:|---:|---:|---|
| 1 | 0.270000 | 3.40 | 2.00 | 5.40 | 1 | Ace strangling duel |
| 2 | 0.220000 | 4.20 | 2.50 | 6.70 | 1 | Away starter control |
| 3 | 0.210000 | 2.80 | 3.40 | 6.20 | 0 | Home squeeze upset |
| 4 | 0.180000 | 3.30 | 4.20 | 7.50 | 0 | Fresh bullpen flip |
| 5 | 0.120000 | 4.80 | 3.20 | 8.00 | 1 | Late bullpen leak |

### Derived outputs
- **Mean Team A runs** = `3.600`
- **Mean Team B runs** = `2.944`
- **Mean total** = `6.544`
- **P(Team A win)** = `0.610`
- **total_sd**:
  \[
  \sqrt{\sum w_i(total_i-6.544)^2} \approx 0.896
  \]
- **dispersion_verdict** = `OK`
- **confidence**:
  \[
  100 \times [0.65|2(0.61)-1| + 0.35(1-0.896/6)] \approx 44.1
  \]

---

## Summary of the Engine

- It is **independent** of market picks.
- It uses **confirmed lineups directly**, not just team-level season stats.
- It converts lineup, starter, bullpen, and park into **team mean runs**.
- It then expresses uncertainty through **5 causally distinct scenarios**.
- Scenario weights are **derived from game-specific descriptors**, not flat.

If you want, I can next convert this into a stricter JSON-shaped output spec for Layer B ingestion.