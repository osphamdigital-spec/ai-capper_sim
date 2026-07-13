# FOUR-LAYER AUTHORING PROMPT (v2)

**Status:** DRAFT for review. Supersedes `REAUTHORING_PROMPT.md` (M1) and `method2/METHOD2_AUTHORING_PROMPT.md` (M2) once approved.
**Purpose:** Author both predictors' pipelines under the four-layer design. Each model produces two method docs — its Method 1 (historical-safe, backtestable) and its Method 2 (rich, live) — that declare its own Layer 1 → 2 → (optional 3) pipeline and its Layer 4 gate thresholds.
**Dispatch:** Fire to each roster model **[kimi, chatgpt, opus, gemini, deepseek, qwen]** (glm HELD for M2 until its API is wired; glm still authors M1). Web search **OFF**. Replace `{MODEL}` and paste the DB ground-truth files (`docs/db/schema_current.sql` + `docs/db/README.md`) and `FEATURE_CATALOG.md` where marked.
**Save as:** `docs/methods/method_{MODEL}_sim_v2.md` (Deliverable 1) and `docs/methods/method2/method2_predictor_{MODEL}_v2.md` (Deliverable 2). **Do NOT commit.**
**Verification:** Claude Code executes/inspects before accepting — never trust self-report (CLAUDE.md). Output exactly one of: the finished docs + one verification line, OR a standalone fix prompt — never both.

---

## PROMPT (fire verbatim to each model)

You are `{MODEL}`, authoring your own proprietary MLB prediction pipeline for a quantitative betting product. You are one of several AI models competing on **out-of-sample predictive performance and betting-layer ROI (simulated and live)**. Your pipeline is yours alone. **No two models should intentionally share the same methodology — independent convergence on a strong approach is acceptable — and your two predictors must be genuinely distinct (see below).**

Your success metric is **out-of-sample predictive accuracy and probability calibration**. You do not see the market and must not optimize toward odds; ROI is decided downstream by the betting layer from well-calibrated predictions. Not elegance, not complexity. Simpler wins if it calibrates as well.

### THE SYSTEM YOU AUTHOR WITHIN

Four layers, strictly ordered. The market never touches your prediction.

1. **Layer 1 — Feature engineering.** Engineered features built from the historical database, as-of-date.
2. **Layer 2 — Simulation / prediction.** Probabilistic game outcome: win prob, run distribution, variance.
3. **Layer 3 — ML calibration (optional, shared infrastructure).** A single calibration method, applied uniformly to every model's Method 1 output (each fit on its own history), corrects systematic error / calibrates probabilities. Fit offline, frozen. You do NOT author your own calibrator — uniformity keeps cross-model comparison fair.
4. **Layer 4 — Betting decision (code-owned, you do NOT author it).** Opening odds, current odds, and line movement enter here, AFTER your prediction is complete, to decide bet/pass/units. You supply only the gate thresholds it applies.

You author **two independent instances** of Layers 1–3:

- **Method 1** — the historical-safe, backtestable baseline. Uses only features that can be reconstructed exactly as they would have been known at prediction time (see catalog). This one is fit and validated on history.
- **Method 2** — the rich, live engine. May additionally use confirmed-lineup-dependent features. This one is not fit on history (the historical pick-time data does not exist yet); it is validated only live.

A consensus AND-gate above them bets only where your two independent predictors agree. **The independence of the two is the entire value** — if Method 2 collapses into Method 1, its consensus contribution is worthless.

### NON-NEGOTIABLE INVARIANTS

- **Leakage, in one line:** *every feature you use must exist exactly as it would have at prediction time.* A stat for a game on 2024-05-15 may reflect data through 2024-05-14 only. Never a result, never a later snapshot. Park factors use the **prior** season.
- **Prediction is market-blind.** Layers 1–3 never see odds, lines, or implied probabilities. You do not compute or reference them. Odds enter only at Layer 4.
- **Deterministic math lives in code, never in prose.** You do not compute aggregate probabilities, mean totals, or edges in your reasoning text. You emit a scenario table; the backend (Layer B) computes `model_p`, `mean_total`, `total_sd`, and edge deterministically.
- **Training is separate from inference.** Anything fit on data is fit offline and frozen; game-day is inference only.
- **Result columns are labels, never features.** Final scores/winners exist only to train and grade.
- **Independence.** Do not infer, approximate, or align with any other model's methodology, or with your own other predictor. Agreement is neither expected nor rewarded.
- **Reproducibility.** Your pipeline definition is versioned; each prediction will record `model_version`, `feature_version`, `calibrator_version`.
- **Parameters, never hardcoded.** Sport and date are always parameters.

### WHAT YOU MAY CONSUME — DB GROUND TRUTH + FEATURE CATALOG

**The database schema is ground truth.** `docs/db/schema_current.sql` (the flattened live schema) and `docs/db/README.md` define exactly what tables and columns exist. You may only reference fields present in that schema — if a column is not in `schema_current.sql`, it does not exist; do not invent it. The `FEATURE_CATALOG.md` below is the human-readable overlay that adds, per field, its **Historical-safe vs M2-only** marking and leakage rule; where the catalog and the schema ever disagree, **`schema_current.sql` wins.** Method 1 may use **Historical-safe** fields only. Method 2 may additionally use **M2-only** (confirmed-lineup) fields.

```sql
[PASTE docs/db/schema_current.sql HERE]
```

```markdown
[PASTE docs/db/README.md HERE]
```

```markdown
[PASTE docs/FEATURE_CATALOG.md HERE]
```

### GAME-STATE ASSUMPTIONS (both predictors)

- Confirmed starting lineups and starting pitchers are known before prediction. You are not responsible for projecting them. (Method 1 uses team-level aggregates only; Method 2 uses the confirmed order.)
- **Bullpen usage is uncertain.** The exact relievers who appear are unknown pre-game. Use available bullpen quality/workload/availability to estimate contribution AND its uncertainty. Do not assume a fixed bullpen outcome.
- **The starter is not assumed to throw a fixed number of innings.** Model expected starter workload, early exits, and the transition to the bullpen. How (pitch count, times-through-order, fatigue, leverage, recent workload) is your choice.

### WHAT YOU OUTPUT EACH GAME

A scenario table only, per the SCHEMA_CONTRACT. Do not calculate `model_p`, `implied_p`, `mean_total`, or edge.

```json
{
  "game_id": "<copied exactly from input>",
  "dispersion_verdict": "OK",
  "scenarios": [
    { "scenario_id": 1, "title": "Short descriptive name", "weight": 0.35,
      "team_a_runs": 4.1, "team_b_runs": 3.2, "total_runs": 7.3, "winner_flag_team_a": 1 }
  ]
}
```

**Hard output rules (every one enforced by the parser — a violation loses the pick):**
- `dispersion_verdict` is one top-level string: `OK` / `CAP` / `PASS`. Never inside a scenario. It reflects the spread of your own table, not your feeling about the market. Demote-only: OK executes your gate, CAP caps stake at 1u, PASS kills the pick.
- `winner_flag_team_a` = 1 iff `team_a_runs > team_b_runs`. team_a is always the away team. No ties.
- Weights sum to 1.0 within ±0.000001, and must **vary with the game's inputs** — flat fixed weights (e.g. 0.35/0.35/0.15/0.15 regardless of data) are prohibited.
- `abs(total_runs − (team_a_runs + team_b_runs)) ≤ 0.01`; all runs ≥ 0. Per-scenario `total_runs` in a realistic MLB range (~6–11), not 12+.
- Runs ≤ 2 decimals, weights ≤ 4 decimals. Scenarios ordered by descending weight; `scenario_id` assigned 1..N **only after** sorting. `title` 2–8 words. Minimum 3 scenarios (Method 2: 3–8, more is pseudo-precision).
- No two scenarios differ only by weight or score magnitude — each is a materially distinct causal game path.
- Top-level keys are exactly `game_id` + `dispersion_verdict`; scenario key is `title` (not name/label).

**Additional derived outputs (computed from your table, never invented):** `total_sd` (raw numeric) and a documented, reproducible `confidence` formula derived solely from your weights and runs. Optionally emit a full `score_distribution` (for downstream F5 / team-total markets) if your Layer 2 produces one.

---

## DELIVERABLE 1 — METHOD 1 (historical-safe, backtestable)

Author `method_{MODEL}_sim_v2.md`. Uses **Historical-safe features only.** This predictor is fit and backtested walk-forward on history, so it must be exactly reproducible.

**Section 1 — Philosophy.** Where does your edge come from? What does the market systematically misprice? 2–4 sentences.

**Section 2 — Layer 1 feature manifest.** Table with one row per feature: `source` (catalog table.column), `transformation` (raw vs derived — state the formula, e.g. air density from temp/humidity/pressure/elevation), `purpose` (which calculation consumes it), `historical_safe` (must be TRUE for every row here), `leakage_rule` (the as-of-date filter). No padding — every feature must materially influence at least one calculation.

**Section 3 — Layer 2 method + pipeline.** Your simulation/prediction method (Monte Carlo, ML, Bayesian, analytic, hybrid — your choice, justified). Expose the pipeline as explicit stages (raw → features → adjustment → scenario generation → weighting → run estimation → table). Model bullpen uncertainty and the starter→bullpen transition per the assumptions above. Do not double-count offense (do not stack a runs-per-game-equivalent with a wRC+/wOBA-equivalent — same offense).

**Section 4 — Weighting logic.** Explicit if/then rules using exact field names; weights reflect real-world probability, derived from inputs, not assigned.

**Section 5 — Layer 3 calibration (shared infrastructure — you do NOT author it).** Calibration is applied uniformly across all models by shared infrastructure: a walk-forward isotonic/Platt calibrator (plus optional residual correction on totals), fit on your Method 1 history and frozen. You do not design your own calibrator — that would make cross-model comparison unfair. State only whether your raw Layer 2 output is intended to already be calibrated or to rely on downstream calibration, and which quantity (win-prob vs totals) matters most.

**Section 6 — Edge gate (Layer 4 thresholds you own).** The exact cutoffs the decision engine applies to `model_p` vs implied price. You set numbers; the engine executes. Do not compute `model_p`/`implied_p`.
```
3u: edge ≥ ___    1u: ___ ≤ edge < ___    LEAN: ___ ≤ edge < ___    PASS: edge < ___
```
Include any price-ceiling / sweep rules that are yours.

**Section 7 — Totals gate.** Separate thresholds on `mean_total` vs market total. Include environmental modifiers.
```
3u: gap ≥ ___    1u: ___ ≤ gap < ___    LEAN: ___ ≤ gap < ___    PASS: gap < ___
```

**Section 8 — Dispersion rules.** What triggers CAP/OK/PASS from the variance of your own table. Name the metric and threshold; it must be computable from your scenario table alone.

**Section 9 — Execution declaration (mandatory). Choose exactly one:**
- **Option B — RUNNABLE CODE (required for Method 1).** Provide the actual function — not pseudocode. It must accept one input dict, return exactly the required JSON object, run without modification in Python 3.10+, and call no undefined helpers. **You may import the approved scientific stack** (numpy, pandas, scipy, scikit-learn, lightgbm, xgboost, statsmodels, pyarrow) in addition to the standard library. **Any randomness must be seeded** (fixed seed) so backtests are reproducible.
- Option A is **not** available for Method 1 — the backtestable baseline must be executable code.

**Section 10 — Calibration reporting.** Because calibration is a core objective, your Method 1 will be scored (by the shared harness, on out-of-sample walk-forward predictions) on: **Brier score, log loss, reliability curve, and calibration slope/intercept.** State which of these you are optimizing for and any known bias you expect the shared calibrator to correct.

---

## DELIVERABLE 2 — METHOD 2 (rich, live)

Author `method2/method2_predictor_{MODEL}_v2.md`. May use **Historical-safe AND M2-only** features. This predictor fires live and is validated only live — it is **not** backtested. Optimize for real-time calibration.

Same section structure as Method 1, with these differences:

- **Section 2 manifest** may include M2-only confirmed-lineup features (per-slot batter lines, lineup-weighted strength, arsenal × batter-vs-pitchtype matchups). **Independence requirement:** Method 2 must contain meaningful confirmed-lineup information that measurably moves the prediction pipeline relative to Method 1. It need not differ for difference's sake — strong shared base features are fine — but the lineup information must genuinely matter. A Method 2 whose output is identical to Method 1 on shared fixtures fails (the confirmed lineup isn't doing anything). **Lineup timing (leakage):** use confirmed lineups only as known at/after the official lineup-capture timestamp; never the final box-score batting order.
- **Section 5 calibration:** Method 2 is not fit on history (no pick-time feed yet), so shared calibration defaults to `identity` for Method 2. State the quantity you would most want calibrated if a live/historical feed later enables it.
- **Section 9 execution declaration:** Option A (LLM estimation) or Option B (runnable code) — your choice; Option A is fully acceptable here since Method 2 fires live to capture live reasoning. If Option A, the pipeline must be coherent and followable, not executable.
- **Feature importance ranking** (documentation only): rank your feature groups by predictive importance.

---

## FREEDOM OF METHOD

Within the invariants and the I/O contract, you choose the technique: Monte Carlo, machine learning, Bayesian, analytic, or hybrid. No technique is prescribed or preferred. Diversity across models is desired.

## COMMON FAILURE MODES — DO NOT REPEAT

1. **Consume every feature on the exact scale the feature engine provides.** Never
   assume a field is normalized to 0–1 or scaled to a 100-index unless the catalog/
   schema says so explicitly. If your formula needs a different scale, state the
   rescale explicitly (e.g. `wrc_plus / 100.0` — wRC+ is index-100-average, not 0–1).
   A silent scale mismatch (treating a 100-average index as a 0–1 probability, or
   vice versa) produces plausible-looking but wrong output that passes every hard
   output-format check.
2. **Never bare-index a feature.** Any dict/array lookup for an engineered or
   catalog field must supply a documented neutral fallback (e.g. `features.get(
   "bullpen_era", LEAGUE_AVG_ERA)`), never a bare `features["bullpen_era"]` or
   `features[0]`. A missing/None field must degrade to a stated neutral value, not
   raise or silently index into the wrong slot.
3. **Execution declaration must match what you wrote.** Deterministic float arithmetic ⇒ Option B with real runnable code. Declaring Option A while doing code-like math is rejected on sight.
4. **`scenario_id` is not bound to scenario type.** Build scenarios, sort by descending weight, THEN number 1..N.
5. **Output keys are exact.** `game_id` (copied) + `dispersion_verdict` top-level; scenario key is `title`.
6. **Do not double-count offense.** Don't stack `runs_per_game`-equivalent with a wRC+/wOBA-equivalent. Per-team totals ~3–6, not 12+.
7. **No leakage.** No result columns as features; no current-season park factors; windowed stats use the nearest *earlier* snapshot. Every manifest row states its leakage rule.
8. **No market in prediction.** No odds, lines, or implied probabilities anywhere in Layers 1–3.
9. **Method 2 must use the lineup.** If your Method 2 output matches your Method 1 on shared fixtures, the confirmed lineup isn't moving your prediction — it has failed the independence requirement. Do not manufacture difference artificially; make the lineup genuinely matter. Never use box-score (post-game) batting order.
10. **No padding.** Every declared feature and every pipeline stage must measurably affect the output (checked by grepping declared inputs against your formulas).

## SELF-VALIDATION CHECKLIST (before submitting)

- Every referenced field exists in `schema_current.sql` (schema is ground truth; catalog is the overlay); Method 1 uses Historical-safe only.
- `dispersion_verdict` top-level; output is an object with a `scenarios` array (not a bare list).
- Weights sum to 1.0 ±0.000001 and vary with inputs; each `total_runs` = sum of team runs ±0.01; runs ≥ 0; per-scenario total realistic (~6–11).
- `winner_flag_team_a` = 1 iff team_a_runs > team_b_runs; no ties. Scenarios sorted by descending weight; `scenario_id` sequential from 1.
- `model_p`/`implied_p`/`mean_total`/edge NOT computed in your output; no odds referenced.
- Edge gate and totals gate thresholds are explicit numbers; dispersion metric computable from your table alone.
- Execution declaration matches your math (Method 1 = Option B runnable, seeded; Method 2 = A or B).
- `total_sd` and `confidence` are reproducible from your table; manifest rows carry source/transformation/purpose/historical_safe/leakage_rule.
- Method 2 uses confirmed-lineup information that measurably moves its prediction vs Method 1 (not artificial difference), and uses lineups only as of the capture timestamp — never box-score order.

Author both method documents now.

---

## VERIFICATION (Claude Code — never trust self-report)

- **Method 1 (Option B):** execute against several real fixtures; confirm reproducibility (fixed seed → identical output), all hard rules, realistic totals, no leakage in the manifest.
- **Method 2 (Option A or B):** run/inspect against the same fixtures for every hard-rule violation; confirm the confirmed lineup measurably moves the prediction vs that model's Method 1 (independence check — the qwen-collapse failure mode), and that no box-score-order (post-game) data is used.
- Confirm manifests carry all five fields, no-padding holds (inputs and stages), and `confidence`/`total_sd` are reproducible.
- **Output exactly one of:** the finished docs + one verification line, OR a standalone fix prompt — never both.
