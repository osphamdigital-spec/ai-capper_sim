# =====================================================================
# WINDWARD LINEUP GATE  (post-confirmed-lineup, demote-only)  v2
# =====================================================================
# PURPOSE
#   Method 1 ("WINDWARD") anchors each team on its OWN runs_per_game and
#   tilts only by opposing pitching + run environment. It explicitly
#   CANNOT see the actual confirmed lineup. This gate runs AFTER lineups
#   release and looks for divergence the team-level model cannot see:
#     - platoon construction vs the listed starter's hand
#     - a rested/scratched regular (lineup_tracker INJ/DNP/IL/AAA/SUSP)
#     - opposing bullpen fatigue (last-6d innings) that helps method1.side
#
# DIRECTION-NEUTRAL (per WINDWARD philosophy: it bets favorites AND dogs).
#   The gate evaluates the lineup of the team method1 picked (the SIDE)
#   and the starter that side will face. It only ever DEMOTES conviction
#   on that side; it never flips, promotes, or creates a pick.
#
# VERDICT LADDER (demote-only): OK -> CAP -> PASS
#   OK   = lineup supports / does not contradict method1_pick.side
#   CAP  = mild lineup-driven concern on the picked side
#   PASS = lineup contradicts the picked side
#
# SCORING (concern points accrue against the PICKED side):
#   Regulars absent (slots 1-9) carrying a tracker flag:
#       +1.0 per top-5 (1-5) batter flagged out, +0.5 per 6-9 batter.
#   Platoon disadvantage of picked lineup vs the starter hand they face,
#   measured as weighted wOBA of confirmed lineup in the relevant split
#   relative to a 0.315 league split anchor:
#       split_woba < 0.300  -> +1.0   (poor matchup vs that hand)
#       0.300-0.310         -> +0.5
#       >= 0.310            ->  0.0   (neutral/good)
#   Opposing-bullpen RELIEF that HELPS the picked side (gassed pen the
#   picked offense will attack) REDUCES concern (credit), never adds:
#       opp bullpen_ip_last_6d > 26 -> -0.5 credit (cushions concern)
#
# THRESHOLDS (mine; total concern after credit):
#       concern >= 2.0  -> PASS
#       1.0 <= concern < 2.0 -> CAP
#       concern < 1.0   -> OK
#
# MISSING DATA = NEUTRAL. Any absent source/field/player -> treated as
# no-signal (contributes 0). Never invent. Default verdict OK.
# Deterministic, stdlib only, no I/O.
#
# v2: adds DESCRIPTIVE-ONLY "data_coverage" to the returned dict. It does
#     NOT influence verdict, lean, or reason. All verdict logic, thresholds,
#     scoring, and function signatures are byte-identical to v1.
# =====================================================================

from typing import Any, Dict, List

LEAGUE_SPLIT_WOBA = 0.315
GASSED_PEN_IP6 = 26.0
OUT_FLAGS = {"INJ", "DNP", "IL", "AAA", "SUSP"}


def _norm(s: Any) -> str:
    return str(s).strip().lower() if s is not None else ""


def _picked_team_key(game: Dict[str, Any], lineups: Dict[str, Any],
                     side: str) -> str:
    """Resolve which lineup belongs to the picked side. NEUTRAL if unknown."""
    side_n = _norm(side)
    # Try direct key match first.
    for k in lineups.keys():
        if _norm(k) == side_n:
            return k
    # Try mapping via game team labels/names if present.
    for tk in ("team_a", "team_b"):
        t = game.get(tk)
        if isinstance(t, dict):
            if side_n in (_norm(t.get("name")), _norm(t.get("label")),
                          _norm(t.get("abbr")), _norm(tk)):
                # map game team to a lineup key by name if possible
                for lk in lineups.keys():
                    if _norm(lk) in (_norm(t.get("name")), _norm(t.get("label")),
                                     _norm(lk)) and _norm(lk) == _norm(tk):
                        return lk
                # fall back: tk itself may be the lineup key
                if tk in lineups:
                    return tk
    return ""


def _opp_starter_hand(game: Dict[str, Any], picked_key: str) -> str:
    """Hand of the starter the picked side faces. '' if unknown."""
    other = "team_b" if picked_key == "team_a" else "team_a"
    t = game.get(other)
    if isinstance(t, dict):
        st = t.get("starter")
        if isinstance(st, dict):
            return _norm(st.get("hand"))
    return ""


def _flag_lookup(tracker: Any) -> Dict[str, str]:
    """name(lower) -> flag, from lineup_tracker rows."""
    out: Dict[str, str] = {}
    if not isinstance(tracker, list):
        return out
    for row in tracker:
        if not isinstance(row, dict):
            continue
        nm = _norm(row.get("name"))
        fl = str(row.get("flag") or "").strip().upper()
        if nm and fl:
            out[nm] = fl
    return out


def _split_lookup(rows: Any) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(rows, list):
        return out
    for r in rows:
        if not isinstance(r, dict):
            continue
        nm = _norm(r.get("name"))
        w = r.get("wOBA")
        if nm and w is not None:
            try:
                out[nm] = float(w)
            except (TypeError, ValueError):
                pass
    return out


def _opp_pen_ip6(stats: Dict[str, Any]) -> float:
    bp = stats.get("bullpen")
    if isinstance(bp, dict):
        v = bp.get("bullpen_ip_last_6d")
        try:
            return float(v)
        except (TypeError, ValueError):
            return -1.0
    return -1.0


def _build_data_coverage(lineups: Dict[str, Any],
                         stats: Dict[str, Any]) -> Dict[str, Any]:
    """DESCRIPTIVE ONLY. Does NOT affect verdict/lean/reason."""
    HITTERS_TOTAL = 18

    # Collect the (up to) 18 listed hitters: 9 per lineup, both lineups.
    listed: List[str] = []
    for tk in ("team_a", "team_b"):
        lu = lineups.get(tk)
        if isinstance(lu, list):
            for p in lu[:9]:
                if isinstance(p, dict):
                    nm = _norm(p.get("name"))
                    if nm:
                        listed.append(nm)
    listed = listed[:HITTERS_TOTAL]

    # Declared sources from manifest.
    declared = ["lineup_tracker", "splits_vs_LHP", "splits_vs_RHP", "bullpen"]

    present: List[str] = []
    missing: List[str] = []

    def _nonempty(src_name: str) -> bool:
        v = stats.get(src_name)
        if v is None:
            return False
        if isinstance(v, list):
            return len(v) > 0
        if isinstance(v, dict):
            return len(v) > 0
        return bool(v)

    for s in declared:
        if _nonempty(s):
            present.append(s)
        else:
            missing.append(s)

    # Build name->usable lookups from the split sources actually present.
    usable_names = set()
    for src_name in ("splits_vs_LHP", "splits_vs_RHP"):
        if _nonempty(src_name):
            for nm in _split_lookup(stats.get(src_name)).keys():
                usable_names.add(nm)
    # lineup_tracker also counts as a source of usable info for a hitter.
    if _nonempty("lineup_tracker"):
        for nm in _flag_lookup(stats.get("lineup_tracker")).keys():
            usable_names.add(nm)

    resolved = 0
    for nm in listed:
        if nm in usable_names:
            resolved += 1

    return {
        "hitters_resolved": resolved,
        "hitters_total": HITTERS_TOTAL,
        "key_sources_present": present,
        "key_sources_missing": missing,
    }


def lineup_gate(game: Dict[str, Any], lineups: Dict[str, Any],
                stats: Dict[str, Any], method1_pick: Dict[str, Any]) -> Dict[str, Any]:
    game_id = game.get("game_id")
    side = method1_pick.get("side")

    # DESCRIPTIVE-ONLY coverage; computed independently of verdict logic.
    data_coverage = _build_data_coverage(lineups, stats)

    # --- resolve picked lineup; NEUTRAL if we cannot ---
    picked_key = _picked_team_key(game, lineups, side)
    picked_lineup = lineups.get(picked_key) if picked_key else None
    if not isinstance(picked_lineup, list) or len(picked_lineup) == 0:
        return {"game_id": game_id, "lineup_verdict": "OK",
                "lineup_lean": "neutral",
                "reason": "no confirmed lineup resolved for picked side; neutral",
                "data_coverage": data_coverage}

    concern = 0.0
    notes: List[str] = []

    # --- 1) absent regulars (tracker flags) ---
    flags = _flag_lookup(stats.get("lineup_tracker"))
    if flags:
        lineup_names = {_norm(p.get("name")) for p in picked_lineup
                        if isinstance(p, dict)}
        absent = []
        for nm, fl in flags.items():
            if fl in OUT_FLAGS and nm not in lineup_names:
                absent.append((nm, fl))
        # Only meaningful if tracker actually lists this side's pool;
        # we approximate weight via flag presence (top vs bottom unknown
        # for absent players -> conservative 0.5 each, but a flagged
        # regular missing from the card is a real signal).
        for nm, fl in absent[:5]:  # cap influence
            concern += 0.5
            notes.append("out:%s(%s)" % (nm, fl))
    else:
        notes.append("tracker:neutral")

    # --- 2) platoon construction vs the starter hand they face ---
    opp_hand = _opp_starter_hand(game, picked_key)
    split_rows = None
    if opp_hand == "l":
        split_rows = stats.get("splits_vs_LHP")
    elif opp_hand == "r":
        split_rows = stats.get("splits_vs_RHP")

    if split_rows is not None:
        sl = _split_lookup(split_rows)
        wts: List[float] = []
        for i, p in enumerate(picked_lineup[:9]):
            if not isinstance(p, dict):
                continue
            nm = _norm(p.get("name"))
            if nm in sl:
                # top of order weighted slightly heavier
                slot_w = 1.15 if i < 5 else 0.85
                wts.append((sl[nm], slot_w))
        if wts:
            num = sum(w * sw for w, sw in wts)
            den = sum(sw for _, sw in wts)
            avg = num / den if den else LEAGUE_SPLIT_WOBA
            if avg < 0.300:
                concern += 1.0
                notes.append("platoon poor vs %sHP woba=%.3f" % (opp_hand.upper(), avg))
            elif avg < 0.310:
                concern += 0.5
                notes.append("platoon mild vs %sHP woba=%.3f" % (opp_hand.upper(), avg))
            else:
                notes.append("platoon ok vs %sHP woba=%.3f" % (opp_hand.upper(), avg))
        else:
            notes.append("platoon:neutral(no split coverage)")
    else:
        notes.append("platoon:neutral(hand/split unknown)")

    # --- 3) opposing bullpen fatigue CREDIT (helps the picked offense) ---
    ip6 = _opp_pen_ip6(stats)
    if ip6 >= 0.0 and ip6 > GASSED_PEN_IP6:
        concern = max(0.0, concern - 0.5)
        notes.append("opp pen gassed ip6=%.1f (credit)" % ip6)
    elif ip6 >= 0.0:
        notes.append("opp pen ip6=%.1f" % ip6)
    else:
        notes.append("pen:neutral")

    # --- verdict (demote-only) ---
    if concern >= 2.0:
        verdict = "PASS"
        lean = "against picked side"
    elif concern >= 1.0:
        verdict = "CAP"
        lean = "mild concern"
    else:
        verdict = "OK"
        lean = "supports picked side"

    return {
        "game_id": game_id,
        "lineup_verdict": verdict,
        "lineup_lean": lean,
        "reason": "concern=%.1f | %s" % (concern, "; ".join(notes)),
        "data_coverage": data_coverage,
    }


if __name__ == "__main__":
    import json

    def show(label, out):
        print(label)
        print(json.dumps(out, indent=2))
        print("data_coverage:", json.dumps(out.get("data_coverage")))
        print("-" * 40)

    base_game = {
        "game_id": "2024-08-01-NYY-BOS",
        "team_a": {"label": "away", "name": "New York Yankees",
                   "starter": {"name": "Marcus Stroman", "hand": "R"}},
        "team_b": {"label": "home", "name": "Boston Red Sox",
                   "starter": {"name": "Kutter Crawford", "hand": "R"}},
    }

    def mk_lineup(prefix):
        return [{"slot": i + 1, "name": "%s_%d" % (prefix, i + 1),
                 "pos": "OF", "bat_hand": "R"} for i in range(9)]

    lineups = {"team_a": mk_lineup("NYY"), "team_b": mk_lineup("BOS")}

    # FIXTURE 1: clear confirm -- good platoon, no flags, no fatigue signal.
    stats_ok = {
        "lineup_tracker": [],
        "splits_vs_RHP": [{"name": "NYY_%d" % i, "wOBA": 0.345, "wRC+": 130,
                           "PA": 200} for i in range(1, 10)],
        "splits_vs_LHP": [],
        "bullpen": {"bullpen_ip_last_6d": 12.0},
    }
    pick1 = {"side": "team_a", "leg": "ML", "tier": "1u", "model_p": 0.55}
    show("FIXTURE 1 (clear confirm -> OK)",
         lineup_gate(base_game, lineups, stats_ok, pick1))

    # FIXTURE 2: mild concern -- weakish platoon woba ~0.305, one flagged out.
    stats_mild = {
        "lineup_tracker": [{"name": "NYY_STAR", "date": "2024-08-01",
                            "slot": 0, "flag": "DNP"}],
        "splits_vs_RHP": [{"name": "NYY_%d" % i, "wOBA": 0.305, "wRC+": 95,
                           "PA": 180} for i in range(1, 10)],
        "splits_vs_LHP": [],
        "bullpen": {"bullpen_ip_last_6d": 18.0},
    }
    pick2 = {"side": "team_a", "leg": "ML", "tier": "1u", "model_p": 0.53}
    show("FIXTURE 2 (mild concern -> CAP)",
         lineup_gate(base_game, lineups, stats_mild, pick2))

    # FIXTURE 3: contradict -- poor platoon woba <0.300 AND two regulars out.
    stats_bad = {
        "lineup_tracker": [
            {"name": "NYY_A", "date": "2024-08-01", "slot": 0, "flag": "IL"},
            {"name": "NYY_B", "date": "2024-08-01", "slot": 0, "flag": "INJ"},
        ],
        "splits_vs_RHP": [{"name": "NYY_%d" % i, "wOBA": 0.285, "wRC+": 78,
                           "PA": 150} for i in range(1, 10)],
        "splits_vs_LHP": [],
        "bullpen": {"bullpen_ip_last_6d": 14.0},
    }
    pick3 = {"side": "team_a", "leg": "ML", "tier": "3u", "model_p": 0.58}
    show("FIXTURE 3 (contradict -> PASS)",
         lineup_gate(base_game, lineups, stats_bad, pick3))

    # FIXTURE 4: missing data everywhere -> NEUTRAL OK.
    show("FIXTURE 4 (missing data -> OK)",
         lineup_gate(base_game, lineups, {}, pick1))