# PIPELINE — AI CAPPER SIM

This document describes the end-to-end pipeline as it stands after the two-predictor
architecture pivot. It is the operational companion to `CLAUDE.md` (which holds the
project philosophy and the two-layer split). Read `CLAUDE.md` first.

## Overview

The system is **JIT (just-in-time) and event-driven**: nothing is built on a morning
schedule. Work is triggered when a game's lineups are confirmed. Two independent
predictors each produce a scenario table, each table is turned into a pick by the
same deterministic Layer B math, and a layer-3 consensus gate decides whether the two
predictors agree strongly enough to bet.

```
                        lineup confirms (both teams)
                                   |
                                   v
                    game enters 40-min cluster, fires at T-60
                                   |
             +---------------------+----------------------+
             |                                            |
   METHOD 1 (local Python)                      METHOD 2 (live API)
   team-level fire-time JSON                    confirmed lineups + live inputs
   frozen, no API call                          fires per game x model
             |                                            |
             v                                            v
        LAYER B math                                 LAYER B math
   (model_p, mean_total, total_sd,             (same code, same fields)
    edge, model-owned gate, units)                        |
             |                                            |
             +---------------------+----------------------+
                                   v
                     LAYER 3 — CONSENSUS AND-GATE
        ML and totals checked separately; agree within bands ->
        final_unit = min(unit1, unit2); any leg disagreement -> that leg PASSes
                                   |
                                   v
                 log pick -> closing line post-pitch -> CLV
```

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
Fires live per game x model when lineups confirm. This is where the real information edge
lives (lineup divergence, bullpen fatigue, late news). Each of the six live-roster docs is
an independent estimator; four are Option A (LLM estimation: kimi, chatgpt, opus, deepseek)
and two are Option B runnable code (qwen, gemini). All emit the same SCHEMA_CONTRACT output
`{game_id, dispersion_verdict, scenarios}` and funnel through the same Layer B math.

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

**Backtest boundary (keep sharp):** the consensus RULE is deterministic and unit-testable.
The consensus SYSTEM's historical performance is NOT backtestable, because Method 2 has no
historical confirmed-lineup / news-timing feed and never will. It is validated only live,
via shadow-mode post-mortem.

## Model / API configuration workflow

Per-model LLM dispatch settings — endpoint (`base_url`), model id (`default_model_id`),
API-key env var (`api_key_env`), and token budget — are **not hardcoded**. They live in
`docs/api_model_settings.json` and are read at dispatch time by
`config.get_model_dispatch(model, mode)`. To change a model id, endpoint, or token budget,
edit the JSON — no code change is required.

- A per-model environment override (`env_model_override`, e.g. `CHATGPT_MODEL`) still wins
  over the JSON `default_model_id`.
- Call-shape quirks that are not just values — Kimi streaming, qwen `enable_thinking`
  extra_body, the Anthropic SDK path for opus, chatgpt's completion-token parameter — remain
  in `run_picks.dispatch_model()` per model.
- `glm` has no entry in the JSON yet (API unconfigured); dispatch raises a legible error.
- API keys themselves come only from environment variables / `.env`, never the JSON.

## Roster

Live roster (7): kimi, chatgpt, opus, gemini, deepseek, qwen, glm. `glm` (GLM 5.2) replaced
deprecated sonnet and is HELD pending API wiring. `grok` was removed from the roster; its
dormant dispatch branch and method doc remain on disk. All models run with web search OFF and
a fresh $10,000 bankroll (no v2 history carried).

## Timezone

Owner is in Australia (AEST). The canonical slate date is always US Eastern, never local.
