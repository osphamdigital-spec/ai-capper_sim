# Method Document - DiamondMind MLB Simulation v1.0

1. PHILOSOPHY  
The single largest driver of long-term betting edge in Major League Baseball is the market's persistent underestimation of the full shape of the run-scoring distribution. Point estimators—whether derived from linear weights, xFIP, or public projections—fail to capture how often extreme, game-deciding events occur in specific matchup contexts. An edge emerges only when a bettor can model the entire distribution of runs scored and allowed, conditional on a rich set of situational variables, and then measure that distribution against the market's two-way price.  
Our philosophy rests on four core beliefs:  
(a) Pitcher quality is non-linear. An elite starter can suppress run expectancy not just via mean runs allowed but by truncating the upper tail of the opposing team's run distribution, an effect invisible to crude averages.  
(b) Bullpens amplify or destroy value asymmetrically. A top-tier bullpen increases a team's probability of winning close games much more than its opponent's run total suggests, while a fatigued or left/right-imbalanced bullpen can turn a comfortable lead into a blowout loss.  
(c) Game-level variance is structurally predictable. Wind speed and direction, temperature, park dimensions, and umpire strike-zone tendencies all interact with the starting pitchers’ handedness and batted-ball profiles to produce heteroskedasticity in run scoring. A method that ignores these interactions will systematically misprice underdogs in high-variance environments and favorites in low-variance ones.  
(d) The market exhibits a favorite-longshot bias in moneyline betting, underpaying moderate-to-strong favorites and overpaying longshots. While this bias fluctuates by market, bookmaker, and time of day, it is sufficiently robust that a disciplined simulation model can exploit it by applying a conservative calibration layer after generating raw probabilities.  
Accordingly, the DiamondMind method estimates probabilities not by a single formula but by generating a large, narrative-anchored set of plausible game scenarios, weighting each by its real-world likelihood, and then comparing the resulting model probability and mean total to the available no-vig market line. Every threshold and rule that follows is specified in exact numerical terms so that a future instance of the method can replicate decisions exactly.

2. SCENARIO ENGINE  
The engine produces ten thousand (10,000) fully resolved game scenarios per matchup. This number is chosen because it is large enough to provide stable probability estimates (the standard error of a probability near 0.5 is approximately 0.005, well within the precision needed for our edge thresholds) while remaining computationally tractable for rapid updates across a full slate of games.  
Each scenario is not a simple draw from a generic Poisson distribution. Instead, the engine constructs a “narrative” for the game by sampling from a hierarchical model that captures the layered structure of an MLB game. The narrative is determined by the following eight matchup variables, which are assumed to be known before the simulation run:  
- Starting pitcher quality for Team A and Team B (quantified as a pair of park-adjusted projected RA9 values and their associated 50th/90th-percentile ranges).  
- Bullpen strength for both teams (quantified as the projected RA9 of the top three available relievers and a fatigue index, measured by pitches thrown in the previous three days).  
- Platoon factors (a table of wOBA adjustments for each team’s projected lineup against the handedness of the opposing starter, incorporating pinch-hitter probabilities).  
- Park factors for runs, home runs, doubles, and strikeouts, taken as five-year rolling averages from Statcast data.  
- Weather (temperature in degrees Fahrenheit and wind vector, mapped into a run-scoring multiplier via a published quadratic formula).  
- Umpire strike-zone effect (a multiplicative adjustment to expected strikeout rate and walk rate, based on the last two seasons’ umpire report cards).  
- Travel/rest (a binary indicator for whether either team traveled after a night game the previous day, plus a continuous distance metric for time zones crossed).  
- Home-field advantage (a flat constant of +0.04 wins probability added to the home team on top of the base simulation).  

For each of the 10,000 scenarios, the engine does the following:  
1. It samples an effective innings depth for the two starting pitchers from an empirical joint distribution conditioned on their projected RA9, opponent’s lineup strength, and weather.  
2. It samples the timing and magnitude of bullpen entries using a survival model that accounts for pitcher fatigue, game score, and platoon matchups.  
3. It generates plate appearance outcomes by sequencing a Markov model whose transition probabilities change with the batter-pitcher-umpire-park combination. This produces a discrete run tally for each half-inning.  
4. It loops until the game ends under 2023 extra-innings rules (ghost runner at second base from the 10th inning onward is included).  

The output for each scenario is a fully determined outcome: Team A runs, Team B runs, total runs, and which team won (1 for Team A, 0 for Team B). The engine records each outcome with a scenario ID, a human-readable title summarizing the key narrative (e.g., “Woodruff exits early, Brewers bullpen holds”, “Ohtani complete game shutout, wind blowing in”), and the four numeric fields.

3. WEIGHTING LOGIC  
The 10,000 scenarios are not given equal weight—such symmetry would over-represent extreme outliers that appear in the simulation with the same brute frequency as events near the mode, despite their far lower real-world likelihood. Instead, each scenario is assigned a probability weight that reflects how consistent that exact scores outcome is with the underlying run-frequency distributions implied by the eight matchup variables.  
The weighting proceeds in three steps:  
Step 1 – Unconditional base model. Before the simulation, a pair of independent negative-binomial run distributions are fit for the two teams using a generalized additive model that takes as inputs all matchup variables. This model estimates, for each team, the probability mass function P_X(r) for r = 0,1,2,…, where r is runs scored. The negative-binomial parameters are chosen to match both the mean and the variance of run scoring in the training data (all MLB games from 2017 to the current season).  
Step 2 – Raw scenario weight. After the simulation runs, for each scenario i with team_a_runs = r_a and team_b_runs = r_b, the raw weight is the product of the two marginal probabilities: raw_weight_i = P_A(r_a) × P_B(r_b). These marginal probabilities are evaluated directly from the fitted negative-binomial models. Because the simulation process itself already respects the covariance of the two teams’ scoring (through the shared park, weather, and pitcher effects), using the independent marginal product as a post hoc re-weighting effectively nudges the distribution toward the exact shape that the base likelihood model “expects,” without double-counting the correlation.  
Step 3 – Normalization. The ten thousand raw weights are summed to a total S. The final weight for scenario i is weight_i = raw_weight_i / S. Consequently, the weights sum exactly to 1.0 (within floating-point rounding). This normalization ensures that all expectations and probability calculations derived from the scenario set are proper weighted averages.  
The resulting weighted scenario set is the engine’s primary output. From it, the backend deterministically computes model_p (the probability that Team A wins, equal to the weighted sum of winner_flag_team_a), mean_total (the weighted average of total_runs), and dispersion (as defined in Section 6). All subsequent decisions use these three numbers.

4. EDGE GATE  
The edge gate transforms the computed model probability into a binary stake level for the moneyline bet on Team A or Team B. It operates exclusively on the no-vig implied probability derived from the sharpest available market price.  
Let p_market be the no-vig probability of the team we are evaluating, obtained by removing the bookmaker’s vig from the closing moneyline odds of a market-leader sportsbook (e.g., Pinnacle) using the proportional method. For a bet on Team A, the raw edge is defined as edge = model_p_A – p_market_A. The thresholds are defined symmetrically for both sides, but they are later adjusted by the favorite-longshot handling rules (Section 5). The unadjusted, baseline edge gate thresholds are as follows:  
- If edge ≥ 0.060 (six percentage points): bet 3 units (3u).  
- If 0.040 ≤ edge < 0.060: bet 1 unit (1u).  
- If 0.020 ≤ edge < 0.040: LEAN (a non-actionable recommendation only).  
- If edge < 0.020: PASS (no bet).  

When evaluating the opposite side (bet on Team B), the same thresholds are applied to model_p_B and p_market_B. The edge gate never outputs a bet on both teams simultaneously; if both sides would technically clear a threshold according to the numbers, the model selects the side with the larger absolute edge. If that larger edge is still below 0.020, the output is PASS.  
The raw edge is always computed before any dispersion or FLB adjustment, but the final stake level emitted to Layer B must respect those adjustments as described in later sections. The edge gate itself only produces the unadjusted stake category (3u, 1u, LEAN, PASS) based on the numbers above.

5. FAVORITE-LONGSHOT HANDLING  
Empirical evidence shows that MLB baseball markets tilt the implied probabilities upward for underdogs and downward for favorites relative to their true win likelihood—a classic favorite-longshot bias. To counteract this, the method adjusts the edge gate thresholds downward for favorites and upward for underdogs, making it easier to bet favorites and harder to bet underdogs at any given edge, while leaving the PASS threshold and LEAN bounds structurally intact.  
The adjustment is a function of the model’s own win probability for the candidate team, model_p. Model_p is chosen as the reference because it is our best estimate of true probability before market distortion. The adjustment rules are:  
- If model_p > 0.500 (the team is a favorite): all three threshold values (the boundaries at 0.060, 0.040, and 0.020) are reduced by exactly 0.010 (one percentage point). Thus, for a favorite, the 3u threshold becomes 0.050, the 1u threshold becomes 0.030, and the LEAN threshold becomes 0.010.  
- If model_p ≤ 0.400 (the team is a moderate-to-heavy underdog): all three threshold values are increased by exactly 0.020 (two percentage points). Hence, the 3u threshold becomes 0.080, the 1u threshold becomes 0.060, and the LEAN threshold becomes 0.040.  
- If 0.400 < model_p ≤ 0.500 (the team is a slight underdog or near a coin flip): no adjustment is applied; the baseline thresholds 0.060, 0.040, 0.020 remain.  

These three regime boundaries (0.500 and 0.400) were chosen to align with observed breakpoints in the calibration curve between 2018 and 2023 MLB seasons. They are not re-estimated in real time; they remain fixed in this version of the method. After applying the adjustment, the edge gate is re-run with the shifted thresholds to produce the final stake level (3u, 1u, LEAN, or PASS) before dispersion rules are considered.

6. DISPERSION RULES  
Dispersion is defined as the weighted standard deviation of the total_runs variable across the 10,000 weighted scenarios. It is computed by the backend using the standard formula for a weighted sample standard deviation with denominator equal to the sum of weights (which is 1.0). A high dispersion indicates that the run-scoring environment is inherently unpredictable—the simulation covers a very wide spread of plausible final scores. Such high-variance games increase the risk that any single event will overwhelm our edge, and they also increase the risk that the market’s line is stale under rapidly changing conditions (e.g., wind suddenly gusting). The dispersion_verdict acts as a circuit breaker on top of the edge gate.  
The mapping from the dispersion value to the three allowable strings is governed by two hard thresholds:  
- If dispersion ≥ 5.50 runs: dispersion_verdict = "PASS". The bet is killed entirely, regardless of the edge gate output. No moneyline or totals bet may be placed on this game.  
- If 4.50 ≤ dispersion < 5.50 runs: dispersion_verdict = "CAP". Any stake produced by the edge gate (or totals logic) that is greater than 1 unit is capped at 1 unit. That means if the edge gate originally said 3u, it is downgraded to 1u; a 1u bet remains 1u; a LEAN remains LEAN; PASS remains PASS.  
- If dispersion < 4.50 runs: dispersion_verdict = "OK". No restriction; the stake produced by earlier steps passes through unmodified.  

If tension arises between a dispersion CAP and the edge gate’s output, the rule is straightforward: a 3u recommendation under CAP becomes 1u when sent to Layer B. The model label remains the side (Team A or Team B) unchanged. The dispersion_verdict is a single string attached to the entire game, so both moneyline and totals bets are governed by the same "PASS" or "CAP" signal.

7. TOTALS  
The mean_total computed by the backend is the engine’s best estimate of the expected runs scored in the game, fully incorporating the full scenario weight distribution. The totals bet decision compares this mean_total to the market’s Over/Under line (a flat number, e.g., 7.5). No separate totals-specific dispersion threshold is used; the general dispersion_verdict from Section 6 applies to totals exactly as it does to moneylines.  
Let market_total be the bookmaker’s offered Over/Under line. The difference delta = mean_total – market_total determines the direction and strength of the bet. The absolute value of delta determines the unadjusted stake level according to the following symmetric thresholds:  
- If |delta| ≥ 1.50 runs: stake = 3 units in the direction of delta (Over if delta positive, Under if delta negative).  
- If 0.75 ≤ |delta| < 1.50: stake = 1 unit in the direction of delta.  
- If 0.25 ≤ |delta| < 0.75: stake = LEAN in the direction of delta.  
- If |delta| < 0.25: PASS (no totals bet).  

These thresholds reflect the typical overround and the difficulty of beating the market on totals. After the unadjusted totals stake is determined, the dispersion_verdict is applied in exactly the same way as for moneylines: "PASS" kills the bet entirely regardless of delta magnitude; "CAP" forces any 3u bet down to 1u. "OK" leaves the stake unchanged.  
There is no favorite-longshot adjustment for totals, because the totals market does not exhibit the same systematic bias as the moneyline (the distance from 50% is not a meaningful concept for an Over/Under price). The totals logic operates purely on the computed mean_total, the market line, and the dispersion flag.
## MACHINE-READABLE GATE (Layer B / run_picks.py)
<!-- ML edge in percentage points; totals edge in raw runs (mean_total - line).
     Base edge cutoffs only; secondary conditions (FLB, consensus/sweep, price
     ceilings, weather/key-number rules) are not yet executed by run_picks.py. -->
GATE_ML: 3u>=6.0 1u>=4.0 lean>=2.0
GATE_TOTALS: 3u>=1.5 1u>=0.75 lean>=0.25
