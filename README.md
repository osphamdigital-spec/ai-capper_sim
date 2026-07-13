# AI CAPPER SIM

A just-in-time, event-driven MLB betting simulation product. A seven-model roster (kimi, chatgpt, opus, gemini, deepseek, qwen, glm) runs self-authored multi-scenario simulation engines to generate picks on moneyline and totals.

Two independent predictors feed a consensus gate: **Method 1** is a frozen local Python baseline (team-level inputs, no API), and **Method 2** is a live prediction engine that fires per game×model at lineup confirmation (T-60). A layer-3 consensus AND-gate bets only where the two agree, sized at the minimum of their two units. Real-money ROI is computed across a $10,000 starting bankroll per model.

See `CLAUDE.md` for project context and `docs/pipeline.md` for the full operational flow.

**Four-layer v2 re-authoring (Method 1 live, Method 2 + Layer 4 pending):** the prediction system is being re-authored to the four-layer design (feature engine → simulation → ML calibration → betting decision) now that a leakage-safe historical DB exists. Method 1 runs the full v2 pipeline live (`scripts/run_method1_v2.py`, DB-backed features, per-model simulation, shared frozen calibrator); walk-forward validation found no demonstrable backtested edge yet (see `docs/OPEN_ITEMS.md`). Method 2's v2 docs are authored but not yet wired (still dispatches v1); Layer 4 (betting decision) is not yet built. Key docs: `docs/FOUR_LAYER_REAUTHORING_PLAN.md` (the plan + status), `docs/FEATURE_CATALOG.md` (per-field source / leakage / Historical-safe vs M2-only), `docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md` (per-model authoring prompt), and `docs/db/schema_current.sql` (flattened DB ground truth).
