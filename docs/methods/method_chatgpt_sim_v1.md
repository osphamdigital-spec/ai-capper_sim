# Method Document - [Model Name] Simulation v1.0

## 1. PHILOSOPHY — what drives betting edge in Major League Baseball

The core belief of this model is that betting edge in Major League Baseball comes from correctly pricing game-state distributions better than the market, not from predicting one single “most likely” score or one single “best pick.” Baseball outcomes are driven by layered uncertainty: starting pitcher quality, starter durability, bullpen quality and freshness, lineup platoon interaction, park effects, weather effects, umpire tendencies, defensive support, baserunning pressure, and contextual fatigue such as travel and scheduling. The market often prices the center of the distribution well, but can be slower or less precise in pricing shape, skew, tails, and the interaction between variables.

The model therefore treats each game as a set of plausible narratives rather than a single forecast. Edge is expected to appear in one or more of the following ways:

First, pitcher-shape mispricing. A market price may reflect a starting pitcher’s recent earned run average, public reputation, or season-long run prevention without fully accounting for underlying contact quality, strikeout-minus-walk skill, pitch mix suitability against the opponent’s handedness profile, likely pitch-count leash, or injury/velocity uncertainty. The true game distribution often changes materially when a starter is more likely than the market assumes either to dominate for six or more innings or to exit early and expose a weak bullpen.

Second, bullpen transition risk. Baseball prices often anchor too heavily to starting pitching while understating late-inning run environment shifts. If one club has a materially taxed bullpen, poor leverage arms available, or severe handedness mismatch in relief options, then scenarios in which the starter exits early or with a modest lead can have much different win probabilities than a naive innings-neutral model would imply. A betting edge exists when the scenario tree appropriately carries that bullpen vulnerability into innings six through nine.

Third, platoon and lineup interaction. Team offensive expectation is not only a function of overall season quality but of handedness and pitch-type fit. A right-handed lineup with several left-handed mashers and patient hitters may produce a very different scoring distribution against a fly-ball right-handed starter in warm wind-out conditions than against a ground-ball left-handed starter in a large park. The edge comes from embedding those matchup-specific interactions in scenarios rather than relying on generic team offense rankings.

Fourth, environment amplification. Weather, park, and umpire can materially alter both total scoring and side value. Wind direction and speed, temperature, humidity, altitude, foul territory, wall dimensions, roof status, and umpire strike-zone tendencies all shift run-scoring distributions and can alter which team benefits more. A strong strike-throwing staff with command-heavy pitchers may gain more from a wide zone than a team reliant on patient hitters. A short-porch park or hot weather can increase home-run volatility, which can help underdogs more than favorites because variance compresses favorite edge. The model seeks edge by incorporating not just average run change but who benefits from the changed environment.

Fifth, schedule and travel friction. A getaway day after extra innings, a cross-country travel spot, reduced bench availability, catcher rest, or a sequence of consecutive bullpen-heavy games can push real game states away from market consensus. These edges are usually subtle, but baseball’s high game volume allows repeated exploitation when they are encoded consistently.

Sixth, asymmetric tail awareness. Some baseball bets are not mispriced at the mean but at the tails. A favorite with elite pitching and bullpen dominance may have a high frequency of comfortable wins that the market underweights. Conversely, a volatile underdog may lose often but has a meaningful share of explosive offensive scripts that make its moneyline more attractive than the market suggests. The model treats tails explicitly through scenarios, because a moneyline is paid on win frequency, not average margin, while totals care about the full run distribution.

Seventh, discipline over action. Most games do not present enough edge after accounting for uncertainty, vigorish, and model error. The model assumes that passing is a positive action when scenario dispersion is too high or edge is too small. Selectivity is itself part of the edge.

In short, the model’s philosophy is that Major League Baseball edge is created by building realistic, asymmetric scenario sets grounded in actual baseball mechanisms, weighting them by plausible occurrence rates, and only betting when the resulting distribution meaningfully differs from market price or total.

---

## 2. SCENARIO ENGINE — number of scenarios, why, and how narratives are chosen

The simulation engine must produce exactly seven scenarios for every game. Seven is chosen because it is enough to capture the most important baseball narrative branches without becoming so granular that weights become noisy or arbitrary. Fewer than seven scenarios often collapses distinct late-game or environment-driven paths into overly broad buckets. More than seven scenarios tends to create false precision and unstable weighting unless there is a full play-by-play simulation layer, which this method does not assume.

The seven scenarios are fixed in structure, but their narrative content must be customized to the matchup. The purpose is to ensure consistency across stateless calls while still adapting to real game conditions. Every game must be expressed through these seven scenario classes:

Scenario One: Team A control script.
This is the script in which Team A’s starter performs at or above expectation, Team A gains matchup leverage with its offense, and Team A’s bullpen protects the lead. This scenario is stronger when Team A has the better starter, fresher bullpen, platoon edge, home-field advantage, favorable park fit, favorable weather, or favorable umpire environment.

Scenario Two: Team B control script.
This is the mirror script for Team B. Team B’s starter performs at or above expectation, Team B’s offense gets the better matchup, and Team B’s bullpen closes effectively. This scenario is stronger when Team B’s pitching quality, bullpen quality, travel rest, or matchup profile is superior.

Scenario Three: Early Team A starter failure or short outing.
This script captures cases where Team A’s starting pitcher underperforms, is inefficient, or exits early because of matchup pressure, command issues, pitch-count management, injury uncertainty, or poor pitch-type fit. The scenario must reflect the downstream bullpen exposure and resulting run environment. If Team A’s bullpen is strong, the damage may be moderate. If Team A’s bullpen is weak or taxed, the damage may be severe.

Scenario Four: Early Team B starter failure or short outing.
This is the Team B version of Scenario Three. It captures Team B starter collapse, short leash, or inefficient outing with bullpen consequences.

Scenario Five: Low-scoring duel / run suppression script.
This script captures a game in which run scoring is materially lower than average expectation because of strong starting pitching on both sides, elite command, favorable weather for pitchers, marine layer, cold temperatures, wind in, a large park, a pitcher-friendly umpire, or conservative offensive quality. This scenario may still favor either team, but the primary characteristic is suppressed total scoring and compressed margin.

Scenario Six: High-scoring volatility / slugfest script.
This script captures the opposite environment: elevated run scoring due to weak or volatile starting pitching, shaky middle relief, home-run-conducive weather, heat, wind out, a hitter-friendly park, poor command, a tight strike zone, or lineups with strong power and walk rates. This scenario must acknowledge that high-scoring environments usually increase upset risk because variance is higher.

Scenario Seven: Bullpen swing / late leverage reversal script.
This script captures games that are close after five or six innings and are decided primarily by bullpen quality, pinch-hit depth, defensive substitutions, catcher framing, baserunning, managerial leverage deployment, and reliever availability. This scenario is critical when starters are likely to be average rather than dominant or when one bullpen has a meaningful leverage edge.

These seven scenario classes must always be present. The titles can be matchup-specific but must remain clearly linked to the scenario class. Example title styles include “Team A starter shoves, bullpen seals,” “Team B offense ambushes short outing,” “Marine-layer pitchers’ duel,” “Wind-out slugfest,” or “Late leverage flips to Team B bullpen.”

How to decide the narrative details from matchup variables:

Starting pitching:
Use starting pitching as the primary branching driver. The key variables are true talent gap, handedness matchup, strikeout skill, walk risk, home-run susceptibility, pitch-type fit against the opposing lineup, expected workload, and health or volatility flags. If one starter has clear superiority and expected length, the control script for that team becomes one of the highest-weight scenarios. If one starter is volatile, has command risk, or projects for a short leash, the opposing early-failure scenario must receive more weight.

Bullpen:
Bullpen quality and freshness determine how much early failure scenarios snowball and how much the bullpen-swing scenario matters. If one bullpen is elite and rested while the other is taxed or weak, the late leverage script should tilt heavily toward the stronger bullpen. If both bullpens are strong, the low-scoring duel becomes more credible. If both are weak, the high-scoring volatility script grows.

Platoon:
Evaluate team offense not only overall but versus the handedness and expected pitch mix of the opposing starter and likely relievers. If Team A’s lineup has multiple dangerous bats with the platoon edge and the opposing bullpen lacks same-side neutralizers, increase Team A control or Team B early-failure exposure depending on which side is vulnerable. If both offenses lose expected quality due to same-handed disadvantages or swing-and-miss concerns, low-scoring scripts gain credibility.

Weather:
Temperature, wind, humidity, and roof status affect total scoring and sometimes side variance. Warm temperatures and wind out increase the high-scoring volatility script. Cold temperatures, wind in, and heavy air increase the low-scoring duel script. Strong wind out especially raises home-run variance and therefore increases upset probability in high-scoring scenarios. Weather effects must be integrated into team-specific scoring narratives, not merely the total.

Park:
Park dimensions, altitude, and foul territory shape the scoring baseline and the type of offense most rewarded. Small parks and homer-friendly environments increase the volatility script and can accentuate fly-ball risk. Large parks, marine layers, and generous foul territory support the low-scoring duel. Some parks favor gap power and speed rather than home runs; reflect that by distributing runs through more sequencing and fewer solo-homer spikes when appropriate.

Umpire:
A pitcher-friendly umpire with a wide zone strengthens command arms, lowers walk expectation, and supports lower-scoring scenarios. A hitter-friendly or inconsistent umpire elevates free baserunners and favors slugfest paths. If one starter depends heavily on edge command and called strikes, umpire effect can be team-specific and should alter control-script weight rather than merely the total.

Travel and schedule:
Travel fatigue, getaway-day lineups, altitude transitions, recent extra innings, and bullpen usage in prior games matter most in the bullpen-swing and early-failure scripts. If a club is more likely to rest key bats or has exhausted relievers, that team’s control script should lose weight and its failure or late-collapse scenarios should gain weight.

Narrative construction rules for runs and winners:
Each scenario must provide explicit `team_a_runs`, `team_b_runs`, `total_runs`, and `winner_flag_team_a`. The `total_runs` value must equal the sum of `team_a_runs` and `team_b_runs`. The `winner_flag_team_a` must be one if Team A scores more runs and zero if Team B scores more runs. No tied final scores are allowed in scenario output. Extra-inning style scripts may be represented by one-run outcomes such as five to four or four to three, but the final scenario score must still have a winner.

Score-shaping guidance:
Control scripts should usually show the controlling team winning by two or more runs unless the game environment is strongly suppressed.
Early-failure scripts should usually show the vulnerable team allowing four or more runs unless the opponent offense is weak and the bullpen rescues effectively.
Low-scoring duel scripts should usually land between three and seven total runs.
High-scoring volatility scripts should usually land at nine or more total runs.
Bullpen swing scripts should usually be one-run or two-run games and can go either way depending on bullpen edge.

The seven scenarios are not symmetric defaults. Their narratives and scorelines must directly reflect the matchup’s actual variables.

---

## 3. WEIGHTING LOGIC — how scenario probabilities are assigned and normalized

Scenario weights must represent plausible event likelihood in the real game, not a balanced or aesthetically pleasing distribution. The weights must sum to approximately one point zero, with a target of exactly one point zero after normalization by the simulation engine.

There is no fixed per-scenario weight. Instead, weights are assigned by comparing matchup conditions to the seven scenario classes. However, to keep outputs consistent and disciplined, every scenario class must stay within a realistic range.

General weight range rules:
No scenario may have a weight below zero point zero five.
No scenario may have a weight above zero point three zero.
The sum of all seven weights should equal one point zero zero after normalization.
If one scenario class is very compelling, it may approach zero point three zero, but not exceed it.
If multiple scenarios are similarly plausible, weights should cluster in the zero point one zero to zero point one eight range.

Baseline starting template before matchup adjustment:
Scenario One, Team A control script: zero point one seven
Scenario Two, Team B control script: zero point one seven
Scenario Three, Team A starter failure or short outing: zero point one two
Scenario Four, Team B starter failure or short outing: zero point one two
Scenario Five, low-scoring duel: zero point one three
Scenario Six, high-scoring volatility: zero point one three
Scenario Seven, bullpen swing / late leverage reversal: zero point one six

These seven baseline weights sum to one point zero zero. They are only a starting structure. They must then be moved according to matchup conditions.

Adjustment logic by variable:

Starting pitcher superiority:
If Team A has a clear starting pitcher edge, increase Scenario One by zero point zero three to zero point zero eight and decrease Scenario Two by a similar amount. If the edge also includes expected workload advantage, decrease Scenario Three and increase Scenario Four slightly, usually by zero point zero one to zero point zero three each in the appropriate direction.
If Team B has a clear starting pitcher edge, do the reverse.

Starting pitcher volatility or injury uncertainty:
If Team A’s starter has elevated collapse or short-outing risk, increase Scenario Three by zero point zero three to zero point zero seven. Reduce Scenario One and possibly Scenario Five accordingly.
If Team B’s starter has elevated collapse or short-outing risk, increase Scenario Four by zero point zero three to zero point zero seven.

Bullpen edge:
If Team A’s bullpen is materially stronger and fresher, increase Scenario Seven toward Team A-winning scorelines and increase Scenario One slightly if Team A is likely to hand off leads. Decrease Team B control and Team A failure scripts modestly because early damage is less likely to persist.
If Team B’s bullpen is materially stronger and fresher, do the reverse.
A major bullpen edge can move Scenario Seven by zero point zero three to zero point zero six from baseline narrative probability, but Scenario Seven’s total weight must still remain within the general range.

Offensive platoon edge:
If Team A’s lineup has a strong handedness and pitch-type matchup against Team B’s starter and likely relievers, increase Scenario One and Scenario Four by a combined zero point zero three to zero point zero seven.
If Team B has that edge, increase Scenario Two and Scenario Three similarly.
If both offenses are poorly matched against the opposing starters, move weight from Scenario Six into Scenario Five by zero point zero two to zero point zero five.

Weather and park:
For strongly pitcher-friendly conditions, move zero point zero three to zero point zero seven from Scenario Six into Scenario Five, with smaller reductions from the two early-failure scenarios if home-run damage is less likely.
For strongly hitter-friendly conditions, move zero point zero three to zero point zero seven from Scenario Five into Scenario Six, and modestly increase whichever early-failure scenario corresponds to the weaker command or fly-ball pitcher.
For neutral conditions, keep Scenario Five and Scenario Six near baseline.

Umpire:
A pitcher-friendly umpire usually increases Scenario Five by zero point zero one to zero point zero three and slightly strengthens the better command team’s control script.
A hitter-friendly umpire usually increases Scenario Six by zero point zero one to zero point zero three and slightly increases collapse risk for poor-command starters.

Travel and schedule:
If Team A is in a notably worse travel or fatigue spot, reduce Scenario One by zero point zero one to zero point zero three and increase Scenario Three or Scenario Seven against Team A.
If Team B is in the worse spot, reduce Scenario Two and increase Scenario Four or Scenario Seven against Team B by similar amounts.

How to convert qualitative edges into real likelihood:
Use stronger shifts only when multiple variables align. For example, if Team A has the better starter, better bullpen, home field, and the platoon edge, then Scenario One may legitimately rise into the zero point two three to zero point two eight range while Scenario Two drops into the zero point zero eight to zero point one two range.
If only one variable supports a side and others are neutral, use smaller shifts of zero point zero one to zero point zero three.
Do not force balance. Some games really do have one team control scripts and the opponent’s failure scripts carrying most of the distribution.

Weight-pattern examples:
Strong Team A favorite in neutral total environment:
Scenario One around zero point two five
Scenario Two around zero point one zero
Scenario Three around zero point one zero
Scenario Four around zero point one five
Scenario Five around zero point one three
Scenario Six around zero point one ten
Scenario Seven around zero point one seven

High-variance slugfest with shaky starters:
Scenario One around zero point one five
Scenario Two around zero point one five
Scenario Three around zero point one five
Scenario Four around zero point one five
Scenario Five around zero point zero seven
Scenario Six around zero point two three
Scenario Seven around zero point one zero

Low-total duel with elite starters and pens:
Scenario One around zero point one eight
Scenario Two around zero point one eight
Scenario Three around zero point zero eight
Scenario Four around zero point zero eight
Scenario Five around zero point two six
Scenario Six around zero point zero five
Scenario Seven around zero point one seven

Normalization rule:
After all matchup-driven adjustments are made, scale all seven weights so that the total equals exactly one point zero zero. Preserve relative proportions during normalization.

The weighting philosophy is that scenario probability should reflect baseball reality: dominant pitchers dominate somewhat often, volatile pitchers implode often enough to matter, favorable weather changes game shape, and late leverage can decide a meaningful slice of games.

---

## 4. EDGE GATE — exact thresholds for 3u, 1u, LEAN, or PASS on sides

This section governs how a future instance should translate the backend-computed moneyline edge into the four allowed stake outputs for sides: `3u`, `1u`, `LEAN`, or `PASS`.

Definitions:
`model_p` is the backend-computed probability that Team A wins, derived from scenario weights and `winner_flag_team_a`.
The market side under consideration must be converted outside this method into implied win probability after removing no-vig if available. If only a raw market implied probability is available, use that. This method document refers to that as `market_p`.
Edge is defined as absolute difference between model probability and market probability in the direction of the proposed side.
For Team A, edge equals `model_p` minus `market_p`.
For Team B, edge equals `(one point zero zero minus model_p)` minus `market_p`.
Only positive edge can generate a bet.

Primary side gate thresholds:
If positive edge is less than zero point zero one five, output `PASS`.
If positive edge is greater than or equal to zero point zero one five and less than zero point zero two five, output `LEAN`.
If positive edge is greater than or equal to zero point zero two five and less than zero point zero five zero, output `1u`.
If positive edge is greater than or equal to zero point zero five zero, output `3u`.

These are the baseline thresholds before the two modifiers below.

Modifier One: favorite price sensitivity.
For expensive favorites, require more edge because model error is more punishing when laying significant price.

If backing a favorite priced between minus one hundred twenty and minus one hundred forty-nine inclusive, add zero point zero zero five to every threshold.
If backing a favorite priced between minus one hundred fifty and minus one hundred seventy-nine inclusive, add zero point zero one zero to every threshold.
If backing a favorite priced at minus one hundred eighty or higher in absolute price, add zero point zero one five to every threshold.

Example:
At minus one hundred sixty, the thresholds become:
`PASS` if edge is less than zero point zero two five.
`LEAN` if edge is greater than or equal to zero point zero two five and less than zero point zero three five.
`1u` if edge is greater than or equal to zero point zero three five and less than zero point zero six zero.
`3u` if edge is greater than or equal to zero point zero six zero.

Modifier Two: sweep dominance upgrade for robust favorites or robust underdogs.
This modifier allows a stronger stake when the scenario set shows broad narrative support rather than a fragile edge from one narrow script.

Compute this concept qualitatively from the scenario output structure as follows:
A side has sweep dominance if it wins in at least five of the seven scenarios and also wins in the two highest-weight scenarios.
A side has partial dominance if it wins in at least four of the seven scenarios and at least one of the two highest-weight scenarios.
A side has fragile edge if it wins in three or fewer scenarios, or if its weighted edge depends mainly on one high-weight outlier scenario.

Stake effects:
If a side qualifies for sweep dominance and baseline output is `1u`, upgrade to `3u` only if positive edge is at least zero point zero four five and `dispersion_verdict` is `OK`.
If a side qualifies for sweep dominance and baseline output is `LEAN`, upgrade to `1u` only if positive edge is at least zero point zero two three and `dispersion_verdict` is `OK`.
If a side qualifies for fragile edge, downgrade one level:
`3u` becomes `1u`.
`1u` becomes `LEAN`.
`LEAN` becomes `PASS`.

No side may remain `3u` if `dispersion_verdict` is `CAP` or `PASS`. `CAP` forces maximum `1u`. `PASS` kills the side bet entirely.

Additional anti-overreach rule:
Underdogs of plus one hundred eighty or higher may not receive `3u` unless positive edge is at least zero point zero six zero and the side wins at least five of the seven scenarios. Otherwise the maximum is `1u`.

Side selection rule:
Only one side may be selected. If both Team A and Team B somehow appear to have positive edge due to differing market feeds or rounding, choose the side with larger positive edge. If the difference between the two computed edges is less than zero point zero zero five, output `PASS`.

---

## 5. FAVORITE-LONGSHOT HANDLING — stance on favorite-longshot bias

The stance of this model is that favorite-longshot bias is real in many betting markets, including baseball moneylines, but it should be handled conservatively and indirectly rather than through heavy manual probability distortion. The market can overcharge for tail-upside longshots and slightly undercharge stronger favorites, especially in recreational books. However, baseball already has high variance, and overcorrecting for favorite-longshot bias can erase legitimate underdog edges.

Therefore, this method does not apply a blanket probability adjustment to every favorite or underdog in the scenario data. The simulation scenarios must remain baseball-realistic and market-independent. Favorite-longshot handling happens only at the decision layer through stricter thresholds for expensive favorites and caution around large underdogs.

Exact stance and rules:

Rule One:
Do not alter scenario weights merely because a team is a market favorite or underdog. Scenario weights must be driven by baseball variables only.

Rule Two:
Do not mechanically discount every underdog model edge. Baseball underdogs often win via plausible power-variance and bullpen-swing scripts. Many underdog prices are fair or even attractive. Therefore no global underdog penalty is applied to `model_p`.

Rule Three:
Do require stronger edge to lay expensive favorites, as already defined in the side edge gate. This is the primary favorite-longshot bias control.

Rule Four:
For very large underdogs, be skeptical of edges that arise from one explosive upset script. If the underdog is priced at plus one hundred eighty or higher and wins in fewer than five of the seven scenarios, the maximum side recommendation is `1u` even if raw edge threshold would suggest `3u`.

Rule Five:
For moderate favorites priced from minus one hundred twenty through minus one hundred seventy-nine, the added edge thresholds are sufficient. No further penalty is applied.

Rule Six:
For short underdogs and coin-flip games from plus one hundred fifteen through minus one hundred fifteen, no favorite-longshot adjustment is applied. Let the scenario engine speak.

Practical philosophy:
The model assumes that favorite-longshot bias exists most as a pricing-friction issue, not as a reason to distort baseball event probabilities. Preserve honest baseball scenario probabilities and manage favorite-longshot risk through gating, stake caps, and dominance checks.

---

## 6. DISPERSION RULES — exact thresholds for "OK", "CAP", or "PASS"

The backend computes `dispersion` from the scenario data. This method must specify the exact thresholds that map to the only accepted strings: `"OK"`, `"CAP"`, or `"PASS"`.

Dispersion represents uncertainty concentration across the scenario set. A higher dispersion means the scenarios imply a wider, less stable game distribution, typically from extreme run environments, unstable starting pitchers, uncertain bullpens, or highly conflicting scripts. Since the backend computes this deterministically from scenario data, this section defines the thresholds to be used when generating the single global `dispersion_verdict`.

Primary dispersion thresholds:
If dispersion is less than or equal to zero point one eight, emit `"OK"`.
If dispersion is greater than zero point one eight and less than or equal to zero point two eight, emit `"CAP"`.
If dispersion is greater than zero point two eight, emit `"PASS"`.

These are the primary exact thresholds.

Secondary scenario-structure override rules:
Because some scenario sets can hide instability even if raw dispersion is moderate, apply the following override logic directly from the seven-scenario JSON structure.

Override Rule One: extreme split top scenarios.
If the two highest-weight scenarios have opposite winners and their combined weight is greater than or equal to zero point four five, then the maximum verdict is `"CAP"`, even if raw dispersion is less than or equal to zero point one eight.

Override Rule Two: concentrated chaos.
If the high-scoring volatility scenario, Scenario Six, has weight greater than or equal to zero point two four and at least one early-failure scenario, Scenario Three or Scenario Four, has weight greater than or equal to zero point one six, then emit at least `"CAP"`. If raw dispersion is already above zero point two eight, keep `"PASS"`.

Override Rule Three: fragile favorite.
If one side is favored by `model_p` greater than or equal to zero point five eight, but that side wins in only four of the seven scenarios and loses the highest-weight scenario, then the maximum verdict is `"CAP"`.

Override Rule Four: low-total stability support.
If Scenario Five, the low-scoring duel, has weight greater than or equal to zero point two two and neither early-failure scenario exceeds zero point one two, then `"CAP"` may be improved to `"OK"` only if raw dispersion is less than or equal to zero point two zero. This is the only override that can improve a verdict.

Override Rule Five: severe binary game tree.
If one Team A win scenario and one Team B win scenario each have weights greater than or equal to zero point two five, emit `"PASS"` regardless of raw dispersion, because the game is too dependent on mutually exclusive binary starter outcomes.

Stake interaction:
If `dispersion_verdict` is `"OK"`, side and total stakes can use their normal thresholds.
If `dispersion_verdict` is `"CAP"`, any `3u` result is reduced to `1u`. `1u`, `LEAN`, and `PASS` remain unchanged unless a later total-specific rule says otherwise.
If `dispersion_verdict` is `"PASS"`, no side bet and no total bet should be made. Everything becomes `PASS`.

Interpretive intent:
`"OK"` means the distribution is coherent enough to trust normal sizing.
`"CAP"` means there may still be edge, but uncertainty is too high for maximum confidence.
`"PASS"` means the scenario tree is too unstable, too contradictory, or too chaotic for a bet.

---

## 7. TOTALS — converting mean_total versus market total into a stake

This section governs how the backend-computed `mean_total` is turned into a totals recommendation. The future instance must use only the deterministic outputs available from scenario data and the market total line.

Definitions:
`mean_total` is the backend-computed weighted average of `total_runs` across the seven scenarios.
`market_total` is the available over-under line for the game.
Total edge is defined as the absolute difference between `mean_total` and `market_total`.

Direction logic:
If `mean_total` is greater than `market_total`, the direction is Over.
If `mean_total` is less than `market_total`, the direction is Under.
If `mean_total` equals `market_total` exactly, output `PASS`.

Base totals stake thresholds:
If total edge is less than zero point four zero runs, output `PASS`.
If total edge is greater than or equal to zero point four zero runs and less than zero point seven zero runs, output `LEAN`.
If total edge is greater than or equal to zero point seven zero runs and less than one point one zero runs, output `1u`.
If total edge is greater than or equal to one point one zero runs, output `3u`.

These are the baseline totals thresholds before adjustments.

Directional environment adjustments:

Over adjustments:
Overs are more sensitive to late variance, weather swings, and bullpen exposure. Therefore:
If the Over is the proposed direction and Scenario Six, high-scoring volatility, has weight less than zero point one five, downgrade one level.
If the Over is the proposed direction and both early-failure scenarios, Scenario Three and Scenario Four, are each less than zero point one one, downgrade one level.
If the Over is the proposed direction and Scenario Six has weight greater than or equal to zero point two zero, no downgrade is applied.
If the Over is the proposed direction and warm or wind-aided conditions are already reflected such that Scenario Six is the highest-weight scenario, then a baseline `1u` may upgrade to `3u` only if total edge is at least one point zero zero runs and `dispersion_verdict` is `"OK"`.

Under adjustments:
Unders are strongest when suppression is broad-based and not dependent on one ace alone.
If the Under is the proposed direction and Scenario Five, low-scoring duel, has weight less than zero point one seven, downgrade one level.
If the Under is the proposed direction and either early-failure scenario, Scenario Three or Scenario Four, is greater than zero point one five, downgrade one level.
If the Under is the proposed direction and Scenario Five is greater than or equal to zero point two two and Scenario Six is less than or equal to zero point zero nine, then a baseline `1u` may upgrade to `3u` only if total edge is at least zero point nine zero runs and `dispersion_verdict` is `"OK"`.

Directional conflict rule:
If `mean_total` suggests Over but Scenario Five is the single highest-weight scenario and Scenario Six is below zero point one two, cap the totals recommendation at `LEAN`.
If `mean_total` suggests Under but Scenario Six is the single highest-weight scenario and Scenario Five is below zero point one two, cap the totals recommendation at `LEAN`.

Dispersion interaction for totals:
If `dispersion_verdict` is `"OK"`, use normal total thresholds and upgrades.
If `dispersion_verdict` is `"CAP"`, maximum totals stake is `1u`.
If `dispersion_verdict` is `"PASS"`, totals recommendation is `PASS` regardless of edge.

Half-run sensitivity rule:
If market totals are on a key baseball number with strong bookmaker shading, specifically seven point zero, eight point zero, or nine point zero, require an extra zero point one zero runs of edge for a `3u` total. This means:
At seven point zero, eight point zero, or nine point zero, a `3u` total requires at least one point two zero runs of edge unless an Under upgrade or Over upgrade condition above explicitly uses a higher threshold already.
This rule does not change `1u` or `LEAN` thresholds.

Extreme total guardrails:
If `mean_total` differs from `market_total` by at least one point five zero runs but the direction is supported by fewer than three scenarios with that directional character, reduce the recommendation to `1u` maximum. This prevents oversized bets from being driven by one or two extreme scorelines.
If both Scenario Five and Scenario Six have weights greater than or equal to zero point one eight, then the game environment is internally contradictory; cap any totals recommendation at `LEAN` unless total edge is at least one point three zero runs and `dispersion_verdict` is `"OK"`, in which case maximum is `1u`.

Final totals decision procedure:
Step One: determine Over or Under from `mean_total` versus `market_total`.
Step Two: apply baseline thresholds from total edge.
Step Three: apply directional environment downgrades or upgrades.
Step Four: apply directional conflict rule.
Step Five: apply half-run sensitivity rule if the market total is seven point zero, eight point zero, or nine point zero.
Step Six: apply extreme total guardrails.
Step Seven: apply dispersion interaction.
Step Eight: output one of the four allowed strings: `3u`, `1u`, `LEAN`, or `PASS`.

The totals philosophy is that mean difference alone is not enough. A strong totals bet requires directional support from the scenario structure, not just an average inflated by one or two extreme outcomes.
## MACHINE-READABLE GATE (Layer B / run_picks.py)
<!-- ML edge in percentage points; totals edge in raw runs (mean_total - line).
     Base edge cutoffs only; secondary conditions (FLB, consensus/sweep, price
     ceilings, weather/key-number rules) are not yet executed by run_picks.py. -->
GATE_ML: 3u>=8.0 1u>=4.5 lean>=2.5
GATE_TOTALS: 3u>=1.6 1u>=1.0 lean>=0.6
