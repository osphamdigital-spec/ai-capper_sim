# OPEN ITEMS

## kimi model_p degeneracy -- PARKED, unfixed (2026-07-14)
qwen and opus's model_p degeneracy fixes are applied+committed (pinned 95.8%->27.2% and
85.9%->2.1%). kimi remains degenerate: 85.5% of games pinned at model_p 0/1, its four
scenarios all scale away_exp/home_exp by a common scalar so the winner never flips.
Two authoring-model API attempts failed: (1) file returned as corrupted markdown
(escaped underscores, &#x20; entities) that would not compile; (2) stricter retry
compiled with correct scenario schema keys but used the WRONG entry-function
name/signature (predict(game, features) instead of the required predict_method1(single
dict)) and invented a third non-matching feature manifest instead of reusing the
existing DB-backed one. RESUME REQUIREMENTS for the next attempt: the fix prompt must
(a) pin the exact entry-fn name+signature: def predict_method1(features: dict) -> dict,
(b) paste adapt_kimi()'s exact output feature keys and forbid inventing new ones,
(c) keep the hard scenario/output contract already given, (d) require >=2
opposite-direction asymmetric scenarios driven by a real differential (see
temp/degeneracy_diag.md for the mechanism). The gemini Section 9 is the working pattern.

## Odds source is being retired -- TheOddsAPI replaced by owner-provided script (decided 2026-07-13, not yet implemented)
Owner decision, recorded here for tracking only -- **do NOT implement any odds-source
code change until the owner hands off the replacement script's interface.**

Surfaced during the STEP 2 integrated dry-run: TheOddsAPI returned 0 games for a slate
5 days out (2026-07-17) even though the MLB Stats API schedule already listed 15 games
for that date -- books don't post lines that far ahead, so `fetch_odds.py` (which today
also creates `games.json`, the slate's game list every other fetch script and the
watcher depend on) failed the whole chain to `SLATE NOT READY` purely because odds
weren't posted yet, not because the slate itself was unknown.

**Planned fix (owner-directed):** decouple the slate's game list from odds.
`games.json` will be built from the MLB Stats API schedule directly (which posts
schedules far in advance and is not the constraint). Odds (opening line, line-movement
history, current line near first pitch) will come from a separate owner-provided script,
fetched near T-60 and again near first pitch -- not in the morning `fetch_all.py` chain.
This also directly supports Layer 4's planned opening-vs-current line-movement signal
(`FOUR_LAYER_REAUTHORING_PLAN.md` Step 4), which needs an early snapshot distinct from
the current best-available-line capture at fire.

TheOddsAPI itself is being retired from the pipeline once the owner's script is wired in.

## load_batted_ball_daily.py spray-direction sign convention -- unverified guard, do not loosen (2026-07-13)
`spray_bucket()`'s pull/center/oppo classification depends on an unverified sign
convention (Savant does not publish a pull/cent/oppo field to check against directly
-- see the loader's own module docstring and `verify_spray_direction()`). The loader
guards this at every bulk write by checking known extreme pull hitters (Joey Gallo,
Kyle Schwarber) show `pull_pct` clearly dominant and `oppo_pct` never dominant; it
raises loudly instead of silently loading data with a possibly-inverted sign. This is
the ONE thing in that loader not independently verified against a Savant-native label
-- kept as a known limitation, not fixed here. **Do not widen/relax the guard's
thresholds or add `--skip-verify` to any automated path** to make a run "succeed" --
if the check ever fails, investigate the coordinate/sign logic, don't loosen the gate.

## parse_model_gate() has never honored model-owned gates (found 2026-07-13)
`run_picks.py::parse_model_gate()` expects a `GATE_ML:` / `GATE_TOTALS:` prose
convention that no method doc (v1 or v2) actually uses -- every model has always
fallen through to `FALLBACK_GATE` regardless of what its doc's Section 6/7 (v2) or
equivalent (v1) actually specifies. Not a v2 regression -- this has been true since
the gate-parsing code was written; CLAUDE.md's "model's own gate" description has
never matched behavior in practice.

**Why it's fixable now:** the v2 authoring prompt (`FOUR_LAYER_AUTHORING_PROMPT.md`
Sections 6/7) requires every model to state explicit numeric 3u/1u/LEAN/PASS edge-gate
and totals-gate cutoffs in a fixed format, unlike v1's freeform prose gates. Once all
7 models have v2 docs (currently true for Method 1; Method 2 v2 is authored but
unwired), `parse_model_gate()` could be rewritten to parse that fixed numeric format
instead of guessing at prose.

**Do NOT change gate logic in this commit** -- this is recorded as future work only.
Fixing it now would silently change every model's live gate behavior mid-cutover,
which is out of scope for the M1 v2 wiring being committed here.

## Phase E finding: M1 has NO demonstrable backtested edge yet (2026-07-12)
Four-layer v2 re-authoring, Layer 3 shared calibrator (`scripts/calibrate.py`), walk-forward
over all 5,833 final 2024/2025/2026 games, 6 expanding chronological folds (fold 1 = warm-up,
folds 2-6 evaluated on ~4,860 held-out (game, model) rows each). Results, held-out only:

- **Calibrated Brier ~0.25 and log-loss ~0.69 across ALL 7 M1 models** -- indistinguishable
  from a base-rate ("always predict ~50%") predictor. This is not a calibration failure; it is
  isotonic regression correctly reporting that, once evaluated honestly out-of-sample, none of
  the 7 models' raw win-probability output carries demonstrable real-world skill yet.
- **Raw reliability slope ~0.07-0.11** for kimi/chatgpt/opus/deepseek/glm (weak-but-positive;
  far below the 1.0 a well-calibrated raw signal would show). **gemini and qwen show NEGATIVE
  raw slope** (-0.077, -0.042) -- their raw `model_p` was very weakly anti-correlated with the
  actual outcome on this walk-forward split. Flagged for a closer look later; not treated as a
  wiring blocker since the calibrator neutralizes it safely either way (isotonic can't do worse
  than predicting the base rate).
- **Totals: MAE ~3.56 runs raw, ~3.56-3.58 calibrated** -- essentially no skill, and the linear
  residual correction has almost nothing to fix (consistent with every model's own Section 10
  saying win-prob, not totals, was their primary expected calibration gain).
- Full metrics table: `data/calibration/metrics_report_iso_v1_2026-07-12.json`. Frozen
  calibrator artifacts (identity for any model without one): `data/calibration/{model}_calibrator_iso_v1_2026-07-12.pkl`.

**Bottom line: Method 1, as currently authored, has no demonstrated backtested edge.** The
shared calibrator is wired (Phase E Step 5, `scripts/run_method1_v2.py::apply_calibration`,
applied after Layer 2 / before Layer 4 edge math) so M1 stops being overconfident and stops
looking falsely differentiated, but calibration cannot manufacture skill that isn't there. Any
real edge in this system is expected to come from **Method 2 and/or the consensus layer**, which
are live-shadow-only (not backtestable today -- see FOUR_LAYER_REAUTHORING_PLAN.md §2) and have
not yet been evaluated against real outcomes. Do not treat M1's backtest numbers as validating
the product; they validate only that the pipeline plumbing (features -> scenarios -> Layer B ->
calibration) is leakage-safe and mechanically correct.

## Leakage guard mtime timezone fix (2026-07-07)
`fetch_pitchers.py` and `fetch_team_offense_splits.py` derive a static file's as-of date
from its mtime (`config.assert_no_leakage()`'s proxy, since these files carry no
per-record date column) via `datetime.fromtimestamp(mtime)` -- which used the MACHINE's
LOCAL timezone. The owner is AEST; the canonical slate timezone is US Eastern (CLAUDE.md
TIMEZONE rule). Refreshing a static file in the AEST evening (US daytime/late-game hours)
made its mtime read as the NEXT ET calendar day, so the guard compared a same-ET-day
refresh against `stats_through_date` and hard-failed even though the underlying stats
content was genuinely still leakage-safe. Reproduced live 2026-07-06: 5 static files
refreshed at 2026-07-06 13:32 AEST read as mtime=2026-07-06 under naive local time (>
stats_through_date=2026-07-05, guard fires) but mtime=2026-07-05 23:32 EDT under ET-aware
reading (== stats_through_date, guard passes) -- same files, same timestamps, correct
result once read in the canonical timezone.

Fixed: both scripts now read mtime via `datetime.fromtimestamp(mtime, tz=ET)` (`tz_util.ET`,
the same DST-safe ET handling `stats_through_date` itself already uses) before deriving the
date string. `--skip-leakage-check` (added 2026-07-06 as the immediate unblock for this
exact bug) is kept as a manual, owner-confirmed override for a genuine edge case, but is now
a fallback, not the primary path -- the ET fix should make it rarely needed going forward.

## First full-slate shadow run (2026-07-05) -- real 13-game MLB slate, all clusters fired
scripts/run_lineup_watcher.py ran unattended over a real 13-game slate (CHW@CLE deliberately
excluded -- Chris Murphy absent from the FanGraphs GB/FB export), full pipeline
(fetch_all -> watcher -> M1 local + M2 real Option A API with parallel dispatch + retry now
live -> consensus), all 7 clusters fired, zero unexpected crashes. This clears the last
production-ready gate the PIT@WAS single-game run (below) left open: a real (non-mock),
multi-game, unattended full-slate run. Analyzed with new `scripts/analyze_shadow_run.py`
(read-only, reusable for future slates; kept in repo).

  - **Stage tally (91 = 13 games x 7 models):** m1 91/91 ok, consensus 91/91 ok, m2 78 ok /
    13 failed. All 13 m2 failures are glm (designed: no API entry / no predictor doc --
    tracked in item 4 below). Zero anomalous failures anywhere.
  - **Consensus signal, qwen separated out (item 3):** raw ML cleared 16/91, totals cleared
    15/91 across all 7 models. Excluding qwen (the 6 independent models, 78 pairs): ML
    cleared 4, totals cleared 8. qwen alone (13 pairs, degenerate M1==M2): ML cleared 12/13,
    totals cleared 7/13. Conclusion: qwen's non-independence inflates the raw clear count
    roughly 3x; the true independent consensus signal is thin but non-zero on this slate --
    the gate bets sparingly, not never.
  - **Watch items surfaced, not fixed:** deepseek M2 and glm M1 each hit model_p=1.0 on one
    game (near-degenerate certainty, continues the watch item from the PIT@WAS run below --
    now recurring across models rather than a one-off). 5 of the 6 out-of-[6,13]
    mean_totals cluster on a single game (game_id a2dde9d9...) across multiple models --
    worth checking that game's inputs for a data quirk next time it recurs. Non-independence
    remains isolated to qwen -- no other model showed identical M1/M2 on this slate.

### Grading (2026-07-06) -- three-track grade of the 2026-07-05 shadow slate
`scripts/grade_picks.py` cannot grade this run -- it reads the pre-pivot v3 flat
`picks/{sport}/{date}/picks.json` (one row per model), which was never written under the
JIT layout (`picks/mlb/` has no picks.json for this date). New `scripts/grade_shadow_run.py`
(read-only) reads the actual JIT per-game-per-model files directly (`{model}_m1_pick.json`,
`{model}_m2_pick.json`, `{model}_consensus.json` under `daily/mlb/2026-07-05/{game_id}/`) and
reuses grade_picks.py's leg-grading math (grade_ml_leg/grade_totals_leg/fetch_finals)
unchanged -- no money-path grading logic was reimplemented, only re-driven against a
different file layout. **Correctness spot-check (2026-07-06):** 6 real independent-model
consensus stakes were hand-verified against the same MLB Stats API finals the grader uses
(DET@TEX kimi ML 3u, MIN@NYY chatgpt ML 1u, PHI@KC kimi ML 1u, PHI@KC deepseek Over 9.5 1u,
STL@CHC opus Over 8.0 1u, SF@COL deepseek Over 13.0 3u) -- all 6 hand-derived win/loss/push
results matched the grader's recorded result exactly. Grader trusted.

  - **Per-track summary (all 13 games final, 91 game x model pairs, CLV unavailable --
    see below):**
    - M1: kimi +6.2u (+11.6% ROI), gemini +4.1u (+6.4%), qwen +3.0u (+11.9%), opus -2.5u
      (-6.2%), deepseek -2.8u (-4.6%), glm -5.6u (-28.1%), chatgpt -8.6u (-21.0%).
    - M2: qwen +3.0u (+11.9%), gemini +1.7u (+10.3%), chatgpt +1.3u (+6.7%), kimi -0.3u
      (-1.3%), opus -2.7u (-11.8%), deepseek -5.6u (-10.7%). (glm has no M2 -- no API entry,
      item 4.)
    - Consensus (per model, priced at Method 1's fire price -- see caveat below): opus
      +0.9u (+90.9%, n=3), kimi +1.7u (+42.0%, n=3), gemini +0.0u (n=1, LEAN only),
      deepseek -1.0u (-25.0%, n=2), chatgpt -1.0u (-100%, n=3). qwen +3.0u (+12.4%, n=19)
      reported separately, quarantined as degenerate (below).
  - **Consensus excluding qwen (the real independent-predictor signal):** W=4 L=7 P=1,
    units_net=+0.6u, roi=+5.9%, n=12 graded legs (matches the 4 ML + 8 totals clears counted
    in the shadow-run analysis above). **Explicitly flagged as too small a sample to be
    signal -- this is the first real data point on the consensus system, not a result.**
  - **qwen consensus quarantined as degenerate:** W=9 L=10 P=0, +3.0u, +12.4% ROI, but M1==M2
    for qwen (item 3) so its "agreements" are not independent two-predictor signal -- kept
    out of the pooled consensus number above, tracked on its own.
  - **CLV: unavailable for every row on this slate.** All 13 games were already Final and
    off TheOddsAPI's live board before any closing_odds.json could be captured for them (the
    slate finished hours before grading ran the next day) -- no line was fabricated or
    approximated to fill the gap. Root cause: `fetch_closing_odds.py` exists and works
    (fork of fetch_odds.py, writes `daily/{sport}/{date}/{game_id}/closing_odds.json`) but is
    **not wired into anything** -- confirmed zero references to it in `run_lineup_watcher.py`
    or `run_picks.py` (grepped clean). A watcher-integrated per-game closing capture (fire
    once near each game's first pitch, dedup via a small ledger like `_fired.json`) was
    proposed and deliberately deferred -- moot for this already-finished slate, build before
    the next live one so it doesn't lose the closing window again.
  - **Method caveat:** consensus legs have no price of their own (consensus.py compares only
    model_p/mean_total, never market data) -- graded here using **Method 1's fire-time price**
    (M1 fires first, at T-60) per owner decision. Consensus ROI numbers above are therefore
    **not directly comparable** to M1's or M2's own ROI, which each use their own fire price.

## Real end-to-end smoke test (2026-07-04/05) — first full watcher run with live M2 API
scripts/run_lineup_watcher.py run unattended, real slate (PIT@WAS), full 7-model roster,
real Option A API dispatch (kimi/chatgpt/opus/deepseek, no --mock-m2-api), from lineup-poll
through WATCHER COMPLETE. Confirmed working end to end for the first time: fetch_all ->
lineup poll/confirm -> T-60 fire -> M1 local (7/7) + M2 (4 real API + 2 local Option B +
1 legible glm failure) -> consensus (7/7) -> unified ledger, clean exit, zero unhandled
crashes at the watcher level. Every real API response validated with ZERO NORMALIZE/WARN
lines. Follow-ups surfaced, not fixed:

  - **Serial Option A latency.** 4 real API calls ran one after another inside a single
    fire_cluster() call (kimi/chatgpt/opus/deepseek) — practical for a 1-game smoke test,
    not for a real multi-game slate. Needs parallel dispatch (threading/asyncio around
    dispatch_model() for the 4 Option A models) before this is usable on a real night's
    slate. Not built.
  - **Watch for near-degenerate model_p.** deepseek's M2 response this run scored
    model_p=0.9948 (all-but-one-scenario team_a win) — not fully 1.0 like an earlier
    isolated smoke test, but still extreme. Keep watching real M2 responses for a pattern
    of near-certain win probabilities; if it recurs across multiple real games it may
    indicate a prompt/doc calibration issue worth a dedicated look, not a one-off.
  - **chatgpt Method 1 crash — real bug, reproduced independently.**
    `TypeError: unsupported operand type(s) for /: 'str' and 'int'` inside chatgpt's
    Section 8 `starter_share` function. Root cause: `context.pitcher_away/home.innings_pitched`
    comes back from the MLB Stats API as a STRING (e.g. `"102.2"`), and
    `run_method1_local._starter_block()` passes it straight into `starter.ip` with no cast
    to float (`"ip": real.get("innings_pitched", 0.0) or 0.0` — a truthy non-empty string
    passes straight through unmodified). chatgpt's doc is the only one of the 7 that does
    direct arithmetic on `starter.ip`, so it's the only one that crashes on it; the other 6
    never touch it numerically. Caught cleanly (chatgpt's `m1` marked `failed` in the
    ledger, `m2`/`consensus` still ran independently — fault isolation worked as designed).
    Compounding note for the fix: MLB's innings notation (`"70.2"` = 70⅔ innings) is not
    valid decimal to begin with — a naive `float()` cast would silently produce a wrong
    value (70.2 instead of ~70.667) — the real fix needs a proper innings-string parser in
    `_starter_block()`, not just a type cast. Not fixed here.
  - **qwen M2 non-independence reproduced live** (already tracked as item 3 below): M1 and
    M2 again produced byte-identical model_p=0.6818 / mean_total=9.266 on this real game,
    confirming the earlier 3-fixture finding still holds under a real live fire.

## LIVE-FIRE WIRING (two-predictor pivot, current as of 2026-07-02) — start here

### 1. M1 DATA GAP (2026-07-05: all fields now REAL — see caveats before declaring done)
Today's fetch pipeline previously did not produce, or produced under a different
name/shape, several fields docs/INPUT_CONTRACT.md defines. `scripts/run_method1_local.py`'s
`build_fire_payload()` neutral-defaulted every one of these rather than fabricate a
number. A source map + sequencing plan was approved 2026-07-03 (real data over
approximation for every open sub-decision — extra API calls are cheap relative to a
real-money model), built field-by-field across 5 slices. **Full-chain smoke test
2026-07-05 (real fixture, all 5 fetch scripts run in the correct order) showed
`[M1 WARN] ... 0 fields neutral-defaulted` — every INPUT_CONTRACT field this runner
populates is now real, none neutral-defaulted, on that fixture.** Per-field history:

  - **park_factor_runs / park_factor_hr — REAL, joined 2026-07-03.**
    `scripts/fetch_park_factors.py` (new) joins `data/mlb/park_factors_all.txt`
    (parsed by the existing `parse_park_factors()` in fetch_method2_bundle.py,
    reused not rewritten) into `context.park`, home-team keyed via an explicit
    verified name->nickname map (not a naming heuristic). Static/multi-year
    source, exempt from the leakage check by construction (see item below).
  - **bullpen_ip_last_3d / bullpen_ip_last_7d / pen_era / pen_fip — REAL,
    joined 2026-07-03.** `fetch_bullpen.py` widened its boxscore lookback
    from 4 to 7 days (IP_LOOKBACK_DAYS) and now tracks real per-appearance
    innings (previously only pitch counts, for the taxed-flag logic), summed
    into exact 3-day/7-day team IP totals. `pen_era`/`pen_fip` come from a NEW
    real per-team call (`get_team_bullpen_season_stats()`,
    `stats=statSplits&group=pitching&sitCodes=rp` -- verified live, real
    season ERA/IP/HR/BB/IBB/K for the reliever-only split), FIP computed via
    the standard formula with the real HR/BB/IBB/K/IP inputs (FIP_CONSTANT is
    the one approximation, flagged in code -- a standard constant, not derived
    from this season's full league totals). The dated boxscore appearance
    records are checked with `config.assert_no_leakage()` before aggregation
    (belt-and-suspenders -- the query window already only spans days before
    the slate, but the shared check is exercised here regardless).
    `build_fire_payload()` reads real values from context.bullpen_away/home if
    present, neutral fallback per-field otherwise (mirrors the park-factor
    pattern); `available` is only True once ALL FOUR real fields landed for
    that team.
  - **wrc_plus, team_woba, team_iso, team_k_pct, team_bb_pct, vs_hand — REAL,
    joined 2026-07-05.** New `scripts/fetch_team_offense_splits.py`
    PA-weighted-aggregates splits_home.txt + splits_away.txt (team's full
    profile) and splits_vs_LHP.txt / splits_vs_RHP.txt (vs_hand, keyed to the
    OPPOSING starter's confirmed hand for that game) via the existing
    `parse_splits()` in fetch_method2_bundle.py (reused, not rewritten;
    already applies the MIN_PA=25 floor + sane-range validation). Joins into
    `context.team_away/home` — the block fetch_teamstats.py already owns —
    rather than a new context key, since it's the same team-offense data
    domain. Multi-team-traded players ("2 Tms"/"3 Tms" rows) are excluded
    automatically (never match a real team abbreviation). Leakage: these
    split files carry NO per-record date field (verified — header has no
    date/timestamp column), so file mtime is used as the as-of proxy, run
    through the SAME shared `config.assert_no_leakage()` (a single-record
    `{"date": mtime}`) — hard-fails if mtime > stats_through_date. This
    guarantees the file wasn't modified same-day-or-later relative to the
    slate; it does NOT independently prove the underlying stats themselves
    stop before that date (no per-record date exists inside the file to
    check) — flagged, not assumed. Verified live 2026-07-05 (real SD@CHC
    roster data): away wRC+=89.9, home wRC+=110.3, vs_hand correctly keyed to
    each side's actual opponent-pitcher hand; leakage assert proven to raise
    on an injected pre-file-mtime cutoff and pass cleanly otherwise;
    neutral-field count dropped 35→23 (12 fields: 6×2 teams) in a real join;
    flowed into a real kimi Method 1 pick.
  - **starter k_pct, bb_pct, hr9, gs, gb_pct, days_rest — REAL, joined
    2026-07-05.** k_pct/bb_pct/hr9/gs come from the SAME MLB Stats API
    `/people/{id}` response `fetch_pitchers.py` already calls for era/fip --
    just not previously extracted (`battersFaced`, `gamesStarted` were sitting
    unused in the response). k_pct/bb_pct are real TBF-based percentages
    (strikeOuts/battersFaced, baseOnBalls/battersFaced), not the K/9-BB/9
    static-file approximation. hr9 = real homeRuns/inningsPitched. gb_pct is a
    real direct join from pitchers_season_ld_gb_fb.txt (parsed via the
    existing `parse_pitchers()` in fetch_method2_bundle.py, reused not
    rewritten; leakage checked via file mtime through the same shared
    `config.assert_no_leakage()`, same situation as the splits files --
    no per-record date inside the file). days_rest is a NEW real call
    (`fetch_days_rest()`, one extra `stats=gameLog` request per starter,
    scanning for their most recent real start before slate_date -- None only
    on a genuine debut, never fabricated). `run_method1_local.py`'s
    `_neutral_starter()` renamed to `_starter_block()` now that it's no
    longer neutral-only. Note: `gs` was not previously tracked in the
    neutral-field instrumentation at all (an omission, not a real field) --
    now tracked correctly, so the "35 baseline" figure from earlier slices
    undercounts by 2 (the gs slots) relative to a from-scratch recount;
    the field-drop deltas reported per slice are still internally consistent.
    Verified live 2026-07-05 (real TEX@CLE probable starters MacKenzie
    Gore/Joey Cantillo): k_pct=25.26/23.61, bb_pct=9.9/10.83, hr9=0.79/1.26,
    gs=17/17, gb_pct=37.1/41.4, days_rest=6/5 -- all real, cross-checked by
    hand against the raw API response (97 K / 384 TBF = 25.26% exactly).
  - **weather.wind_speed_mph / wind_effect / available — REAL, joined
    2026-07-04.** fetch_weather.py's `wind_mph` field renamed to
    `wind_speed_mph` (INPUT_CONTRACT naming). New `wind_effect_label()`
    combines already-fetched wind_to_deg/wind_from_deg with the existing
    CF_BEARINGS table into out_to_lf/cf/rf, in_from_lf/cf/rf, cross, or calm
    (this module's own documented 45°/135° angular split + 6mph calm
    threshold — flagged as a reasonable convention, not an external
    standard). No new fetch. These are fire-time FORECAST values (Open-Meteo's
    forecast for the game's start hour), not historical stats — the leakage
    rule (config.assert_no_leakage) does not apply; there is no
    stats_through_date cutoff for a forecast of a game that hasn't happened
    yet. `build_fire_payload()` reads real values if `context.weather` has
    them, neutral (calm/0mph/unavailable) fallback otherwise. Verified live
    2026-07-01: SD@CHC real SW wind (13.3mph, wind_to=44°) vs Wrigley's
    verified CF bearing (43°) correctly computed `out_to_cf`
    (wind_cf_angle_deg=1° — textbook "wind blowing out at Wrigley").
  - runs_per_game (<- rs_per_game) and starter era/fip/hand/ip ARE real, fetched,
    and used as-is (direct renames only, no substitution).
  - stats_through_date bug FIXED 2026-07-03: was hardcoded to slate_date itself;
    now correctly slate_date - 1 per the INPUT_CONTRACT leakage rule.
  - Shared leakage helper BUILT 2026-07-03: `config.assert_no_leakage(records,
    stats_through_date, date_key)` — hard-fails if any dated record exceeds the
    cutoff. Every future join (bullpen, team-stat aggregation) must use this,
    not a duplicated per-script check. Static multi-year tables (park factors)
    are exempt by construction, not by a per-record date check.

**All fields real as of 2026-07-05 (single-fixture smoke test) — still NOT
declared production-ready.** Two things remain outstanding before that
declaration: (1) a real (non-mock) end-to-end watcher run across a full live
slate — every verification so far has been single-fixture/single-game, run
manually, joins invoked in a hand-picked order; the integrated
`run_lineup_watcher.py` flow calling all 5 fetch scripts + Method 1 + Method 2
+ consensus, unattended, across a real multi-game slate has not been proven.
(2) A real (non-mock) Option A Method 2 API smoke test — Method 2's live API
dispatch (kimi/chatgpt/opus/deepseek) has only been exercised via
`--mock-m2-api`; no real API call has been fired through the integrated path.
Only remaining permanently-neutral field: `doubleheader` (always 0, real
detection not built — low priority, rare/edge case).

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

## Fetch orchestration follow-ups (2026-07-06 -- logged when scripts/fetch_all.py was built)
`scripts/fetch_all.py` runs the pre-slate fetch chain once, standalone, before the watcher
starts (fetch_odds -> teamstats/pitchers -> team_offense_splits -> park_factors/bullpen/
weather/umpires). Two things deliberately NOT built as part of that:

  - **Mid-day refresh.** Most fields it populates are stable through the day, but probable
    pitchers and weather forecasts can change (scratches, updated forecast). A lighter
    refresh -- re-run fetch_pitchers.py -> fetch_weather.py shortly before each cluster
    fires, and re-run fetch_team_offense_splits.py only if the probable pitcher actually
    changed (it needs the opposing starter's hand for vs_hand) -- would keep those two
    signals current without re-running the full chain. Not built; author only if drift is
    observed to matter in practice.
  - **fetch_lineups.py looks orphaned.** run_lineup_watcher.py has its own inline
    fetch_confirmed_lineups()/update_lineups_in_games() that already polls the MLB API and
    writes context.lineups directly -- nothing currently calls the standalone
    fetch_lineups.py script. Needs an owner decision: delete it, or confirm it still serves
    a standalone/manual use case worth keeping.

### Readiness gate tolerates gs==0 starters -- accepted signal gap (2026-07-06)
Diagnosed on the 2026-07-04 live dry run: 2/15 games failed the gate on Brendan Beck
(gs=0 this season -- his only MLB innings so far were in relief) and Hunter Greene (0
MLB stats this season at all -- rostered under a minor-league affiliate per the schedule
hydrate, first start back from a rehab/minors stint). Neither is a fetch/join bug --
`gb_pct` (pitchers_season_ld_gb_fb.txt) has no row for either name at all, and
`days_rest`'s gameLog scan correctly finds no qualifying prior START. `classify_unexpected()`
in scripts/fetch_all.py now also treats a side's starter.*/offense.vs_hand fields as
expected-neutral when that side's REAL context.pitcher_away/home.gs is 0 or missing
(checked on raw context, not the payload, which defaults gs to 1 when neutral) --
smoke-tested 2026-07-06: the Beck/Greene games now pass, and an injected fake gap
(gb_pct nulled on a real 17-start pitcher) still correctly fails the gate.

Accepted tradeoff: Method 1 will fire on league-average-defaulted starter stats
(era/fip/k_pct/bb_pct/hr9/gb_pct/days_rest all neutral) for any debut/callup/
rehab-return starter, rather than blocking the whole slate on one game. This is a
real per-game signal gap (that one game's pick is less informed than the rest of the
slate), traded off deliberately so a single thin-sample starter can't halt every
other game's real-money picks. Revisit only if this turns out to correlate with a
specific loss pattern in shadow-mode/graded data.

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

## Multi-book feed (RESOLVED 2026-07-04)
Best-available-line source at fire is The Odds API (oddsapi) — carries latest odds
across multiple books. Owner-confirmed; this is the source, not a placeholder.

## api_model_settings.json
Still has a grok entry (left as-is). Decide: trim to active 7-model roster, or keep as
historical superset.

## Bankroll unit value (RESOLVED 2026-07-04)
$10,000 flat per model; 1 unit = 1% = $100 (1u=$100, 3u=$300). Owner-confirmed.
temp/build_bankroll.py (V2 repo, reference only) already uses this exact convention
--- `unit_base_usd` (default $100 per its own docstring: "1 unit = unit_base_usd,
default $100"), config-driven not hardcoded, with a standard to-win American-odds
dollar conversion (_bet_dollars()). Checked 2026-07-04: its unit math matches
1%/$100 with no discrepancy. Still reference only -- not wired into this repo's
build; do not copy blindly if/when a bankroll builder is actually implemented here.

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

## Watcher mid-day stuck-pending detector (DEFERRED)
2026-07-07 incident: fetch_pitchers.py crashed on the leakage guard, leaving
mlb_game_pk unset for all 16 games; run_lineup_watcher.py's confirmed-gate
(~989-994) hard-requires mlb_game_pk to join to the MLB lineup API, so every
game stayed stuck at "pending" all day even though the MLB API itself reported
16 games with lineups posted -- zero picks fired, with no loud signal until
after the fact. Two fixes were applied for this (fetch_pitchers.py now prints
a loud mlb_game_pk match summary + always writes a persistent per-date log;
fetch_all.py's readiness gate now blocks SLATE READY if any game is missing
mlb_game_pk). Deferred: the watcher itself does not detect this pattern mid-day
-- e.g. N consecutive polls with 0 confirmed while the MLB API's confirmed-count
is > 0 for the same slate. Would surface the incident hours earlier if the
readiness gate is ever skipped or the field is cleared after a successful gate
pass. Not built now -- upstream fix (readiness gate) should prevent recurrence;
revisit only if this pattern recurs despite the gate.
