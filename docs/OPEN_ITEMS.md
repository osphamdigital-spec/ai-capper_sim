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

## Method 2 — directional read (v3, DEFERRED — do not build yet)
Re-fire all six gates with a uniform lineup_favors field in {TEAM_A, TEAM_B, NONE},
quoted exactly in the authoring prompt, defined as: which side does the lineup data
favor INDEPENDENT of method1_pick.side (not just "did the lineup confirm or deny the
existing bet"). This enables post-mortem to grade the lineup's directional call against
the actual result, not just verdict-vs-method1-loss. Author only if shadow-mode data
shows the verdict x outcome correlation is promising — i.e. don't pay for the richer
measurement until the cheap shadow block justifies it. The audit (2026-06-30) found six
different lean vocabularies (kimi keep/trim/abandon; chatgpt none/<side>; opus prose;
gemini stay/reduce_risk/abort; deepseek support/mild_concern/contradiction; qwen raw
side passthrough) confirming that lineup_lean as currently authored cannot be parsed.

## Method 2 bundle — PA floor + sane-range contract (RESOLVED)
fetch_method2_bundle.py applies a PA floor THEN a two-tier sane-range check.

  PA FLOOR (MIN_PA = 25, per-player splits only):
  parse_splits() drops rows with PA < 25 before any validation. Small-PA splits are
  noise for platoon reads and produce legitimately-extreme stats (wOBA > 1, wRC+ > 400)
  that would otherwise require widening the hard-reject bounds — defeating their purpose.
  Pitcher and team-aggregate parsers are unaffected (different grain / no PA column).
  Each file prints a one-line drop count: [PA floor] {file}: dropped N rows with PA < 25.

  HARD REJECT (build abort, applied after PA floor):
  Structurally impossible for a ≥25-PA sample — signal a parse or corruption error.
    wOBA/AVG/OBP    in [0, 1]       |  BB%, K%, SwStr%  in [0, 100]
    wRC+            in [-100, 400]   |  xFIP, SIERA      in [0, 15]
    ERA             in [0, 30]       |  IP, PA            >= 0
  Violation aborts the build, naming the file and row. Do NOT widen these bounds if
  they trigger — that is the signal to investigate the row.

  WARN-AND-KEEP: statistically extreme but within hard bounds. Soft bounds in
  SOFT_WARN dict. Logged as [WARN]; row kept; gates treat absent data as neutral.

Both tiers + the PA floor are documented identically here and in the
fetch_method2_bundle.py module docstring. Keep them in sync.

## Method 2 bundle — Savant name-column fix (RESOLVED)
Baseball Savant expected-stats CSV starts with a UTF-8 BOM (U+FEFF) and uses
"last_name, first_name" as the combined name column (not "player_name"). Fix applied
in fetch_savant_woba(): strip BOM, look up "last_name, first_name", normalise to
"First Last" order. 2026 data confirmed indexed (583 rows, HTTP 200).
