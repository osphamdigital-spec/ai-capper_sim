# CLAUDE.md — AI CAPPER SIM PROJECT CONTEXT

**Read this file at the start of every session.**

## WHAT THIS IS

A subscription product (not a fairness experiment). Eight models each run a self-authored multi-scenario simulation engine for MLB moneyline + totals. Goal: at least one model profitable on real-money ROI.

## ARCHITECTURE

**JIT event-driven** — no morning build, no dual-snapshot, no confirm-check watcher.
- Lineup confirms → game enters 40-min cluster
- Cluster fires at T-60
- Each model outputs weighted scenario JSON + dispersion_verdict
- Code computes math + applies model's own gate
- Log → closing line post-pitch for CLV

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

**Best bet scope (Option B):** run_picks.py is a separate process from the watcher and has
no cluster map, so "best bet" is designated as the single largest-edge 3u play **per sport+date**
(not per cluster). Recomputed on every pick append; exactly one row in picks.json carries
best_bet=true. Grading must read it as a per-date designation.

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

## ROSTER (8)

kimi, chatgpt, opus, gemini, deepseek, qwen, grok, glm

- glm (GLM 5.2) replaces deprecated sonnet
- All API, web search OFF
- No historical records carried from v2 — fresh $10,000 bankroll per model

## TIMEZONE

**Owner in Australia (AEST); canonical slate date = US Eastern always, never local.**

## OWNER

Mark. Show before you run; one step at a time; comment code for learning; sport/date always parameters never hardcoded.

## BUILD ORDER (This is step 1 of 7)

1. ✓ [CURRENT] repo + structure + roster
2. [ ] method-authoring round
3. [ ] build_prompt.py JIT single-fire
4. [ ] trigger fork of run_lineup_watcher.py
5. [ ] JSON scenario parser
6. [ ] grade/CLV reuse
7. [ ] post-mortem + raw per-bucket calibration
