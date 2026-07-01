# PIPELINE — AI CAPPER SIM

This document describes the end-to-end pipeline as it stands after the two-predictor
architecture pivot. It is the operational companion to `CLAUDE.md` (which holds the
project philosophy and the two-layer split). Read `CLAUDE.md` first.

## Overview

The system is **JIT (just-in-time) and event-driven**: nothing is built on a morning
schedule. Work is triggered when a game's lineups are confirmed. Two independent
predictors each produce a scenario table, each table is turned into a pick by the
same deterministic Layer B math, and a layer-3 consensus gate decides whether the two
predictors agree strongly enough to bet. Every model's raw response is recorded at
fire time so all three pick streams can be graded against the game result later.

```
             watcher polls MLB Stats API (schedule?hydrate=lineups) every 2 min
                                   |
                lineups confirm -> game joins a 40-min cluster
                cluster fires at T-60 of its earliest game (batched API calls)
                                   |
             +---------------------+----------------------+
             |                                            |
   METHOD 1 (local Python)                      METHOD 2 (live API, clustered)
   team-level fire-time JSON                    confirmed lineups + live inputs
   frozen, no API call                          fires per game x model in the cluster
             |                                            |
             v                                            v
        LAYER B math                                 LAYER B math
   (model_p, mean_total, total_sd,             (same code, same fields)
    edge, model-owned gate, units)                        |
             |                                            |
     record M1 pick                            record M2 raw response + pick
             |                                            |
             +---------------------+----------------------+
                                   v
                     LAYER 3 — CONSENSUS AND-GATE
        ML and totals checked separately; agree within bands ->
        final_unit = min(unit1, unit2); any leg disagreement -> that leg PASSes
                                   |
                                   v
                    record final (log) pick
                                   |
                                   v
         grade all three streams vs game result + closing-line CLV
```

## Triggering & clustering

A watcher process polls the MLB Stats API (`/api/v1/schedule?hydrate=lineups`) roughly
every 2 minutes. As lineups confirm, games are grouped into **40-minute time clusters**,
and each cluster fires its round at **T-60 of the earliest game in the cluster**. Clustering
is deliberate: it **batches the Method 2 API calls** so a slate's models are dispatched
together per cluster rather than one game at a time, which bounds cost and wall-clock and
keeps a coherent snapshot of inputs across the cluster.

For each cluster the flow is: assemble the fire-time prompt/input for each game x model,
dispatch Method 2 (live API) and run Method 1 (local), then persist everything (below).
Games still unconfirmed at first pitch receive an automatic skip/HOLD with **no API call
fired**. Dispatch is deduped via a crash-safe `_fired.json` ledger, so the watcher is safe
to restart mid-day and exits when every model x game pair in the slate is resolved. A
heartbeat file records liveness (PID + last tick).

(Current implementation: `scripts/run_lineup_watcher.py` owns polling + clustering + the
T-60 fire; `scripts/build_prompt.py` assembles prompts; `scripts/run_picks.py` owns all
API dispatch, Layer B, and logging. `scripts/run_method1_local.py` runs the frozen
baseline. Watcher output/dedup/heartbeat live under `daily/{sport}/{date}/`.)

## The two predictors

**Method 1 — frozen local baseline (`scripts/run_method1_local.py`).**
Each `docs/methods/method_{model}_sim_v1.md` is Option B: complete, stdlib-only Python
(its Section 8 function). The runner extracts that function, execs it in isolation, feeds
it one game's team-level fire-time JSON (the frozen `docs/INPUT_CONTRACT.md` shape), and
pipes the returned scenario table through the existing Layer B path in `run_picks.py`
unchanged. **No API call, no market data, no lineup data** — this keeps Method 1 cheap,
deterministic, and backtestable, and preserves backtest integrity (leakage-safe). Method 1
does NOT run through the old demote-only Method 2 gate (`apply_method2`); it uses each
model's own gate parsed from its doc.

**Method 2 — live prediction engine (`docs/methods/method2/method2_predictor_{model}_v1.md`).**
Fires live per game x model within each cluster when lineups confirm. This is where the real
information edge lives (lineup divergence, bullpen fatigue, late news). Each of the six
live-roster docs is an independent estimator; four are Option A (LLM estimation: kimi,
chatgpt, opus, deepseek) and two are Option B runnable code (qwen, gemini). All emit the same
SCHEMA_CONTRACT output `{game_id, dispersion_verdict, scenarios}` and funnel through the same
Layer B math.

**Independence is the value.** Two genuinely independent predictors agreeing is real
signal. If Method 2 converges toward Method 1 the consensus filter becomes theater. Watch
this in shadow-mode post-mortem: qwen's Method 2 is team-level (like Method 1) and can
produce near-identical output, which neutralizes its consensus gate specifically.

## Layer B (fixed, code-owned)

Layer B lives in `run_picks.py` and is identical for both predictors: JSON schema
validation (3-tier: HARD FAIL / NORMALIZE / WARN, money-safe weight band 0.99-1.01),
best-available-line capture, the deterministic math engine (`model_p`, `mean_total`,
`total_sd`), execution of the model's own gate, 1u/3u unit sizing, best-bet designation,
and post-pitch CLV. Layer B applies NO house ceiling, edge gate, FLB correction, or
dispersion threshold — those are model-owned in the method docs.

## Layer 3 — consensus (`scripts/consensus.py`)

A standalone module that consumes two Layer B pick dicts for the same game and decides,
per leg, whether to bet. Neither predictor sees the other or the market at prediction time.

- **ML and totals are scored separately**, each emitting its own outcome.
- **ML agreement** = same side AND `|model_p1 - model_p2| <= ML_BAND` AND neither leg PASS.
- **Totals agreement** = same direction AND `|mean_total1 - mean_total2| <= TOTAL_BAND`
  AND neither leg PASS AND neither predictor's `total_sd > TOTAL_SD_CEILING` (totals leg only).
- On agreement: `final_unit = min(unit1, unit2)`. Any leg disagreement -> that leg PASSes.
- Comparison is on **predictions** (`model_p` / `mean_total`), never on post-edge tier, so a
  line move between the two fire times cannot fake a disagreement.
- `dispersion_verdict` is present in both pick dicts (Layer B HARD FAILs without it) but is
  **excluded from the gate** — logged for audit only. `confidence` is never used (scale
  differs per model).

Bands live in `scripts/config.py`: `ML_BAND = 0.04`, `TOTAL_BAND = 1.0`,
`TOTAL_SD_CEILING = 2.5`.

## Recording & grading

**Recording (at fire time).** Every fire persists its raw material so nothing has to be
reconstructed later: each Method 2 model's raw scenario-JSON response and the exact
system/user prompts used, each Method 1 scenario table, the Layer B pick dicts for both
predictors, the consensus decision, and the best-available line captured at fire. These are
written per slate under `daily/{sport}/{date}/` (alongside the watcher's `_fired.json`
dedup ledger and heartbeat). Recording the raw responses — not just the final pick — is what
makes the three grading tracks below possible.

**Three grading tracks (after game results are final).** All three are graded against the
same game result, independently, so each layer's real edge is measured on its own:

1. **Method 1 grading** — the Method 1 pick (per model) vs the game result: ML win/loss and
   totals over/under vs the actual final score. Measures the frozen local baseline in
   isolation.
2. **Method 2 grading** — the Method 2 pick (per model) vs the game result, graded the same
   way. Measures the live predictor in isolation. (This is also the only validation Method 2
   ever gets — it is not backtestable, see boundary below.)
3. **Final (log) pick grading** — the consensus output that was actually "bet" vs the game
   result, at its `final_unit` sizing. Measures the product as shipped.

Each track also gets **closing-line value (CLV)**: the fire-time price is compared to the
closing line captured post-pitch. Grading + CLV live in `scripts/grade_picks.py` and
`scripts/fetch_closing_odds.py`; raw per-bucket calibration is produced by
`scripts/build_calibration.py` (numbers only — no verdicts, no named-leak instructions).

**Backtest boundary (keep sharp):** the consensus RULE is deterministic and unit-testable,
and Method 1 is backtestable once a leakage-safe historical loader exists. But the consensus
SYSTEM's historical performance is NOT backtestable, because Method 2 has no historical
confirmed-lineup / news-timing feed and never will. Method 2 and the full consensus system
are validated only live, via the grading tracks above (shadow-mode post-mortem).

## Model / API configuration workflow

Per-model LLM dispatch settings — endpoint (`base_url`), model id (`default_model_id`),
API-key env var (`api_key_env`), token budget, and provider `extra_body` (e.g. deepseek/kimi
thinking mode, qwen `enable_thinking`) — are **not hardcoded**. They live in
`docs/api_model_settings.json` and are read at dispatch time by
`config.get_model_dispatch(model, mode)`. To change a model id, endpoint, token budget, or
thinking config, edit the JSON — no code change is required.

- A per-model environment override (`env_model_override`, e.g. `CHATGPT_MODEL`) still wins
  over the JSON `default_model_id`.
- Call-shape quirks that are not just values — Kimi streaming, the Anthropic SDK path for
  opus, chatgpt's completion-token parameter — remain in `run_picks.dispatch_model()`.
- `glm` has no entry in the JSON yet (API unconfigured); dispatch raises a legible error.
- API keys themselves come only from environment variables / `.env`, never the JSON.

## Roster

Live roster (7): kimi, chatgpt, opus, gemini, deepseek, qwen, glm. `glm` (GLM 5.2) replaced
deprecated sonnet and is HELD pending API wiring. `grok` was removed from the roster; its
dormant dispatch branch and method doc remain on disk. All models run with web search OFF and
a fresh $10,000 bankroll (no v2 history carried).

## Timezone

Owner is in Australia (AEST). The canonical slate date is always US Eastern, never local.
