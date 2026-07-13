# METHOD 2 — AUTHORING PROMPT (v1)

> **⚠️ SUPERSEDED (v1).** This M2 authoring prompt is superseded by
> `docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md` (the four-layer v2 re-authoring).
> It is kept because it still governs the **live v1 predictor docs**
> (`method2_predictor_{model}_v1.md`) until the v2 docs are authored, verified, and
> live. Do not use it to author new predictors.

**Purpose:** Author Method 2 as a full *live prediction engine* — NOT a demote-only lineup gate. New contract. Do not reuse the old lineup-gate authoring prompt.

**Dispatch:** Claude Code fires this to each model in the live roster **[kimi, chatgpt, opus, gemini, deepseek, qwen]** (glm HELD until its API is wired) via the author transport, **web search OFF**.

**Save each as:** `docs/methods/method2/method2_predictor_{model}_v1.md`. **Do NOT commit.**

---

## PROMPT (fire verbatim to each model)

### OBJECTIVE
Design the MLB prediction engine you believe will maximize **out-of-sample calibration and predictive accuracy** on future MLB games. Your output is a scenario table from which Layer B computes Team Win Probability and Total Run Probability. You are free to use any deterministic, probabilistic, or hybrid architecture — choose whatever maximizes predictive accuracy. No technique is prescribed or preferred.

### INDEPENDENCE (non-negotiable)
This method will be evaluated as an independent estimator. Do not attempt to infer, approximate, or align with any previously authored methodology. Optimize solely for predictive performance. **Agreement with other methods is neither expected nor rewarded.**

### INPUTS — METHOD2_INPUT_CONTRACT (not the frozen team-level INPUT_CONTRACT)
Confirmed lineups are available here (both teams, 9 ordered, with `bat_hand`), plus any combination of MLB Stats API, Baseball Savant, or the static files [paste catalog]. Declare a **data manifest** with four fields per entry: `source`, `field`, `transformation`, `purpose`. Confirmed-lineup and recent-news fields are explicitly in scope for this contract.

### SCENARIO COUNT
Choose between **3 and 8 scenarios (inclusive)** and justify the choice in a header comment. More than 8 will be rejected as pseudo-precision.

### REQUIRED FIELDS PER SCENARIO (carried verbatim from SCHEMA_CONTRACT)
`weight`, `team_a_runs`, `team_b_runs`, `total_runs`, `winner_flag_team_a`, `title`.

All existing hard output rules carry over unchanged:
- weights sum to 1.0 ±0.000001
- no ties (`winner_flag_team_a = 1` iff `team_a_runs > team_b_runs`)
- `scenario_id` assigned only AFTER sorting by descending weight
- `total_runs = team_a_runs + team_b_runs` ±0.01
- all runs ≥ 0
- title 2–8 words
- do not double-count offense (do not stack a runs_per_game-equivalent with a wRC+/wOBA-equivalent — they describe the same offense)

### DISTINCT CAUSAL PATHS (from SCHEMA_CONTRACT)
No two scenarios may differ only by weight or by score magnitude. Each must represent a materially distinct causal game path — different winner outcome, run environment, or scoring distribution.

### SCENARIO WEIGHTS — DERIVED, NOT ASSIGNED
Flat fixed weights independent of the game's inputs (e.g. 0.35/0.35/0.15/0.15) are prohibited. Weights must vary with the input data. Whether you achieve this additively or through interactions is your architectural choice — justify it.

### NO PADDING — INPUTS AND ARCHITECTURE
Every statistic you reference must materially influence at least one calculation; do not list inputs you don't use (checked by grepping declared inputs against your formulas). Likewise, every stage of your architecture must have a measurable effect on the final prediction. Do not introduce components solely to make the methodology appear more sophisticated.

### REQUIRED — PREDICTION PIPELINE
Expose your architecture as an explicit pipeline (e.g. raw data → feature engineering → interaction/adjustment → scenario generation → weighting → run estimation → scenario table).
- **If Option B:** each stage must map to identifiable executable code.
- **If Option A:** the pipeline must describe the reasoning architecture sufficiently for another engineer to follow the information flow, but need not be executable. It will be checked for coherence, not execution.

### REQUIRED — FEATURE IMPORTANCE RANKING
Rank every feature group you use by predictive importance (documentation only, not parsed by Layer B).

### DERIVED UNCERTAINTY OUTPUTS (computed from the scenario table, never invented)
Beyond `dispersion_verdict`, expose:
- (a) the raw numeric `total_sd` from your scenario table, not just the OK/CAP/PASS bucket;
- (b) a `confidence` value that is a deterministic function derived solely from the scenario table — the formula must be documented and independently reproducible. Do not state a confidence number that isn't derivable from your own weights and runs.

### CALIBRATION
Optimize for probabilities that are calibrated, not merely discriminative. (Measured live in shadow-mode post-mortem across real slates — it is not, and cannot be, verified at authoring time, since no historical confirmed-lineup feed exists. You will not be backtested. Optimize for real-time accuracy.)

### EXECUTION DECLARATION
Option A (LLM estimation) or Option B (runnable code) — your choice. Unlike Method 1, Method 2 fires live via API specifically to capture live reasoning, so **Option A is fully acceptable** if it is genuinely your best architecture.

---

## VERIFICATION (Claude Code — never trust self-report, per CLAUDE.md)
- If **Option B**: execute the code against several real fixture games.
- If **Option A**: run it against several real fixtures and inspect the returned scenario table for every hard-rule violation in `REAUTHORING_PROMPT.md`'s failure-mode list (scenario_id-bound-to-type, renamed keys, missing game_id, ties, double-counted offense, flat model_p, degenerate weights).
- Confirm the manifest's four fields are present, no-padding holds (inputs and stages), and `confidence`/`total_sd` are reproducible from the table.

**Output exactly one of:** the finished doc + one verification line, OR a standalone fix prompt — **never both.**
