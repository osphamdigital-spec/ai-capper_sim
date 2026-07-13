# CLAUDE.md — AI CAPPER SIM PROJECT CONTEXT

**Read this file at the start of every session.**

## FOUR-LAYER V2 RE-AUTHORING (in progress — read before touching prediction docs)

The prediction system is being re-authored to the original four-layer design
(Layer 1 feature engine → Layer 2 simulation → Layer 3 ML calibration → Layer 4
betting decision), now that a leakage-safe historical Postgres DB exists. The
two-predictor split and consensus gate are preserved: M1 (historical-safe,
backtestable) and M2 (rich, live) each run Layers 1–3, consensus + Layer 4 sit
above. Governing docs:
- `docs/FOUR_LAYER_REAUTHORING_PLAN.md` — the step-by-step plan + invariants.
- `docs/FEATURE_CATALOG.md` — per-field source / leakage rule / Historical-safe vs M2-only.
- `docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md` — per-model v2 authoring prompt
  (supersedes `REAUTHORING_PROMPT.md` + `method2/METHOD2_AUTHORING_PROMPT.md`).
- `docs/db/schema_current.sql` — flattened DB ground truth (18 tables + 2 views).

**Status: Method 1 is v2, LIVE.** `run_lineup_watcher.py::run_m1_local` calls
`run_method1_v2.py` (feature_engine `m1_baseline` profile → per-model adapter →
each doc's Section 9 Option-B function → Layer B → the frozen Layer 3 calibrator).
All 7 models verified crash-free on real games. Walk-forward calibration against
5,833 historical games found **no demonstrable backtested edge yet** (base-rate
Brier/log-loss across all 7 models) — an honest engineering result, not a bug;
see `docs/OPEN_ITEMS.md` "Phase E finding". `scripts/refresh_daily_stats.py` is a
new pre-slate prerequisite that keeps the DB current for M1-v2's as-of features
(see RUNBOOK.md).

**Method 2 v2 docs are authored but UNWIRED** (still dispatches v1 live) —
wiring M2 to v2 and Layer 4 (odds/betting decision) are the next phases, out of
scope until picked up explicitly.

The **v1** method docs (`method_{model}_sim_v1.md`, `method2_predictor_{model}_v1.md`)
and their authoring prompts remain on disk for reference / rollback. Do not delete
v1 artifacts.

## WHAT THIS IS

A subscription product (not a fairness experiment). A seven-model roster runs self-authored multi-scenario simulation engines for MLB moneyline + totals. Goal: at least one profitable path on real-money ROI.

**Full operational flow: see `docs/pipeline.md`.**

## ARCHITECTURE

**JIT event-driven** — no morning build, no dual-snapshot, no confirm-check watcher.
- Lineup confirms → game enters 40-min cluster
- Cluster fires at T-60
- Each model outputs weighted scenario JSON + dispersion_verdict
- Code computes math + applies model's own gate
- Log → closing line post-pitch for CLV

**Two-predictor pivot (current):** Method 1 is the frozen local Python baseline
(`scripts/run_method1_local.py`, no API, team-level inputs, backtestable). Method 2 is the
live prediction engine (`docs/methods/method2/method2_predictor_{model}_v1.md`, fires per
game×model on lineup confirm, rich inputs). A layer-3 consensus AND-gate
(`scripts/consensus.py`) bets only where the two independent predictors agree — separate
ML/totals legs, `final_unit = min(unit1, unit2)`, any leg disagreement → PASS. Independence
is the value; the consensus SYSTEM is not backtestable (Method 2 has no historical feed).

## TWO-LAYER SPLIT

### LAYER B (Fixed, Code-Owned)
- JSON schema validation + parser
- Best-available-line capture at fire
- Deterministic math engine (model_p, mean_total, total_sd)
- Executes model's own gate/overrides
- Obeys dispersion_verdict
- Unit execution 1u/3u
- Best-bet designation
- Output format + data integrity
- Post-pitch CLV

**What Layer B does NOT do:**
- NO slate ceiling
- NO house edge gate
- NO house FLB correction
- NO house dispersion threshold

### METHOD DOCS (Flexible, Model-Owned)
File: `docs/methods/method_{model}_sim_v1.md`
- Scenario count (open)
- Weighting logic
- Custom edge gate (1u/3u cutoffs)
- FLB handling
- Dispersion thresholds emitting PASS/CAP/OK
- Totals stake mapping

## UNITS

1u/3u denominations fixed in Layer B. Thresholds that earn each tier are model-owned.
- dispersion_verdict demotes only (CAP → max 1u, PASS → kill)
- Best bet = highest-conviction 3u play; else logged skip

## HOW A PICK IS MADE (Plain)

1. Model writes N weighted scenarios:
   - weight
   - team_a_runs, team_b_runs
   - total_runs
   - winner_flag_team_a
2. Model emits game-level dispersion_verdict
3. Code computes:
   - model_p = sum(weight × win_flag) / sum(weight)
   - mean_total = sum(weight × total_runs) / sum(weight)
   - total_sd
4. ML edge = model_p − implied_p (best available price)
5. Totals edge = mean_total − market O/U
6. Apply model's own gate → 1u/3u/lean/pass
7. Dispersion demotes
8. Log: price/units/edge/model_p/mean_total/winshare/dispersion
9. CLV computed later

## CRITICAL RULES

- **LLM never computes aggregates in prose** — math is deterministic in code only
- **Code is a dumb contract executor** — follows the schema, applies gates, logs, done
- **Calibration/post-mortem injects RAW per-bucket numbers only** — no verdicts, no named-leak instructions
- **Backtest data** (real historical confirmed lineups + pick-time/closing lines) is a PAID service NOT yet sourced — never fabricate or reconstruct lines for backtest

## ROSTER (7)

kimi, chatgpt, opus, gemini, deepseek, qwen, glm

- grok removed: dropped from model_roster.md and scripts/config.py. method_grok_sim_v1.md and dormant dispatch entries left on disk.
- glm (GLM 5.2) replaces deprecated sonnet; HELD pending API wiring (no entry in api_model_settings.json).
- All API, web search OFF
- No historical records carried from v2 — fresh $10,000 bankroll per model

## MODEL / API CONFIG

Per-model LLM dispatch settings (base_url, default_model_id, api_key_env, token budget) live
in `docs/api_model_settings.json` — the single source of truth. `run_picks.dispatch_model()`
reads them via `config.get_model_dispatch(model, mode)`; nothing is hardcoded. Env overrides
(e.g. `CHATGPT_MODEL`) still win over the JSON default. Call-shape quirks (streaming, thinking
extra_body, Anthropic SDK, completion-token param) stay in dispatch code. API keys come only
from env / `.env`, never the JSON.

## TIMEZONE

**Owner in Australia (AEST); canonical slate date = US Eastern always, never local.**

## OWNER

Mark. Show before you run; one step at a time; comment code for learning; sport/date always parameters never hardcoded.

## BUILD ORDER (ALL STEPS COMPLETE)

1. ✓ repo + structure + roster
2. ✓ method-authoring round — 7/7 methods locked & verified
3. ✓ build_prompt.py JIT single-fire — Option B confirmed; build_prompt.py assembles only; run_picks.py owns all API dispatch
4. ✓ trigger fork of run_lineup_watcher.py — watcher polls MLB API, clusters by T-60, fires build_prompt() per game×model; dry-run verified 14 games / 7 models
5. ✓ JSON scenario parser — run_picks.py; 3-tier contract validation (HARD FAIL/NORMALIZE/WARN); money-safe weight band 0.99–1.01
6. ✓ grade/CLV — grade_picks.py + fetch_closing_odds.py; gate_used tally; best_bet hoisted above non-final continue; sport param threaded
7. ✓ post-mortem + raw per-bucket calibration — build_calibration.py; no API, no verdicts, numbers only; 19/19 verified

### PIVOT STEPS (post-build, complete)

8. ✓ Method 2 re-authoring — 6 live-roster predictor docs (kimi, chatgpt, opus, gemini, deepseek, qwen) reviewed by execute/inspect and locked; glm HELD
9. ✓ Method 1 local runner — `run_method1_local.py`; loads each doc's Section 8 fn, pipes through existing Layer B; `apply_method2` bypassed (independence); 21/21 fixtures clean
10. ✓ Layer-3 consensus — `scripts/consensus.py`; separate ML/totals legs, min-unit, total_sd ceiling; bands in config.py

### CLEANUP (2026-07-01)

- Removed broken v2 orchestrators `run_daily_2.py` and `run_postmortem_all.py` (referenced a `query_model.py` that no longer exists; superseded by the JIT `run_lineup_watcher.py` → `run_picks.py` flow).

### CLEANUP (2026-07-05)

- Actually removed openclaw/other-agent-tool scaffolding this time: `.openclaw/`, `.autoclaw/`,
  `.opencode/`, `.cluster/`, and root-level AGENTS/HEARTBEAT/IDENTITY/SOUL/TOOLS/USER.md — the
  2026-07-01 entry above claimed these were removed but they were still present on disk;
  confirmed unreferenced anywhere in scripts/docs before deleting.
- Removed ~30 stray `webbridge-req-*.json` debug dumps from repo root (ad-hoc browser-automation
  tool output, not project data) and gitignored the pattern.
- Removed stale debug artifacts `blank_input.txt`, `lineup_run.log` (session scratch files).
- Removed empty bogus directory `D:reposai-capper_simdatamlb` — created by some other CLI tool
  running `mkdir -p D:\repos\ai-capper_sim\data\mlb` under a POSIX/bash shell, which strips
  backslashes as escape characters rather than treating them as path separators, collapsing the
  Windows path into one literal directory name. Not caused by anything in this repo's scripts
  (grepped clean); no code fix needed, just hygiene.
- Refactored `run_picks.py` model dispatch to read `docs/api_model_settings.json` (see MODEL / API CONFIG).

## METHOD-DOC REVIEW OUTPUT FORMAT

When reviewing a model's authored method doc, output exactly one of two things — never both:

- **If fully correct:** the finished `method_{model}_sim_v1.md` file, plus one line confirming what was verified (runs clean unmodified, schema valid, mean_total realistic).
- **If a fix is needed:** the fix prompt only — addressed to the authoring model, written to stand alone with its own context (what was tested, what the result was, why it is wrong). No separate explanation to Mark; the prompt is the explanation.

**Always execute the code before deciding.** Never trust a model's self-reported validation. If the model claims it ran clean, re-run it here and verify the numbers match before producing the `.md`.
