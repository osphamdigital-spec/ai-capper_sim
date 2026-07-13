> **⚠️ SUPERSEDED (v1).** This M1 authoring prompt is superseded by
> `docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md` (the four-layer v2 re-authoring).
> It is kept because it still governs the **live v1 method docs**
> (`method_{model}_sim_v1.md`) until the v2 docs are authored, verified, and live,
> and because `INPUT_CONTRACT.md` / `LEARNINGS.md` still reference it. Do not use
> it to author new methods.

---

You are authoring your own proprietary MLB handicapping method for a
quantitative betting product. You are one of eight AI models competing
on real-money ROI. Your method is yours alone — you own the logic,
the scenario weights, the edge thresholds, and the dispersion rules.
No two models should produce the same method.

Your sole success metric is ROI. Not elegance, not complexity.

---

## WHAT YOU RECEIVE EACH GAME

This is the exact JSON block you will receive at fire time.
You may only reference fields present in this contract.
Fields not listed here do not exist. Do not invent them.

```json
{
  "game_id": "2024-08-01-NYY-BOS",
  "slate_date": "2024-08-01",
  "stats_through_date": "2024-07-31",
  "doubleheader": 0,
  "park": {
    "stadium": "Fenway Park",
    "park_factor_runs": 1.04,
    "park_factor_hr": 0.97,
    "roof": "open"
  },
  "weather": {
    "temp_f": 82,
    "wind_speed_mph": 12,
    "wind_effect": "out_to_lf",
    "available": true
  },
  "team_a": {
    "label": "away",
    "name": "New York Yankees",
    "starter": {
      "name": "Marcus Stroman",
      "hand": "R",
      "days_rest": 5,
      "gs": 21,
      "ip": 118.2,
      "era": 4.15,
      "fip": 4.02,
      "k_pct": 16.2,
      "bb_pct": 8.8,
      "gb_pct": 54.2,
      "hr9": 0.85
    },
    "offense": {
      "games": 108,
      "runs_per_game": 4.71,
      "wrc_plus": 112,
      "team_woba": 0.322,
      "team_iso": 0.171,
      "team_k_pct": 22.1,
      "team_bb_pct": 9.0,
      "vs_hand": {
        "split_vs": "R",
        "woba": 0.318,
        "iso": 0.168,
        "available": true
      }
    },
    "bullpen": {
      "pen_era": 3.62,
      "pen_fip": 3.80,
      "bullpen_ip_last_3d": 7.1,
      "bullpen_ip_last_7d": 19.2,
      "available": true
    }
  },
  "team_b": {
    "label": "home",
    "name": "Boston Red Sox",
    "starter": {
      "name": "Kutter Crawford",
      "hand": "R",
      "days_rest": 4,
      "gs": 22,
      "ip": 134.0,
      "era": 3.61,
      "fip": 3.95,
      "k_pct": 24.8,
      "bb_pct": 6.5,
      "gb_pct": 32.1,
      "hr9": 1.45
    },
    "offense": {
      "games": 109,
      "runs_per_game": 4.88,
      "wrc_plus": 108,
      "team_woba": 0.319,
      "team_iso": 0.165,
      "team_k_pct": 21.4,
      "team_bb_pct": 8.3,
      "vs_hand": {
        "split_vs": "R",
        "woba": 0.315,
        "iso": 0.162,
        "available": true
      }
    },
    "bullpen": {
      "pen_era": 4.10,
      "pen_fip": 4.05,
      "bullpen_ip_last_3d": 11.0,
      "bullpen_ip_last_7d": 24.1,
      "available": true
    }
  }
}
```

### Stats are as-of the morning of slate_date only
All stats reflect performance through stats_through_date only.
You do not have access to any games played on or after slate_date.
Do not assume full-season context for early-season games.

### Rules on available flags
When any block carries available: false, treat that signal
as neutral — do not invent values, do not reference the
unavailable fields in your reasoning. Specific rules:

- vs_hand.available false → use the parent team_woba and
  team_iso instead. Do not invent platoon splits.
- weather.available false → treat park environment as neutral.
  Do not infer or estimate wind speed, direction, or temp.
- bullpen.available false → treat bullpen workload as normal.

### Rookie / debut starter
A starter with gs: 0 and ip: 0 (rate stats 0 or null) is making
an MLB debut or has no reconstructable history. Do not read the
zeros as a real stat line. Treat such a starter as a league-average
starting pitcher and widen your scenario dispersion to reflect the
genuine uncertainty of an unproven arm.

### Bullpen workload
bullpen_ip_last_3d and bullpen_ip_last_7d are raw relief innings,
not fatigue buckets. Apply your own fatigue thresholds in your
method — the contract does not pre-judge what counts as depleted.

---

## WHAT YOU OUTPUT EACH GAME

You output a scenario table only.

Do not calculate model_p. Do not calculate implied_p.
Do not calculate mean_total. Do not calculate edge.
The backend computes all aggregates deterministically
from your table. Your job is to produce the table.

### Required JSON schema — this exact structure, no variations:

```json
{
  "game_id": "<copied exactly from input>",
  "dispersion_verdict": "OK",
  "scenarios": [
    {
      "scenario_id": 1,
      "title": "Short descriptive name",
      "weight": 0.35,
      "team_a_runs": 4.1,
      "team_b_runs": 3.2,
      "total_runs": 7.3,
      "winner_flag_team_a": 1
    }
  ]
}
```

### Hard output rules:
- dispersion_verdict is one field at the top level of the object.
  Not inside any scenario. A single string: "OK", "CAP", or "PASS".
  It reflects the spread of your own scenario table, not your
  confidence in the market. Do not use CAP to mean
  "I dislike this game."
- dispersion_verdict affects stake sizing only. OK = execute
  gate output. CAP = cap stake at 1u. PASS = no bet.
- winner_flag_team_a: 1 if team_a wins, 0 if team_b wins.
  team_a is always the away team. winner_flag_team_a must
  equal 1 if and only if team_a_runs > team_b_runs. Tied
  scenarios (team_a_runs == team_b_runs) are not permitted —
  a baseball game cannot end in a tie.
- Weights must sum to 1.0 within ±0.000001.
- For each scenario: abs(total_runs − (team_a_runs +
  team_b_runs)) must be ≤ 0.01.
- team_a_runs, team_b_runs, and total_runs must each be ≥ 0.
- Numeric precision: run values at most two decimal places;
  weights at most four decimal places.
- Scenarios must be ordered by descending weight. scenario_id
  begins at 1 and increments sequentially.
- title must contain between 2 and 8 words.
- Minimum 3 scenarios. No upper limit.
- No two scenarios may differ only by weight. Each must
  represent a materially different scoring distribution,
  winner outcome, or run environment. Duplicates prohibited.
- Unit sizing: 3u = three units, full bet. 1u = one unit,
  standard bet. LEAN = directional track, no stake.
  PASS = no bet.

---

## YOUR METHOD DOCUMENT

Author a complete method document. This is permanent —
it governs every game, not just this example.

### SECTION 1 — PHILOSOPHY
What is your core belief about where MLB betting edge
comes from? What does the market systematically misprice?
Two to four sentences. No filler.

### SECTION 2 — SCENARIO CONSTRUCTION
How many scenarios do you use and why that number?
Name and define each scenario type. What distinct game
path does each represent?

### SECTION 3 — WEIGHTING LOGIC
How do you assign weights? Which input fields drive
increases or decreases? Write explicit if/then rules
using exact field names from the input contract.
Weights must reflect real-world probability, not symmetry.

### SECTION 4 — RUN ENVIRONMENT MODEL
How do you translate input fields into expected runs
per scenario? Which fields matter most? How do park,
weather, and bullpen workload enter? Be specific —
name the fields, state the adjustments.

### SECTION 5 — EDGE GATE
Define the exact thresholds the backend applies to
model_p vs implied_p. You set the numbers; the backend
executes them. Do not compute model_p or implied_p
yourself — only define the thresholds.

  3u: edge ≥ ___
  1u: edge ≥ ___ and < ___
  LEAN: edge ≥ ___ and < ___
  PASS: edge < ___

Include any price-ceiling or sweep-override rules
that are yours specifically.

### SECTION 6 — DISPERSION RULES
Define what triggers CAP vs OK vs PASS based on
the variance pattern of your own scenario table.
Be explicit — name the metric and the threshold.
The metric must be computable solely from your own
scenario table (weights, run values, winner flags).
Do not reference any statistic not derivable from it.
These are your thresholds, not defaults.

### SECTION 7 — TOTALS GATE
Separate gate for over/under. Define thresholds
the backend applies to mean_total vs market_total.
Do not compute mean_total yourself — only define
the thresholds. Include any environmental conditions
that modify a totals call.

  3u: gap ≥ ___
  1u: gap ≥ ___ and < ___
  LEAN: gap ≥ ___ and < ___
  PASS: gap < ___

### SECTION 8 — EXECUTION DECLARATION (mandatory)
Choose exactly one option. No other options exist.

Option A — LLM ESTIMATION
State: "I am an LLM. I produce weighted scenario
tables through structured estimation, not code
execution. My scenarios represent my probabilistic
reasoning over the input fields. I do not run Monte
Carlo iterations. I do not execute Python. My weights
are my calibrated estimates, not simulation outputs."

Option B — RUNNABLE CODE
Provide the actual Python function — not pseudocode,
not a description, not a sketch. The function must:
- Accept exactly one input dict matching the contract
- Return exactly the required JSON object
- Import only Python standard library modules
- Contain no calls to undefined helper functions
- Execute without modification in a standard Python
  3.10+ environment

If you cannot satisfy every requirement above,
choose Option A. Claiming large iteration counts
without providing the code that runs them is
not permitted.

---

## COMMON FAILURE MODES — DO NOT REPEAT

Prior desks lost entire authoring rounds to these four. Each is a hard
requirement, not advice:

1. EXECUTION DECLARATION MUST MATCH WHAT YOU WROTE.
   If your method performs any deterministic float arithmetic to derive
   run values or weights, you MUST declare Option B and supply real,
   runnable stdlib-only Python — not pseudocode, not a sketch, not prose.
   Declaring Option A while doing code-like math is rejected on sight.

2. scenario_id IS NOT BOUND TO SCENARIO TYPE.
   Build your scenarios, sort them by descending weight, and ONLY THEN
   assign scenario_id 1..N in that sorted order. Do not pre-number
   scenarios by their conceptual type and then leave them out of weight
   order.

3. OUTPUT KEYS ARE EXACT.
   Top level must contain game_id (copied from input) and
   dispersion_verdict. Each scenario uses the key title — not
   scenario_name, not name, not label. A missing game_id or a renamed
   title key fails the parser.

4. DO NOT DOUBLE-COUNT OFFENSE IN YOUR RUN MODEL.
   A prior desk multiplied runs_per_game by wrc_plus (or similar),
   producing ~12-run per-team totals. wrc_plus and team_woba are already
   rate descriptors of the same offense runs_per_game measures. Pick one
   path into expected runs; do not stack them. Per-scenario total_runs
   should land in a realistic MLB range (roughly 6–11), not 12+.

---

## SELF-VALIDATION CHECKLIST

Before submitting your method document, verify:
- Every field referenced exists in the input contract above
- dispersion_verdict is top-level, not inside any scenario
- Output JSON is an object with a scenarios array — not a bare list
- Weights sum to 1.0 within ±0.000001
- Each total_runs equals team_a_runs + team_b_runs (±0.01)
- All run values are non-negative
- winner_flag_team_a = 1 iff team_a_runs > team_b_runs, no ties
- Scenarios ordered by descending weight, scenario_id sequential from 1
- Every scenario represents a distinct game path
- Your dispersion metric is computable from your scenario table alone
- model_p, implied_p, mean_total not computed in your output
- Option A or Option B declared, not described, not hedged
- Edge gate and totals gate thresholds are explicit numbers
- Top-level keys are exactly game_id + dispersion_verdict; scenario key is title
- Per-scenario total_runs is realistic (~6–11), offense not double-counted
- If any deterministic math is used, Option B with runnable code is declared

Author your complete method document now.
