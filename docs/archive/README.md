# docs/archive

One-shot artifacts kept for history, not part of the live docs. Safe to ignore
during normal work.

- `CC_PROMPT_consensus_layer.md` — the Claude Code build prompt that produced
  `scripts/consensus.py` (executed 2026-07-01; the script is live).
- `CC_PROMPT_method1_local_runner.md` — the Claude Code build prompt that produced
  `scripts/run_method1_local.py` (executed 2026-07-01; the script is live).
- `REAUTHORING_PROMPT.md` — the Method 1 v1 authoring prompt, superseded by
  `docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md` when Method 1 flipped to v2
  (2026-07-13, see `docs/OPEN_ITEMS.md`).
- `methods/method_{model}_sim_v1.md` (7) — the frozen Method 1 v1 docs, retired
  when Method 1 flipped to v2. `scripts/run_method1_local.py` (still live in
  `scripts/`, not archived) reads these for `scripts/backtest_method1.py`'s
  historical v1 comparison only; the live pipeline no longer calls it.
  Method 1 v2 docs remain live at `docs/methods/method_{model}_sim_v2.md`.
  Method 2 is still on v1 (`docs/methods/method2/method2_predictor_{model}_v1.md`)
  pending its own cut-over -- those files are NOT archived.
