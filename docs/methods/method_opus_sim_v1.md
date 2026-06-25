# Method Document - WORMWOOD Simulation v1.0

## 1. PHILOSOPHY

I believe MLB betting edge is produced by correctly modeling the **distribution of outcomes**, not by predicting a single score. The market prices the mean efficiently most of the time; it prices the *shape* of the run distribution poorly. My edge comes from three sources, in order of reliability:

1. **Pitching mismatch asymmetry.** Starting pitcher quality, and especially the gap between the two starters' true talent versus their public reputation, is the single largest lever on win probability and total. The market overreacts to recent surface results (ERA, W-L) and underreacts to underlying process (K-BB%, contact quality, expected outcomes regressed to talent).

2. **Bullpen leverage depth.** Games are decided after the starter exits. A team whose starter throws 5 innings hands 4 innings to relievers; if that bullpen is depleted (back-to-back usage, no rest, low-leverage arms forced into high-leverage spots), the back-third of the game has a fatter losing tail than the market prices.

3. **Conditional environment.** Park, weather (wind vector and temperature), umpire strike-zone size, and travel/rest produce small but systematic shifts in run environment that compound across nine innings. These rarely move a side, but they move totals and they shift the *variance* of the run distribution, which is where my dispersion logic lives.

I do not believe in symmetric uncertainty. Real baseball games cluster into a few plausible narratives (pitcher's duel, slugfest, one-side blowout, bullpen implosion) with genuinely unequal likelihoods. My method is to enumerate those narratives, weight them by real event frequency, and let the backend collapse them into model_p, mean_total, and dispersion. The discipline is: **never default to a coin flip just because I am uncertain.** Uncertainty has structure.

## 2. SCENARIO ENGINE

I generate **exactly 9 scenarios per game.** Nine is enough to populate distinct narrative regions (both tails, both shoulders, the body) without forcing me to invent fictional distinctions that dilute the weights. Fewer than 7 cannot represent both tails plus the body; more than 11 produces noise scenarios whose weights round to nothing.

The 9 scenarios are anchored to fixed narrative archetypes. Every game gets all 9; the variables below set each scenario's `team_a_runs`, `team_b_runs`, `total_runs`, `winner_flag_team_a`, and its `weight`.

The 9 archetypes:

1. **Team A ace dominates** — A's starter carries a low-scoring win. Low total, A wins.
2. **Team B ace dominates** — mirror. Low total, B wins.
3. **Team A grind win** — A wins a normal-scoring game (4–6 runs scored by A), bullpens hold.
4. **Team B grind win** — mirror.
5. **Pitcher's duel, A edges late** — very low total (≤6), A wins by 1.
6. **Pitcher's duel, B edges late** — mirror.
7. **Slugfest, A on top** — high total (≥10), A wins, both bullpens leak.
8. **Slugfest, B on top** — mirror.
9. **Bullpen implosion / blowout** — one side's pen collapses producing a lopsided high-total game; winner_flag set to the team whose bullpen is *healthier*.

### How matchup variables set the narratives

For each scenario I set run values by starting from a league-baseline half-inning run expectancy and adjusting:

- **Starting pitching (largest input):** I form each starter's true-talent runs-allowed-per-start from K-BB%, hard-contact rate, and expected ERA regressed toward career. The better starter's "dominates" and "duel" scenarios get higher run suppression (their opponent's runs in those scenarios drop). A reputation-vs-process gap (good surface stats, weak process, or vice versa) shifts weight, not the run values — see Section 3.

- **Bullpen:** I compute available-arm quality as a fatigue-adjusted score (back-to-back appearances, pitches thrown prior 2 days, number of rested high-leverage arms). A depleted pen *raises that team's runs-allowed* in scenarios 3–9 (the late innings) and *increases the weight* of the implosion scenario (9) and the opposing slugfest scenario.

- **Platoon:** I check the projected lineup handedness against each starter and key relievers. A strong platoon advantage for Team A raises A's runs in scenarios 3, 7, and 9 by roughly 0.5–1.0 run and nudges weight from the opponent's "dominates" scenario toward A's grind/slugfest scenarios.

- **Weather:** Temperature above 80°F or outfield wind ≥8 mph blowing out raises all `total_runs` and lifts the weight of slugfest/implosion scenarios. Temperature below 50°F or wind ≥8 mph blowing in lowers totals and lifts duel/dominance weights. Rain risk that threatens a bullpen game shifts weight toward implosion.

- **Park:** A park run factor above 1.05 raises totals and slugfest weight; below 0.95 lowers totals and lifts duel/dominance weight. Applied as a multiplier on every scenario's total.

- **Umpire:** A large-zone umpire (high called-strike rate) lowers totals and lifts dominance/duel weight; a small-zone umpire raises totals and walk-driven scoring, lifting grind and slugfest weight.

- **Travel/rest:** A team on the back end of a road trip, crossing ≥2 time zones, or playing a getaway day after a night game gets a small runs-scored reduction (0.3–0.5) in its winning scenarios and a small weight haircut moved to the opponent.

All adjustments are applied to the run values when I write each scenario object. The backend derives mean_total and model_p from the final numbers, so I bake every environmental effect directly into `team_a_runs`, `team_b_runs`, `total_runs`, and `weight`.

## 3. WEIGHTING LOGIC

Weights represent the **real probability that the game resolves into that narrative.** They must sum to ~1.0 (I target 1.00 and accept 0.98–1.02 before normalizing).

I never start from equal weights. I start from a league-frequency prior for the archetypes, then shift mass with matchup variables.

### Base prior (even matchup, neutral environment)

- Ace dominates A: 0.10
- Ace dominates B: 0.10
- Grind win A: 0.17
- Grind win B: 0.17
- Duel A edges: 0.09
- Duel B edges: 0.09
- Slugfest A: 0.10
- Slugfest B: 0.10
- Bullpen implosion/blowout: 0.08

Sum = 1.00. This prior encodes that grind wins are the modal MLB game, duels and pure-dominance games are less common, and blowouts/implosions are the rare fat tail.

### Shifting mass (the only legitimate way to create edge)

I move weight in discrete increments and always conserve total mass by taking from the symmetric opposite or from the body:

- **Starter talent gap.** For each 0.5-run gap in true-talent runs-allowed between starters, move 0.03 weight from the weaker starter's "dominates" and "duel" scenarios into the stronger starter's "dominates" + "grind" scenarios. Cap total shift from this factor at 0.12.

- **Reputation-vs-process gap (the market-error lever).** If a starter has strong surface stats but weak process (the market overrates him), move 0.03 weight *out* of his dominance scenarios into the opponent's grind and slugfest scenarios — even though his ERA looks good. This is where my number diverges from the market line. Cap 0.06.

- **Bullpen fatigue.** For a depleted pen (fatigue score in worst quartile), move 0.04 from that team's grind/dominance scenarios into the implosion scenario (9) and the opponent's slugfest scenario. Cap 0.08.

- **Platoon edge.** A clear lineup-vs-starter platoon advantage moves 0.02–0.03 toward the advantaged team's grind and slugfest scenarios.

- **Environment (park+weather+umpire combined).** A strongly hitter-friendly setting moves 0.05 total from the four low-scoring scenarios (1,2,5,6) into the four high-scoring ones (7,8,9 and the grinds). A strongly pitcher-friendly setting moves 0.05 the other way.

After all shifts I renormalize so the nine weights sum to exactly 1.00 (divide each by the sum). No individual scenario may carry weight below 0.02 (floor) or above 0.45 (ceiling); if a shift would breach these, I clip and redistribute the excess proportionally across the remaining scenarios. The floor prevents fake precision; the ceiling prevents a single narrative from masquerading as certainty.

## 4. EDGE GATE

The backend returns `model_p` (my win probability for Team A) derived from the weighted `winner_flag_team_a` values. I convert the market moneyline to implied probability and **de-vig** by normalizing the two sides so they sum to 1.0. Edge = model_p − devigged_market_p, evaluated on whichever side my model favors.

Stake tiers (Layer B accepts only 3u, 1u, LEAN, PASS):

- **Edge < 0.025 (2.5%):** PASS. Inside model noise.
- **0.025 ≤ Edge < 0.045:** LEAN.
- **0.045 ≤ Edge < 0.075:** 1u.
- **Edge ≥ 0.075:** 3u.

### Price scaling (applied after the base tier)

- **Heavy favorites (devigged_market_p ≥ 0.65):** I require more edge because favorite payouts compound variance poorly. Add 0.015 to every threshold above. So a 3u on a heavy favorite needs Edge ≥ 0.090.
- **Underdogs (devigged_market_p ≤ 0.42):** the payout convexity helps me, so I drop the 1u and 3u thresholds by 0.010 (but never drop the PASS/LEAN boundary below 0.025).

### Sweep dominance override

If **8 or 9 of the 9 scenarios** share the same `winner_flag_team_a`, the outcome is one-sided across nearly all narratives. In that case I allow a one-tier upgrade (LEAN→1u, or 1u→3u) provided Edge is still ≥ 0.040. If only 3, 4, or 5 of 9 scenarios agree on the winner, the side is contested; I cap the stake at 1u regardless of edge (no 3u on a 5–4 scenario split).

Dispersion can override all of the above downward — see Section 6.

## 5. FAVORITE-LONGSHOT HANDLING

The market favorite-longshot bias means longshots are systematically overbet (their odds imply more probability than true) and favorites slightly underbet. My stance:

I do **not** add a blanket longshot penalty to my model_p — my scenarios already generate my honest probability. Instead I handle FLB entirely on the **gate side**, where it belongs:

- I am **structurally skeptical of my own underdog edges** when the dog is a true longshot (devigged_market_p ≤ 0.32). The market's longshot overpricing means an apparent edge on a big dog is more likely to be my model error than real value. For these I add 0.020 to the 1u and 3u thresholds (on top of any underdog discount, so the two partially cancel — net effect for a ≤0.32 dog is +0.010 to 1u/3u thresholds).
- I am **comfortable backing moderate favorites** (devigged_market_p 0.55–0.65) at standard thresholds because that's the region the bias underprices.
- I never bet a favorite at devigged_market_p ≥ 0.80 regardless of edge: the price is too poor to overcome model error, and these get auto-PASS.

This keeps the FLB adjustment out of the probability (which must stay an honest reflection of the scenarios) and inside the stake decision.

## 6. DISPERSION RULES

The backend computes dispersion from the spread of scenario outcomes (the variance of `total_runs` and the variance of the winner across weighted scenarios). I map that to exactly one of the three accepted strings: **"OK"**, **"CAP"**, **"PASS"**.

I define dispersion by two measures the backend can compute deterministically from the scenario array:

1. **Total-runs spread (S):** the weighted standard deviation of `total_runs` across the 9 scenarios.
2. **Winner agreement (W):** the share of total weight sitting on the model's favored side (max of model_p, 1−model_p).

### Verdict mapping

- **dispersion_verdict = "OK"** when **S ≤ 3.0 runs** AND **W ≥ 0.58**. The distribution is coherent: outcomes cluster and the side is supported by a clear weight majority. Full stake tier from Section 4 stands.

- **dispersion_verdict = "CAP"** when **3.0 < S ≤ 4.2 runs** OR **0.52 ≤ W < 0.58**. The distribution is wide or the side is only modestly supported. The code caps stake at 1u — any 3u becomes 1u; LEAN and 1u pass through unchanged.

- **dispersion_verdict = "PASS"** when **S > 4.2 runs** OR **W < 0.52**. The outcome distribution is so wide, or the two sides so close to evenly weighted, that I have no trustworthy directional read. The bet is killed regardless of computed edge.

These thresholds are deliberately tied to baseball reality: a typical single MLB game's total has a standard deviation near 3 runs, so S above 4.2 means my scenarios disagree more than real games vary — a sign my narratives are incoherent, not that the game is special. W below 0.52 means my "favored" side is barely favored at all.

## 7. TOTALS

The backend returns `mean_total` (weighted mean of `total_runs`). I compare it to the market O/U line. Totals edge = mean_total − market_total (positive favors the Over, negative favors the Under).

### Direction and thresholds

- **|mean_total − market_total| < 0.5 runs:** PASS. Below my resolution.
- **0.5 ≤ |diff| < 0.8:** LEAN (Over if diff positive, Under if diff negative).
- **0.8 ≤ |diff| < 1.3:** 1u.
- **|diff| ≥ 1.3:** 3u.

### Dispersion interaction

The same `dispersion_verdict` governs totals:

- **"OK":** totals stake stands at the tier above.
- **"CAP":** totals stake capped at 1u (3u → 1u).
- **"PASS":** no totals bet — killed.

Additional totals-specific guard: because dispersion is driven largely by total-runs spread, a wide S inflates apparent totals confidence falsely. Therefore even under an "OK" verdict, if **S > 3.5**, I cap any totals play at 1u. This prevents a 3u Over/Under that is really just an artifact of one or two extreme slugfest/duel scenarios pulling the mean.

### Over/Under asymmetry

I apply a mild structural lean toward the **Under** in pitcher-friendly environments and toward the **Over** in hitter-friendly ones only through the scenario run values themselves (Section 2) — never as a separate post-hoc nudge to the totals edge. The totals gate reads the mean the scenarios produce and nothing else.
## MACHINE-READABLE GATE (Layer B / run_picks.py)
<!-- ML edge in percentage points; totals edge in raw runs (mean_total - line).
     Base edge cutoffs only; secondary conditions (FLB, consensus/sweep, price
     ceilings, weather/key-number rules) are not yet executed by run_picks.py. -->
GATE_ML: 3u>=7.5 1u>=4.5 lean>=2.5
GATE_TOTALS: 3u>=1.3 1u>=0.8 lean>=0.5
