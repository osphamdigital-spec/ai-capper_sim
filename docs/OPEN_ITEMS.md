# OPEN ITEMS

## LIVE-FIRE WIRING (two-predictor pivot, current as of 2026-07-02) — start here

### 1. M1 DATA GAP — BLOCKING for real-money firing
Today's fetch pipeline does not produce, or produces under a different name/shape,
several fields docs/INPUT_CONTRACT.md defines. `scripts/run_method1_local.py`'s
`build_fire_payload()` neutral-defaults every one of these rather than fabricate a
number (owner-approved 2026-07-02), which means **live Method 1 runs on a materially
thin dataset until a real fetch-and-join step is built**:
  - bullpen_ip_last_3d / bullpen_ip_last_7d, pen_era, pen_fip — NOT FETCHED
    (fetch_bullpen.py produces a closer/taxed-reliever structure, not IP counts)
  - park_factor_runs / park_factor_hr — NOT JOINED
    (fetch_method2_bundle.py parses the static park-factor files, but only into
    Method 2's bundle, never into games.json/context for Method 1 to read)
  - wrc_plus, team_woba, team_iso, team_k_pct, team_bb_pct, vs_hand — NOT FETCHED
  - starter k_pct, bb_pct, gb_pct, hr9, days_rest, gs — NOT FETCHED
  - weather re-encoding: fetch_weather.py has wind_mph/wind_dir; INPUT_CONTRACT
    needs wind_speed_mph/wind_effect (out_to_lf / in_from / calm etc.) — different
    encoding, not a rename — NOT FETCHED
  - runs_per_game (<- rs_per_game) and starter era/fip/hand/ip ARE real, fetched,
    and used as-is (direct renames only, no substitution)
**Not production-ready for real money until this fetch-and-join step exists.**

### 2. M2 input adapter (gemini flat-key + SIERA<-fip)
gemini's Method 2 doc declares flat, differently-named input keys (`away_lineup_wrc`,
`home_starter_siera`, `park_factor`, `{away,home}_bp_fatigue_ip`) instead of the
`team_a`/`team_b`/`park`/`weather` shape every other doc uses, and references SIERA
where the contract only carries `fip`. The adapter translating fire-time payload ->
gemini's expected shape lives in the M2 local-exec runner (never inside the frozen
doc) — same rule as item 1's translator. qwen needs no adapter (already matches the
shared shape).

### 3. qwen M2 non-independence
qwen's Method 2 doc produced byte-identical model_p/mean_total to its own Method 1
doc on all 3 test fixtures (2026-07-01) — it's team-level only, doesn't use any
lineup-level fields despite being told they're in scope. Architecturally permitted,
but neutralizes qwen's consensus gate specifically. Watch its agreement rate in
shadow-mode data; a targeted re-authoring pass may be warranted later.

### 4. glm — no Method 2 API entry
glm has no entry in docs/api_model_settings.json (model_id/api_key_env/base_url/
max_tokens/thinking all unconfirmed) — dispatch_model() raises a legible error, and
glm's Method 2 leg fails cleanly per game (caught, logged, never crashes the
cluster). glm's Method 1 leg is unaffected — it has a Section 8 doc and runs
locally like the other 6, no API needed.

## STEP 3 BLOCKER — Transport seam (historical, pre-pivot; resolved by the live-fire wiring above)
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
