# Method Document - QuantEdge MLB Simulation v1.0

**PHILOSOPHY**  
MLB betting edge arises from asymmetric outcome distributions created by starter-bullpen transitions, platoon exploitation, park/umpire run inflation, and travel-induced fatigue. Markets price average outcomes efficiently but underweight tail variance in run scoring when two or more of the above factors interact. The engine therefore generates scenario-level run distributions rather than point estimates, then isolates only those price discrepancies where weighted probability mass exceeds market-implied probability by a material, repeatable margin.

**SCENARIO ENGINE**  
Exactly 2,000 scenarios are generated per game. Each scenario is constructed by sequential sampling of: (a) starter innings and run expectancy conditioned on opposing lineup platoon splits, (b) bullpen segment run expectancy drawn from recent 30-day usage and platoon data, (c) park factor multiplier applied to every half-inning, (d) umpire strike-zone scalar, (e) weather wind/run adjustment when relevant, and (f) travel/rest fatigue modifier. Narrative titles are assigned deterministically from the dominant variable combination (e.g., “LeftyK vs RHB-heavy + Coors wind-out”).

**WEIGHTING LOGIC**  
Each scenario receives a weight equal to the product of its component likelihoods normalized across all 2,000 scenarios so that weights sum to 1.0. Component likelihoods are derived from: starter matchup true-talent K/9 and HR/9 rates, bullpen 30-day FIP, park-specific run multipliers, and umpire called-strike percentage deviation. No uniform or symmetric priors are used; weights therefore concentrate on the 15–25 % of scenarios that contain the most probable variable combinations.

**EDGE GATE**  
Compute model_p = sum(weights where winner_flag_team_a = 1).  
Edge = model_p − market_implied_prob.  
- Edge ≥ 0.065 → 3u  
- 0.065 > Edge ≥ 0.038 → 1u  
- 0.038 > Edge ≥ 0.022 → LEAN  
- Edge < 0.022 → PASS  
All thresholds are absolute; no price scaling or sweep adjustments are applied.

**FAVORITE-LONGSHOT HANDLING**  
No FLB adjustment is performed. Market over- or under-reaction to favorites is already captured in the scenario weights through realistic bullpen and park variance; explicit correction would double-count the same effect.

**DISPERSION RULES**  
After all scenarios are generated, compute the standard deviation of the 2,000 total_runs values.  
- σ ≤ 3.8 → dispersion_verdict = "OK"  
- 3.8 < σ ≤ 4.6 → dispersion_verdict = "CAP"  
- σ > 4.6 → dispersion_verdict = "PASS"  
The verdict is emitted once per game and applies to both sides and totals.

**TOTALS**  
Compute mean_total = weighted average of all scenario total_runs.  
Stake decision uses the same edge thresholds as sides but substitutes |mean_total − market_OU| / market_OU for the probability edge. Thresholds and units map identically: ≥ 6.5 % → 3u, 3.8–6.5 % → 1u, 2.2–3.8 % → LEAN, < 2.2 % → PASS. Dispersion verdict is applied unchanged.
## MACHINE-READABLE GATE (Layer B / run_picks.py)
<!-- ML edge in percentage points; totals edge in raw runs (mean_total - line).
     Base edge cutoffs only; secondary conditions (FLB, consensus/sweep, price
     ceilings, weather/key-number rules) are not yet executed by run_picks.py. -->
GATE_ML: 3u>=6.5 1u>=3.8 lean>=2.2
GATE_TOTALS: 3u>=0.55 1u>=0.32 lean>=0.19
