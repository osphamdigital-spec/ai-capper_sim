# CLAUDE CODE PROMPT — Build Step: Consensus Layer (Layer 3)

Read `CLAUDE.md` first. Owner conventions apply: show before you run; one step at a time; sport/date always parameters; ASCII-only `print()`, UTF-8 writes; comment for learning; never commit without review.

## PREREQUISITE

Do NOT start this until BOTH predictors' output shapes are locked:
- Method 1 local runner is built and emitting Layer B output for the 7 frozen models.
- Method 2 predictor docs are reviewed/locked and firing live, so their real Layer B output shape is known.

If either is not yet locked, stop and tell me — the consensus spec depends on the actual output shape, not assumptions.

## CONTEXT

Two independent predictors each run through Layer B and produce, per game, their own `model_p` (team-A win prob), `mean_total`, `total_sd`, edge, unit, and `dispersion_verdict`:

```
Method 1 (local Python, T-60, team stats)  -> Layer B -> model_p1, mean_total1, unit1, verdict1
Method 2 (API, lineup-confirm, rich inputs) -> Layer B -> model_p2, mean_total2, unit2, verdict2
                                   |
                        CONSENSUS LAYER (layer 3, AFTER Layer B)
```

**Independence is the entire value.** Two genuinely independent predictors agreeing is real signal; if Method 2 imitates Method 1 the filter becomes theater. The consensus module must live in its own layer-3 file and never be embedded in either predictor — each predictor stays blind to the other and to the market at prediction time (this also protects Method 1 backtest integrity).

## CONSENSUS RULES (deterministic, computed on probabilities not tiers)

- **ML and totals are checked SEPARATELY**, each producing its own outcome (a game can pass one leg and PASS the other).
- **Agreement on ML** = same side AND `|model_p1 - model_p2|` within a band (start with a config-driven `ML_BAND`, default TBD 0.03-0.05) AND neither predictor's verdict is PASS.
- **Agreement on totals** = same direction (both over or both under the market line) AND `|mean_total1 - mean_total2|` within `TOTAL_BAND` (config, default TBD) AND neither verdict PASS.
- On agreement: `final_unit = min(unit1, unit2)`.
- Any disagreement on a leg -> that leg PASSes (logged skip, not a bet).
- Compare on **predictions (model_p / mean_total), NOT post-edge tier.** Method 1 fires T-60, Method 2 at lineup-confirm; the line can move between firings, so each method's edge is against its own fire-time snapshot. Defining agreement on predictions prevents a line move from faking a disagreement.

## TWO ISSUES SURFACED IN METHOD 2 REVIEW — HANDLE EXPLICITLY

1. **`dispersion_verdict` is not emitted by every model.** Only some Method 2 docs emit an OK/CAP/PASS bucket; others expose `total_sd` only, and the buckets that exist use very different thresholds. Decide with me: either Layer B derives a house verdict from `total_sd` (violates the two-layer split — flag it) or the consensus layer treats a missing verdict as OK. Do not silently assume.
2. **Confidence scale is inconsistent across models** (some 0-1, one 0-100). If consensus uses confidence at all, normalize first. Prefer using `model_p` and `total_sd` (uniform) over `confidence` for the gate.

## STEPS (show each before running)

1. Before writing code, call each predictor's Layer B output once and show me the actual field shape for both Method 1 and Method 2 (probe, don't assume). Confirm field names.
2. Propose the exact `ML_BAND` / `TOTAL_BAND` values and the missing-verdict handling for my sign-off. Do not pick silently.
3. Write the layer-3 module (separate file, e.g. `scripts/consensus.py`) consuming both Layer B outputs, applying the rules above, emitting a consensus record per game (per-leg agree/PASS, final_unit, both model_p's, both totals, both verdicts, band deltas) for logging.
4. **Verification step:** unit-test the consensus RULE in isolation against constructed cases — agree/agree, agree/disagree, PASS on one side, line-move-between-firings, missing verdict. Confirm `final_unit = min` and per-leg independence. Show me the test output.

## BOUNDARY TO KEEP SHARP (do not blur)

The consensus RULE is deterministic and unit-testable. The consensus SYSTEM's historical performance is NOT backtestable, because Method 2's inputs (confirmed lineups, live news timing) have no historical feed and never will. Do not let "the rule is testable" drift into "the system is backtested." Method 2 and the full consensus system are validated only live, via shadow-mode post-mortem.
