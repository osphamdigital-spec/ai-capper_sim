# AI CAPPER SIM — LEARNINGS LOG

Add an entry whenever something is discovered or fixed. Never delete entries.

---

**2026-06-24** | carryover from ai-capper_v2
Windows cp1252: ASCII-only in print(); UTF-8 fine in file output.

**2026-06-24** | carryover from ai-capper_v2
FanGraphs = static files only (Cloudflare Turnstile blocks automated access); never add live FanGraphs calls.

**2026-06-24** | carryover from ai-capper_v2
FanGraphs↔games.json team abbr divergence: AZ/ARI, KC/KCR, SD/SDP, SF/SFG, TB/TBR, WAS/WSN — remap at load.

**2026-06-24** | carryover from ai-capper_v2
Odds API: reject prices outside -3000..+3000 at fetch.

**2026-06-24** | carryover from ai-capper_v2
MLB API status: map "Game Over" + "Completed Early" → final, not just "Final".

**2026-06-24** | carryover from ai-capper_v2
Strict output format or parser dies: warn models that deviation loses their pick.

**2026-06-24** | carryover from ai-capper_v2
PYTHON path machine-specific (3.12 for pybaseball) — set constant per machine.

**2026-06-24** | carryover from ai-capper_v2
Post-mortem integrity gate: counts.games==0 → skip post-mortem (anti-fabrication).

**2026-06-24** | carryover from ai-capper_v2
All fetch/grade steps must be idempotent; dedup via _fired.json.

**2026-06-25** | discovered build step 3 (build_prompt.py) — RESOLVED
bat_hand was absent from games.json lineup order objects. Fixed: fetch_lineups.py
parse_player_list() now extracts batSide.code from the MLB Stats API player object and writes
bat_hand ("L"/"R"/"S") into each lineup entry. build_prompt.py renders it as [L]/[R]/[S]
inline with each batter. Field is absent only if the API omits it for a player.

**2026-06-25** | discovered build step 3 (build_prompt.py) — RESOLVED
umpire.called_strike_tendency was absent from games.json. Fixed: fetch_umpires.py now calls
UmpScorecards API (/api/umpires) after resolving the umpire name and writes
called_strike_rate and called_strike_z_score into the umpire block. League baseline:
avg=0.1385, std=0.0095 (2022-2024). z>0 = bigger zone (pitcher-friendly); z<0 = smaller zone.
Fails silently if UmpScorecards is unreachable — name/status preserved either way.

**2026-06-25** | discovered build step 5 (run_picks.py)
The O/U line number lives at odds.current_snapshot.total.line (fallback
opening_snapshot.total.line), NOT at odds.best_available.total.over.price — that field holds
the American price (e.g. 102) for the best Over, not the line (e.g. 7.5). best_available.total
has prices only, no line. Any code needing the totals line must read it from the snapshot.
run_picks.py and build_prompt.py both do this.

**2026-06-25** | build step 6 (grade_picks.py) — RESOLVED
The v3 pick schema originally captured the totals O/U line but not the over/under PRICE
at fire, so totals payout had to be graded with a proxy (games.json best_available at grade
time, fallback -110). Fixed: run_picks.py build_pick now captures totals_over_price and
totals_under_price from odds.best_available.total.{over,under}.price at fire. grade_picks.py
totals_price() prefers the fire-captured price, then games.json best_available, then -110.
ML payout was never affected (ml_price was always captured). CLV remains ML-leg only
(closing totals price is captured by fetch_closing_odds but fire totals CLV is not computed).

**2026-06-25** | build step 5 (run_picks.py) — gate convention
run_picks.py executes each model's gate via a machine-readable line appended to its method doc:
  GATE_ML: 3u>=X 1u>=Y lean>=Z        (edge in PERCENTAGE POINTS)
  GATE_TOTALS: 3u>=A 1u>=B lean>=C     (edge in RAW RUNS, mean_total - line)
Prose gates are never auto-parsed (mis-staking risk); if the structured line is absent the
fallback universal gate applies (ML 7/4/1.5, totals 1.5/1.0/0.5) and gate_used="fallback".
LIMITATION: the structured line encodes BASE edge cutoffs only. Secondary conditions in the
method docs — FLB deductions, consensus/sweep upgrades, model_p floors, price ceilings,
key-number and weather downgrades — are NOT yet executed by run_picks. Two unit conversions
baked into the appended lines: kimi bets no 3u totals (encoded 3u>=99, unreachable); grok
defines totals edge as % of line, converted to raw runs at a nominal 8.5 line (6.5/3.8/2.2%
-> 0.55/0.32/0.19 runs).

**2026-06-30** | build step 2 (method-authoring) — opus "WINDWARD" fix
opus v1 had model_p flat at ~0.82 regardless of edge size: three of five scenario archetypes
always resolved winner to sign(Ea-Eb), so gap magnitude had no effect. Fixed in v2 with a
continuous tanh weight-tilt + staggered winner thresholds on the symmetric paths. Verified:
model_p smooth and monotonic 0.50→0.94 across a gap sweep, 9 fixture configs, 5000-game fuzz
all pass, dispersion gate fully live (OK/CAP/PASS all reachable in correct direction).

**2026-06-30** | build step 2 (method-authoring) — glm 4-round fix cycle
R1: falsely declared Option A while running fixed arithmetic; model_p stuck at {0,1} (degenerate
symmetric scenarios); inflated totals (mean ~11.9 vs realistic ~9); near-dead dispersion gate.
R2: fixed Option B/model_p/totals but introduced INVERTED dispersion verdict (high variance
labelled OK) plus tie/winner-flag rounding bug (~1% of games).
R3: fixed direction + ties but PASS was structurally unreachable (offset SD capped below threshold).
R4: widened offset spread; PASS now fires correctly. Final verified spread over 6000 fuzz games:
OK 1409 / CAP 3020 / PASS 1571; 0 hard-rule failures; model_p monotonic 0.50→1.00.
Recurring root causes now documented in docs/archive/REAUTHORING_PROMPT.md "COMMON FAILURE
MODES" (v1 authoring prompt, retired 2026-07-13 when Method 1 flipped to v2 -- superseded by
docs/methods/FOUR_LAYER_AUTHORING_PROMPT.md; historical note preserved as-is above).

**2026-06-30** | build step 2 (method-authoring) — glm dispersion watch item (not a defect)
glm's dispersion gate keys off winner-margin variance, so it kills/caps the closest games —
including their totals bets — even though its stated edge is weather-driven totals. Contract-
compliant by design (model's own choice); passes review clean. Worth checking against real ROI
once data exists, per the "models spot their own patterns" calibration rule.
