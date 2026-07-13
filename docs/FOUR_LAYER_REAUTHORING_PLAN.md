# FOUR-LAYER RE-AUTHORING PLAN

**Status:** Method 1 (Steps 0–3, i.e. Phases A–E: contract, feature engine, Layer 2
re-authoring ×7, Layer 3 calibration) is DONE and LIVE as of 2026-07-12 — see
`docs/OPEN_ITEMS.md` "Phase E finding" for the walk-forward result. Method 2 v2 docs
(Step 2's M2 half) are authored but **not wired** — `run_lineup_watcher.py` still
dispatches Method 2 v1 live. Layer 4 (Step 4) and the consensus re-fit (Step 5) have not
been started. Steps below are kept as originally planned; treat Steps 0–3 (M1 side) as a
record of what was built, not a forward-looking plan.
**Date:** 2026-07-10 (plan), updated 2026-07-13 (status)
**Scope:** Re-author the prediction system to the original four-layer design, now that a leakage-safe historical DB exists, while preserving the two-predictor architecture and the backtest boundary.

Read alongside `CLAUDE.md`, `docs/pipeline.md`, `docs/INPUT_CONTRACT.md`, `docs/SCHEMA_CONTRACT.md`, `docs/db/README.md`, `docs/db/schema_v1*.sql`, `docs/OPEN_ITEMS.md`, and the companion `docs/FEATURE_CATALOG.md`.

---

## 0. TWO INVARIANTS THAT GOVERN EVERYTHING

**Invariant A — Prediction is independent of the market.** Layers 1–3 never see odds. Odds enter only at Layer 4, as the edge/decision filter. (Existing CLAUDE.md rule, preserved.)

**Invariant B — Training is separated from inference.** Any model fitting happens offline on frozen historical data; the fitted artifact is versioned and frozen; game-day is inference-only. No live feedback, LLM analysis, or graded result can touch a prediction while it is being made.

**The leakage philosophy in one line:** *Every feature used for model training must exist exactly as it would have at prediction time.* Everything in §2 and the feature catalog is downstream of this sentence.

**Reproducibility — every prediction records three versions:** `model_version` (engine/method-doc revision), `feature_version` (feature-engine definition state, e.g. `1.4.0`), `calibrator_version` (the frozen Layer 3 artifact, or `identity`). This makes any historical pick reproducible exactly. Each engineered feature also carries provenance (source, engineered/raw, leakage-checked, version) — see `FEATURE_CATALOG.md`.

```
  OFFLINE (training)                          GAME DAY (inference only)
  ─────────────────                           ─────────────────────────
  Historical DB (as-of-date, leakage-safe)    confirmed lineups + live inputs
        │                                            │
  feature build (Parquet)                      Layer 1 features
        │                                            │
  fit Layer 3 calibrator (walk-forward)        Layer 2 sim
        │                                            │
  FREEZE + version artifact  ───────────────►  Layer 3 (apply frozen artifact)
                                                     │
                                               ┌─────┴─────┐
                                               M1        M2
                                               └─────┬─────┘
                                                CONSENSUS
                                                     │
                                                 LAYER 4  (odds enter here)
```

Together these make it structurally impossible for hindsight (a graded result, an LLM post-mortem, a re-fit) to leak into a live pick. Every arrow crossing the OFFLINE→GAME DAY line is a frozen, versioned artifact.

---

## 1. HOW THE FOUR LAYERS MAP ONTO WHAT EXISTS TODAY

The four-layer design is not a rebuild from zero. Most of it exists in fused/partial form. The re-authoring mostly **splits fused logic into named layers** and **adds the two genuinely missing pieces** (LightGBM/calibration; opening→current line-movement decision).

| Design layer | What it is | Where it lives today | Gap to close |
|---|---|---|---|
| **Layer 1 — feature engine** | weighted lineup strength, SP advantage, bullpen advantage, park/weather run env, platoon + arsenal + batter-vs-pitchtype matchup, uncertainty features | fused inside each method doc Section 4 + fetch scripts building the lean INPUT_CONTRACT payload | no standalone, DB-backed, as-of-date feature engine; features recomputed ad hoc, live-only, from a lean team-level contract |
| **Layer 2 — simulation** | win prob + run distribution + variance | each model's Section 8 emits a coarse 3+ weighted-scenario table; Layer B turns it into `model_p`, `mean_total`, `total_sd` | coarse (hand-weighted scenarios, not a real draw); `simulations.score_distribution` JSONB unused |
| **Layer 3 — ML calibration** | correct systematic error / calibrate probabilities, trained on backfilled history | does not exist | build it; M1-trainable/backtestable (see §2) |
| **Layer 4 — betting decision** | opening + current odds + line movement applied AFTER prediction | partial: Layer B captures best-available line at fire + closing for CLV, single-snapshot edge filter | no opening-line capture, no movement signal; `odds` DB table is a paid gap (empty) |
| **AI layer** | pre-game confidence modifier + post-game feedback tags | `dispersion_verdict` (demote-only); `postmortems` table + `build_calibration.py` exist | add advisory confidence modifier + mandatory weekly post-game tags |

### Two-predictor mapping (the part that must not break)

Each of **Method 1** and **Method 2** is an **independent full predictor** running its own Layers 1→2→(3). They are combined by the **consensus AND-gate**, above which sits **Layer 4**. They are NOT sequential stages of one pipeline — consensus is only meaningful between two independent opinions on the same question.

```
   M1: Layer1 → Layer2 → Layer3        M2: Layer1 → Layer2 → Layer3
   (lean, backtestable features)        (rich confirmed-lineup features, live)
              │                                     │
              └──────────► CONSENSUS AND-GATE ◄─────┘   (per leg: ML / totals,
                                    │                    min-unit, independence)
                                    ▼
                            LAYER 4 — betting decision (odds enter ONCE, here)
```

The two predictors differ by **feature set**, not by which layers they run — that difference *is* the independence that makes consensus meaningful. This is per-model: each of the 7 roster models authors both its own M1 and M2 pipeline (7 independent consensus gates).

---

## 2. BACKTESTABLE vs LIVE-ONLY — THE SHARP LINE

| Component | Backtestable / trainable now? | Why |
|---|---|---|
| Layer 1 features (M1 profile) | **Yes** | DB backfilled as-of-date, leakage-safe, free sources |
| Layer 1 features (M2 rich profile) | **No (today)** | needs pick-time confirmed-lineup timing (paid gap) |
| Layer 2 (M1) | **Yes** | deterministic given features + result |
| Layer 2 (M2) | **No (today)** | depends on M2 rich features |
| Layer 3 ML fit (M1) | **Yes** | train/validate walk-forward on history + results |
| Layer 3 ML fit (M2) | **No (today)** | no historical pick-time feed to train on — see reframing below |
| Layer 4 decision (ROI) | **No (blocked on odds)** | `odds` empty; historical lines are currently unavailable. Prediction accuracy is gradeable; betting ROI is not, until odds sourced |
| Consensus RULE | **Yes (unit test)** | deterministic |
| Consensus SYSTEM performance | **No (today)** | inherits M2's non-backtestability |

**M2 trainability is a data constraint, not a permanent rule.** ML is not the limitation — the *available historical data* is. With the current DB, M2's rich features cannot be fit without leakage (historical box-score lineup order ≠ pick-time order; pick-time timing is a paid gap). **If a suitable historical pick-time dataset is later sourced (or built), M2 may also become trainable and backtestable**, at which point it moves across the line. Until then, M2 is live/inference-only and validated only via the live grading tracks. Keep this framing explicit wherever the boundary is stated.

**Do not let this line blur.** Only M1's Layers 1–3 prediction *accuracy* is backtestable today. Everything touching M2, odds, or the consensus system is live-shadow-validated.

---

## 3. WHERE ML FITS (three roles, one trainable path today)

Each roster model chooses its own method per §4; ML is one option. ML appears in up to three places, but only the M1 path is fit on history:

1. **Layer 3 — calibration (primary, M1):** **shared infrastructure, applied uniformly** to every model's Method 1 output (each fit on its own history) — models do NOT author their own calibrators, so cross-model comparison stays fair. Platt/isotonic on win-prob; optional gradient-boosted (LightGBM/XGBoost) residual correction on runs/total. Trained walk-forward, frozen, versioned. Directly targets the `model_p=1.0` overconfidence issue (OPEN_ITEMS).
2. **Layer 2 — predictor (optional, model's choice):** a model may use a learned estimator *instead of* Monte Carlo. If it learns from history, it may only be fit on the **M1 leakage-safe feature set**. M2's rich path stays simulation/analytic (or reuses M1-fit *components* as fixed building blocks) — never itself fit on the current-data rich features.
3. **Layer 1 — feature selection (offline, M1):** importance/pruning to retain only features that improve out-of-sample performance (§ point-10 principle).

**Diversity rule (point 3):** as long as every model obeys the same inputs, same leakage rules, and same outputs, it is free to choose Monte Carlo, ML, Bayesian, analytical, or hybrid. Method diversity across the 7 models is a feature, not a risk — it strengthens consensus.

---

## 4. RE-AUTHORING PLAN — STEP BY STEP

Ordered so each step is independently reviewable and testable. Each names what changes and marks backtestable vs live-only.

### STEP 0 — Contract versioning & authoring spec (docs only)
`docs/INPUT_CONTRACT.md`, `docs/SCHEMA_CONTRACT.md`, new `docs/FEATURE_CATALOG.md`, new authoring prompt (later).

- Bump input contract to **v2** with two named profiles off one schema: `m1_baseline` (lean, team-level, backtestable — unchanged) and `m2_rich` (superset adding confirmed-lineup-derived blocks: per-slot batter lines, arsenal-matchup, batter-vs-pitchtype — each with an `available` flag for honest live degradation).
- Output `SCHEMA_CONTRACT` (scenario table + `dispersion_verdict`) stays the stable seam. Add an **opt-in** richer output: full sim `score_distribution` → `simulations` table (enables the easier markets in Step 2).
- `FEATURE_CATALOG.md`: table → column → source → leakage rule → **M1-eligible / M2-only** for every DB field (companion file, generated from schema).
- Codify game-state assumptions (from the transcript): confirmed lineups/SP known; **bullpen uncertain, modelled probabilistically**; **starter innings NOT fixed** — the SP→bullpen transition is part of the forecast. State the *requirement*, not the method.

**Backtestable:** N/A. **Blocks:** everything.

### STEP 1 — Layer 1 feature engine, DB-backed + Parquet (`scripts/feature_engine.py`)
New module; reuse `config.assert_no_leakage`, `tz_util.ET`.

- `build_features(game_id, profile) -> feature_vector`, reading Postgres with every stat join filtered `WHERE stat_date <= games.stats_through_date` (+ park_factors joined on `year = season-1`), and the mandatory `MAX(stat_date_touched) <= stats_through_date` hard-fail before returning.
- **Storage split (point 7):** Postgres is the operational source of truth; the feature engine **materializes as-of-date feature vectors to Parquet** (pyarrow) so walk-forward backtests iterate without re-querying Postgres per game.
- Engineered features (examples, models may propose better): weighted lineup strength (m2), SP advantage, bullpen advantage + fatigue/variance, park-adjusted run env, **weather engineered inputs** (air density, density altitude, dew point, head/tail/cross wind via `stadiums.orientation_deg`, roof-open/closed gate) — **raw engineered inputs, NOT hand-coded multipliers**; the sim/ML learns the effects. Platoon, arsenal-matchup (m2), batter-vs-pitchtype (m2), uncertainty features.
- **Feature-first principle (point 10):** prefer extracting signal from existing data over new sources; retain an engineered feature only if it improves out-of-sample performance; every feature gets a leakage check. Derived ≠ free.

**Backtestable:** m1 YES / m2 NO (today). **Depends on:** Step 0. **Independence guard:** m1 and m2 must not share the lineup-derived features.

### STEP 2 — Layer 2 simulation, model-owned (re-author each Section 8)
`docs/methods/method_{model}_sim_v1.md` (M1 ×7) and `docs/methods/method2/method2_predictor_{model}_v1.md` (M2 ×6 live).

- Each model re-authors its engine to consume the **Layer 1 feature vector** and produce a probabilistic outcome. **Method is the model's choice** (Monte Carlo, ML, Bayesian, analytic, hybrid) — no shared engine.
- Recommended (not mandated) upgrade: PA-level Monte Carlo (batter-vs-SP, then modelled SP-hook → bullpen transition with variance), emitting the frozen scenario table (Layer B seam, unchanged) **and** the full `score_distribution`.
- **Easier markets (point 9):** F5 ML, F5 total, and team totals derive from the sim distribution — no separate models. Design the sim so they are readable.
- Re-author under CLAUDE.md review discipline: **execute each model's code here and verify the numbers before accepting the doc** — never trust self-reported validation.

**Backtestable:** M1 docs YES / M2 docs NO. **Depends on:** Step 1.

### STEP 3 — Layer 3 ML calibration (`scripts/calibrate.py` + frozen artifact)
`pip install lightgbm xgboost scikit-learn --break-system-packages`.

- Fit on **M1 backtest history**, strict **walk-forward, date-split** (no future leakage into the calibrator). Calibrate win-prob (Platt/isotonic) and optionally correct run/total bias. Persist a **versioned, frozen artifact**; inference applies it after Layer 2, before Layer B edge math.
- **Metrics (point 8, reframed):** produce well-calibrated probabilities; real-world performance determined empirically out-of-sample via **Brier score, log-loss, calibration curves, ROI, CLV**. No assumed hit-rate ceiling is an acceptance criterion.
- **M2:** identity pass-through now (no historical feed). Do NOT reuse M1's calibrator as M2's output-level corrector (couples the predictors). Revisit if/when pick-time history is sourced (§2).

**Backtestable:** M1 YES (the main new backtestable capability) / M2 NO. **Depends on:** Step 2 + populated results.

### STEP 4 — Layer 4 decision engine (`scripts/decision_engine.py`, extend Layer B)
Add opening-odds capture; extend `run_picks.py` edge logic; `odds` DB table awaits the paid feed.

- **Opening-line capture:** watcher takes an early opening snapshot per game (first poll after lines post) → `daily/{sport}/{date}/{game_id}/opening_odds.json`, deduped by its own ledger (mirror `_closing_captured.json`). Current line = best-available-at-fire snapshot already captured.
- Decision engine consumes calibrated `model_p`/`mean_total` (**market-blind**) + opening + current + **movement (current − opening)** → bet/pass/units/edge/confidence. Movement is a *decision* input (e.g. steam-against → demote), never a *prediction* input. 1u/3u denominations stay in Layer B.

**Backtestable:** **NO** — ROI blocked on paid historical odds; live-only. Prediction accuracy still gradeable. **Depends on:** Step 3. **Guard:** never fabricate opening/closing lines.

### STEP 5 — Consensus AND-gate re-fit (`scripts/consensus.py`, `config.py`)
- Point consensus at **calibrated** `model_p`/`mean_total`; re-tune `ML_BAND`/`TOTAL_BAND`/`TOTAL_SD_CEILING` (calibration compresses scale). Logic unchanged (separate ML/totals legs, min-unit, `dispersion_verdict` excluded from the gate).
- **Re-verify qwen non-independence** (OPEN_ITEMS item 3): with M1/M2 now on structurally different feature sets, qwen's M2 should no longer collapse into its M1. Confirm in shadow data.

**Backtestable:** RULE yes / SYSTEM no. **Depends on:** Steps 3–4.

### STEP 6 — AI layer (advisory)
- **Pre-game confidence modifier (optional):** demote-only, same contract as `dispersion_verdict`; never edits `model_p`/`mean_total`.
- **Post-game feedback tags (mandatory, ≥1×/week/model):** LLM ingests graded results + **raw per-bucket calibration numbers only** (no verdicts, no named-leak instructions) → structured tags + `feature_recommendation` into `postmortems`. **Advisory only:** feeds the next authoring round; never mutates a frozen predictor or a historical prediction inline (Invariant B).

**Backtestable:** NO. **Depends on:** Steps 4–5.

### STEP 7 — Backtest harness + verification
- Update `backtest_method1.py` / `build_backtest_dataset.py` to drive `feature_engine(m1_baseline)` (from Parquet) → re-authored M1 Section 8 → frozen Layer 3 calibrator → Layer B; report per-model accuracy + calibration, walk-forward.
- Verify: leakage asserts fire on injected post-cutoff rows; walk-forward calibration/Brier/log-loss reported; consensus rule unit tests; explicit **"not backtested"** stamps on every M2 / ROI / consensus-system number. Recommend a **subagent verification** of leakage guards + the train/validation split (real-money-adjacent).

**Backtestable:** this is the backtest. **Depends on:** Steps 1–3.

---

## 5. IMPLEMENTATION IMPLICATIONS / DECISIONS (now resolved)

1. **Layer 2 output:** real per-model simulation, keeping the scenario-table projection as the frozen Layer B seam; `score_distribution` is additive. ✔ adopted
2. **Rich features live only in M2** (M2 is non-backtestable today anyway); M1 stays lean/backtestable. ✔ adopted
3. **Full Python stack allowed** (numpy, pandas, scipy, scikit-learn, LightGBM, XGBoost, statsmodels, pyarrow, numba). **M1 exec change:** the runner must move from stdlib-only string-exec to importing a module / providing libs in the exec namespace; determinism preserved via **pinned versions + fixed random seeds** for reproducible backtests. ✔ adopted
4. **M2 Layer-3 = identity today**, not M1's calibrator (independence). Revisit if pick-time history sourced. ✔ adopted
5. **Layer 4 stays last and live-only** until the odds feed is sourced (OPEN_ITEMS defers it until a desk shows win-prediction signal). ✔ adopted
6. **API feedback loop is advisory** into re-authoring — never automated mutation of a live predictor. ✔ adopted

---

## 6. OUT OF SCOPE / UNCHANGED

- Layer B unit denominations (1u/3u), money-safe weight band, 3-tier parser validation.
- JIT watcher/cluster/T-60 fire flow.
- LLM never computes aggregates in prose; math is deterministic in code (reinforced — Layer 3 is code).
- Never fabricating odds/lines; sport and date always parameters.
- glm remains HELD (no API entry) for M2; its M1 leg runs locally like the others.
