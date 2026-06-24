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
