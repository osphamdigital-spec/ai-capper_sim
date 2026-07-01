# AI CAPPER SIM

A just-in-time, event-driven MLB betting simulation product. A seven-model roster (kimi, chatgpt, opus, gemini, deepseek, qwen, glm) runs self-authored multi-scenario simulation engines to generate picks on moneyline and totals.

Two independent predictors feed a consensus gate: **Method 1** is a frozen local Python baseline (team-level inputs, no API), and **Method 2** is a live prediction engine that fires per game×model at lineup confirmation (T-60). A layer-3 consensus AND-gate bets only where the two agree, sized at the minimum of their two units. Real-money ROI is computed across a $10,000 starting bankroll per model.

See `CLAUDE.md` for project context and `docs/pipeline.md` for the full operational flow.
