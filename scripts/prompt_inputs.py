#!/usr/bin/env python3
"""
prompt_inputs.py  --  Rich Method 1 inputs parsed from a slate prompt.md block.

The first backtest fed Method 1 only runs/game + starter ERA/FIP/hand, leaving
every other INPUT_CONTRACT field neutral-defaulted. But the captured prompt.md
slates actually carry the richer signals the model scenario functions were
written to use. This module extracts them per game so the backtest can feed
Method 1 the way the live engine is meant to be fed:

  * offense.wrc_plus   -- team wRC+ vs the OPPOSING starter's hand (platoon).
                          This is the single highest-value contextual field and
                          was previously stubbed at league-average 100.
  * offense.vs_hand    -- {split_vs, available} flagged real when the platoon
                          line was found.
  * bullpen.pen_era    -- mean ERA of the team's listed available-ish relievers
                          (a real proxy; the prompt lists per-reliever ERA but no
                          relief FIP or clean as-of-date relief IP, so pen_fip and
                          the IP fields stay neutral and available=False).
  * starter.ip, gb_pct -- real innings + groundball% from the SP line.
  * weather.temp_f     -- real game-time temperature.
  * park factors       -- real (already carried in the flat dataset too).

Everything not found stays None so build_fire_payload / _*_block apply their
documented neutral fallback -- we never invent a value (same discipline as the
rest of the pipeline).

Returned shape per game, keyed (away_abbr, home_abbr):
  {
    "away": {"wrc_plus","vs_hand_split","pen_era","sp_ip","sp_gb_pct"},
    "home": {...},
    "temp_f": float|None,
    "park_factor_runs": float|None, "park_factor_hr": float|None,
  }
The caller merges these into the games.json-shaped context.
"""

import re
from pathlib import Path

# Header:  "GAME 3: DET @ TEX  4:06 PM ET  Globe Life Field"
RE_GAME_HDR = re.compile(r"^GAME\s+\d+:\s+(\w+)\s+@\s+(\w+)\s+.+?ET\s{2,}.+?\s*$")

# Platoon:  "  vs_RHP: wRC+:131(REG,n=9) ..."  /  "  vs_LHP: wRC+:126(AGG) key:..."
# Label hand = the OPPOSING starter's hand; value = that team's wRC+ vs it.
RE_PLATOON = re.compile(r"vs_(RHP|LHP):\s*wRC\+:\s*(-?\d+)")

# Bullpen team header:  "BULLPEN -- PIT"
RE_PEN_HDR = re.compile(r"^BULLPEN\s*--\s*(\w+)")
# Reliever line ERA:  "  Closer: Pete Fairbanks (R) -- 6.75 ERA, 32.2% K%, ..."
RE_PEN_ERA = re.compile(r"--\s*([\d.]+)\s*ERA")

# SP line:  "  Away: ... 102.2IP | ... BB-profile LD%:.. GB%:44.8% .."
RE_SP_LINE = re.compile(r"^\s*(Away|Home):")
RE_SP_IP = re.compile(r"([\d.]+)IP\b")
RE_SP_GB = re.compile(r"GB%:([\d.]+)%")

# Weather temp:  "  wx:76.1F ..."  or  "WEATHER 76F ..."
RE_TEMP = re.compile(r"(?:wx:|WEATHER\s+)(-?[\d.]+)\s*F")

# Park (two formats):
RE_PARK = re.compile(r"Park factor:\s*(\d+).*?HR:\s*(\d+).*?Runs:\s*(\d+)")
RE_PARK2 = re.compile(r"^PARK .*?:\s*factor\s*(\d+).*?HR\s*(\d+).*?Runs\s*(\d+)")

# Innings notation "102.2" = 102 + 2/3 innings (MLB's own string form).
def _ip_to_dec(s):
    try:
        whole, _, frac = s.partition(".")
        return int(whole) + (int(frac) / 3.0 if frac else 0.0)
    except Exception:
        return None


def parse_rich(prompt_path: Path) -> dict:
    """Parse one prompt.md into {(away,home): rich_context_dict}."""
    text = Path(prompt_path).read_text(encoding="utf-8", errors="replace")
    parts = re.split(r"(?m)^(GAME\s+\d+:.*)$", text)
    out = {}
    for i in range(1, len(parts), 2):
        block = parts[i] + "\n" + (parts[i + 1] if i + 1 < len(parts) else "")
        g = _parse_block(block)
        if g:
            out[g.pop("_key")] = g
    return out


def _parse_block(block: str):
    lines = block.splitlines()
    hm = RE_GAME_HDR.match(lines[0])
    if not hm:
        return None
    away, home = hm.group(1).upper(), hm.group(2).upper()

    ctx = {
        "_key": (away, home),
        "away": {"wrc_plus": None, "vs_hand_split": None, "pen_era": None,
                 "sp_ip": None, "sp_gb_pct": None},
        "home": {"wrc_plus": None, "vs_hand_split": None, "pen_era": None,
                 "sp_ip": None, "sp_gb_pct": None},
        "temp_f": None, "park_factor_runs": None, "park_factor_hr": None,
    }

    # --- platoon: first vs_ line = away, second = home ---
    plat = RE_PLATOON.findall(block)  # [(hand, wrc), ...] in file order
    for idx, side in enumerate(("away", "home")):
        if idx < len(plat):
            hand, wrc = plat[idx]
            ctx[side]["wrc_plus"] = int(wrc)
            ctx[side]["vs_hand_split"] = "R" if hand == "RHP" else "L"

    # --- starters: Away/Home lines ---
    for ln in lines:
        if RE_SP_LINE.match(ln):
            side = "away" if ln.lstrip().startswith("Away") else "home"
            ip = RE_SP_IP.search(ln)
            if ip:
                ctx[side]["sp_ip"] = _ip_to_dec(ip.group(1))
            gb = RE_SP_GB.search(ln)
            if gb:
                ctx[side]["sp_gb_pct"] = float(gb.group(1))
        t = RE_TEMP.search(ln)
        if t and ctx["temp_f"] is None:
            ctx["temp_f"] = float(t.group(1))
        pk = RE_PARK.search(ln) or RE_PARK2.match(ln)
        if pk and ctx["park_factor_runs"] is None:
            ctx["park_factor_runs"] = int(pk.group(1)) / 100.0
            ctx["park_factor_hr"] = int(pk.group(2)) / 100.0

    # --- bullpen: group reliever ERAs under each "BULLPEN -- ABBR" header ---
    pen_eras = {}          # abbr -> [eras]
    cur = None
    for ln in lines:
        h = RE_PEN_HDR.match(ln.strip())
        if h:
            cur = h.group(1).upper()
            pen_eras.setdefault(cur, [])
            continue
        if cur is not None:
            e = RE_PEN_ERA.search(ln)
            if e:
                try:
                    pen_eras[cur].append(float(e.group(1)))
                except ValueError:
                    pass
    # map abbrs to away/home (aliases handled loosely by first-3 / exact)
    def pen_for(abbr):
        if abbr in pen_eras and pen_eras[abbr]:
            return round(sum(pen_eras[abbr]) / len(pen_eras[abbr]), 2)
        return None
    ctx["away"]["pen_era"] = pen_for(away)
    ctx["home"]["pen_era"] = pen_for(home)
    # fallback: if abbr keys didn't line up (alias drift), assign in file order
    if ctx["away"]["pen_era"] is None and ctx["home"]["pen_era"] is None and len(pen_eras) == 2:
        keys = list(pen_eras.keys())
        ctx["away"]["pen_era"] = pen_for(keys[0])
        ctx["home"]["pen_era"] = pen_for(keys[1])

    return ctx
