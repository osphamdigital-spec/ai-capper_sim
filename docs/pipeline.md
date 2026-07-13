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
   METHOD 1 (v2, local, DB-backed)              METHOD 2 (live API, clustered)
   as-of features from Postgres                 confirmed lineups + live inputs
   sim + frozen calibrator, no API              fires per game x model in the cluster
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
T-60 fire; `scripts/build_prompt.py` assembles Method 2 prompts; `scripts/run_picks.py`
owns all Method 2 API dispatch, Layer B, and logging. Method 1 is fired by
`run_lineup_watcher.py::run_m1_local`, which calls the v2 pipeline in
`scripts/run_method1_v2.py`; the v1 `scripts/run_method1_local.py` is retained for
backtest/rollback only. Watcher output/dedup/heartbeat live under `daily/{sport}/{date}/`.)

The same poll loop also owns **closing-line capture**: independent of clustering or lineup
confirmation, each game's capture window opens `CLOSING_CAPTURE_MINS_BEFORE` (5) minutes
before its first pitch. Once at least one game is due and not yet captured, the watcher
calls `scripts/fetch_closing_odds.py` once per tick (one API call covers the whole day's
board, so it is never called once per game) and records the returned game_ids in
`daily/{sport}/{date}/_closing_captured.json` — a separate dedup ledger from `_fired.json`
(closing capture is per-game market data, not a prediction-pipeline stage). A capture
failure is logged and retried on the next tick; it never stops the watcher.

**Pre-slate readiness.** `scripts/fetch_all.py` runs the full context-fetch chain once per
morning (odds → team stats/pitchers → offense splits → park factors/bullpen/weather/
umpires) standalone, before the watcher starts, then runs a readiness gate: it re-derives
each game's fire-time payload and fails loud if any field is neutral-defaulted beyond an
explicitly expected set (probable pitcher not yet posted, a starter with zero MLB starts
this season, or an indoor venue's weather fields — domes never get a weather API call, so
those staying neutral is correct, not missing data). One script failing does not abort the
chain; the readiness gate is what turns "some fields neutral" into a loud, decision-worthy
signal before the watcher fires on the slate.

**Leakage guard (static files).** Some real-data joins (`fetch_pitchers.py`'s gb_pct,
`fetch_team_offense_splits.py`'s splits files) come from static files with no per-record
date column, so `config.assert_no_leakage()` uses the file's mtime as an as-of proxy,
hard-failing if the mtime is after `stats_through_date` (slate_date - 1). The mtime is read
in **US Eastern** — the canonical slate timezone (see TIMEZONE below) — not the machine's
local timezone, so an AEST-based owner refreshing a static file after US games finish does
not see it falsely roll to the next ET day and trip the guard. Both scripts also expose a
`--skip-leakage-check` flag as a manual, owner-confirmed override for the rare case where
the guard still fires on content that is confirmed leakage-safe; with the ET fix in place
this should be a fallback, not the primary path.

## The two predictors

**Method 1 — v2, four-layer, DB-backed (`scripts/run_method1_v2.py`, called from
`run_lineup_watcher.py::run_m1_local`).** Each `docs/methods/method_{model}_sim_v2.md`
declares Layer 1 (a feature manifest read from the leakage-safe Postgres DB via
`scripts/feature_engine.py`'s `m1_baseline` profile, as-of `stats_through_date`) and
Layer 2 (its own Section 9 Option-B function, run through a per-model adapter). Layer 3
applies a shared, frozen, walk-forward-fit calibrator (`scripts/calibrate.py` artifacts
in `data/calibration/`) to `model_p`/`mean_total` before the pick reaches Layer B.
**No API call, no market data, no lineup data** — this keeps Method 1 cheap,
deterministic, and backtestable, and preserves backtest integrity (leakage-safe). Method 1
does NOT run through the old demote-only Method 2 gate (`apply_method2`); it uses each
model's own gate parsed from its doc. `scripts/refresh_daily_stats.py` must be run
pre-slate to keep the DB current for this as-of read (see RUNBOOK.md). Walk-forward
validation against 5,833 historical games found no demonstrable backtested edge yet
(`docs/OPEN_ITEMS.md` "Phase E finding") — the calibrator prevents overconfidence but
cannot manufacture skill that isn't in the raw signal.

The v1 baseline (`scripts/run_method1_local.py`, `method_{model}_sim_v1.md`) remains on
disk for reference/rollback but is no longer the live path.

**Method 2 — live prediction engine (`docs/methods/method2/method2_predictor_{model}_v1.md`,
still v1 — v2 docs are authored but not yet wired).**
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
closing line captured near first pitch (see `CLOSING_CAPTURE_MINS_BEFORE` above). Grading +
CLV live in `scripts/grade_shadow_run.py` (operator entrypoint, per RUNBOOK) over
`scripts/grade_picks.py` and `scripts/fetch_closing_odds.py`; raw per-bucket
calibration is produced by `scripts/build_calibration.py` (numbers only — no verdicts, no
named-leak instructions).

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
