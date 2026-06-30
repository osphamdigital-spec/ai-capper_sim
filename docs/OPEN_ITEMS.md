# OPEN ITEMS

## STEP 3 BLOCKER — Transport seam (start here)
build_prompt.py MODEL_TRANSPORT dict has all 7 entries commented out. No JIT pipeline
can fire until a model can be called. Decision needed: native per-provider SDKs vs. a
single gateway. Read build_prompt.py fire()/assemble_prompt() seam before proposing —
no over-engineering, Mark wants minimum viable.

## After transport is unblocked
- Step 4: trigger fork — fire on confirmed lineup (JIT), not a confirm-check watcher
- Step 5: JSON scenario parser — schema validate → math → obey dispersion_verdict → apply model's own gate
- Step 6: grade/CLV — reuse from v2; fetch_odds.py post-first-pitch
- Step 7: post-mortem — raw per-bucket numbers only; no verdicts/fixes; models self-correct

## Structured gate-line format
kimi, opus, chatgpt have secondary gate logic (FLB deductions, consensus/sweep upgrades,
model_p floors, price ceilings, key-number/weather downgrades) in prose only — not yet
auto-parsed by run_picks.py. Revisit once transport is unblocked.

## GLM API (blocks glm firing)
GLM (GLM 5.2) API connection not yet set up — model_id, api_key_env, base_url, max_tokens,
and thinking on/off are all unconfirmed. build_prompt.py raises NotImplementedError if glm
is requested. Do not fire glm until this is resolved.

## Backtest data
Paid service, not yet sourced. Never fabricate or reconstruct lines. Defer until a desk
shows win-prediction accuracy > ~54%.

## Multi-book feed
Best-available-line source/API at fire — not yet confirmed.

## api_model_settings.json
Still has a grok entry (left as-is). Decide: trim to active 7-model roster, or keep as
historical superset.

## Bankroll unit value
$10k flat per model. Unit = 1% ($100)? — not yet confirmed.
