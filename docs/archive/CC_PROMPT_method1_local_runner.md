# CLAUDE CODE PROMPT — Build Step: Method 1 Local Runner

Read `CLAUDE.md` first. Owner conventions apply: show before you run; one step at a time; sport/date always parameters never hardcoded; ASCII-only `print()`, UTF-8 writes; comment code for learning; never commit without review.

## CONTEXT (architecture pivot — already decided)

Method 1 is now the **frozen local Python baseline**. It does NOT fire API calls. All 7 `docs/methods/method_{model}_sim_v1.md` are Option B — complete, verified, stdlib-only Python that runs without the model. Method 1's inputs are team-level and largely market-priced, so live LLM reasoning adds no edge worth the cost/drift. Method 1 becomes the cheap, deterministic, backtestable predictor. (Method 2 is the separate live API predictor; a layer-3 consensus module — built separately — AND-gates the two.)

## OBJECTIVE

Build a thin local runner that, per game × model, loads the model's frozen method doc, executes its self-authored scenario function, and pipes the returned scenario table through the **existing** `run_picks.py` Layer B path unchanged.

## HARD CONSTRAINTS

- **Reuse, do not rebuild.** The scenario-function loader/exec pattern already exists in Method 2's gate loader (`run_picks.py` loads `lineup_gate_{model}` functions). Reuse that exact pattern to extract and `exec` each Method 1 doc's Section 8 function. Do not write a new parser or a new math engine.
- **The function returns ONLY the scenario table + `dispersion_verdict`.** Unit sizing, `model_p`, `mean_total`, `total_sd`, edge, gate application, best-bet, logging all stay in Layer B exactly as they are today. Do not move or duplicate any of that logic into the runner.
- **Roster is the 7 Method 1 models** [kimi, chatgpt, opus, gemini, deepseek, qwen, glm] — read from `scripts/config.py`, never hardcode. (grok stays removed.)
- **No API. No web. No market data into the predictor.** Method 1 sees only its team-level fire-time JSON. This preserves backtest integrity — the runner must be leakage-safe (nothing from closing lines or the other predictor reaches it).
- Sport and date are parameters threaded through, never hardcoded.

## STEPS (show each before running, wait for approval)

1. Locate and quote the existing Method 2 gate-loader block in `run_picks.py` (the load-doc → extract-function → `exec` → call pattern). Confirm with me that this is the pattern to reuse before writing anything.
2. Write the runner (`scripts/run_method1_local.py` or wherever config points): iterate roster × games, load `method_{model}_sim_v1.md`, extract + exec its Section 8 function, feed it the fire-time team-level JSON, capture the returned `(scenario_table, dispersion_verdict)`.
3. Pipe that output through the existing Layer B entry point in `run_picks.py` — same call the current flow uses — so `model_p`/`mean_total`/`total_sd`/edge/gate/units/best-bet/log are all computed by existing code, untouched.
4. **Verification step (per CLAUDE.md — never trust self-report):** run the runner against several real fixture games for all 7 models. Confirm each doc's function executes clean unmodified, the scenario table passes the existing 3-tier contract validation (HARD FAIL / NORMALIZE / WARN, weight band 0.99–1.01), and `mean_total` is realistic. Show me the per-model output tables and any validation warnings.

## OUTPUT

Per CLAUDE.md method-review discipline, for the runner itself: if it runs clean, show me the file + one line confirming what was verified (executes all 7 unmodified, contract valid, mean_total realistic). If anything fails, show the standalone fix — never both.
