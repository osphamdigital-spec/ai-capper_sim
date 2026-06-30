# Lineup Gate — deterministic, post-lineup conviction reducer.
# Aligns with Method 1 philosophy: path-dependent bullpen fatigue, platoon stacks,
# resting regulars, and construction changes that team-level aggregates miss.
#
# THRESHOLDS
# 1. Platoon vs listed starter hand
#    - PASS: lineup avg wOBA < 0.300 OR (disadvantage_count - advantage_count) >= 4
#    - CAP : lineup avg wOBA < 0.315 OR (disadvantage_count - advantage_count) >= 2
#    Advantage = opposite hand; Disadvantage = same hand as starter; Switch = neutral.
#    Uses player-level split wOBA when PA >= 10, else falls back to handedness.
#
# 2. Resting regulars (lineup_tracker)
#    - PASS: >= 3 regulars missing (regular = avg batting slot <= 5.5 over last 7 tracked entries)
#    - CAP : 1-2 regulars missing
#
# 3. Lineup construction drift (lineup_tracker)
#    - PASS: >= 5 lineup members batting >= 3 slots away from their recent average
#    - CAP : >= 3 lineup members shifted >= 3 slots
#
# 4. Bullpen fatigue (Bullpen.txt, top-3 by gmLI)
#    - Picked team (always relevant): PASS >= 9 apps in last 6d; CAP >= 6 apps.
#    - Opponent (underdog pick only, model_p <= 0.48):
#      CAP if opponent top-3 leverage arms have <= 1 combined app in last 6d
#      (fresh high-leverage arms suppress the path-dependent collapse an underdog needs).
#
# 5. Non-ML legs are skipped (returns OK).
#
# The gate only DEMOTES: OK -> CAP -> PASS. Never promotes, creates, or flips a side.

from collections import defaultdict

def _max_verdict(a, b):
    order = {"OK": 0, "CAP": 1, "PASS": 2}
    return a if order[a] >= order[b] else b

def _team_entries(data_list, team_key):
    """Filter a list of dicts to team_key if a team field is present; else return whole list."""
    if not isinstance(data_list, list):
        return []
    out = []
    for row in data_list:
        t = row.get("team_id") or row.get("team")
        if t is None or str(t) == str(team_key):
            out.append(row)
    return out

def _top3_apps(bp_list):
    try:
        sorted_bp = sorted(bp_list, key=lambda x: float(x.get("gmLI") or 0), reverse=True)
    except Exception:
        return 0.0
    top = sorted_bp[:3]
    return sum(float(r.get("appearances_last_6d") or 0) for r in top)

def lineup_gate(game, lineups, stats, method1_pick) -> dict:
    game_id = game.get("game_id", "unknown")
    side = method1_pick.get("side", "")
    model_p = float(method1_pick.get("model_p", 0.5))
    leg = method1_pick.get("leg", "ML")

    # Map side to lineup keys; accept team_a/team_b or away/home aliases
    if side not in lineups:
        aliases = {}
        if "team_a" in lineups and "team_b" in lineups:
            aliases["away"] = "team_a"
            aliases["home"] = "team_b"
        if aliases.get(side) in lineups:
            side = aliases[side]
        else:
            return {
                "game_id": game_id,
                "lineup_verdict": "OK",
                "lineup_lean": "keep",
                "reason": "side not matched in lineups; neutral"
            }

    if leg != "ML":
        return {
            "game_id": game_id,
            "lineup_verdict": "OK",
            "lineup_lean": "keep",
            "reason": "leg is not ML; lineup gate skipped"
        }

    opp = "team_b" if side == "team_a" else "team_a"
    my_lineup = lineups[side]
    my_names = {b.get("name") for b in my_lineup}

    verdict = "OK"
    reasons = []

    # ------------------------------------------------------------------
    # 1. Platoon stack vs opponent starter hand
    # ------------------------------------------------------------------
    starter_hand = None
    sp_data = stats.get("probable_starters", [])
    if isinstance(sp_data, list):
        for sp in sp_data:
            sp_team = sp.get("team_id") or sp.get("team")
            if str(sp_team) == str(opp):
                starter_hand = sp.get("pitch_hand")
                break
    elif isinstance(sp_data, dict):
        sp = sp_data.get(str(opp)) or sp_data.get(opp)
        if sp:
            starter_hand = sp.get("pitch_hand")

    if starter_hand:
        vs_key = "vs_lhp" if starter_hand == "L" else "vs_rhp"
        splits_raw = stats.get(vs_key, [])
        splits_map = {}
        if isinstance(splits_raw, list):
            for row in splits_raw:
                pname = row.get("player_name")
                if pname:
                    splits_map[pname] = row
        elif isinstance(splits_raw, dict):
            splits_map = splits_raw

        dis = 0
        adv = 0
        total_w = 0
        total_woba = 0.0

        for b in my_lineup:
            pname = b.get("name")
            hand = b.get("bat_hand", "")
            row = splits_map.get(pname)
            if row and row.get("PA", 0) >= 10:
                woba = float(row.get("wOBA", 0.320))
                total_woba += woba
                total_w += 1
                if woba < 0.300:
                    dis += 1
                elif woba > 0.350:
                    adv += 1
            else:
                total_w += 1
                if hand == starter_hand:
                    dis += 1
                    total_woba += 0.300
                elif hand == "S":
                    total_woba += 0.320
                else:
                    adv += 1
                    total_woba += 0.340

        if total_w > 0:
            avg_w = total_woba / total_w
            if avg_w < 0.300 or (dis - adv) >= 4:
                verdict = _max_verdict(verdict, "PASS")
                reasons.append(
                    "severe platoon mismatch vs {} (avg wOBA {:.3f}, dis {} vs adv {})".format(
                        "LHP" if starter_hand == "L" else "RHP", avg_w, dis, adv
                    )
                )
            elif avg_w < 0.315 or (dis - adv) >= 2:
                verdict = _max_verdict(verdict, "CAP")
                reasons.append(
                    "mild platoon mismatch vs {} (avg wOBA {:.3f}, dis {} vs adv {})".format(
                        "LHP" if starter_hand == "L" else "RHP", avg_w, dis, adv
                    )
                )

    # ------------------------------------------------------------------
    # 2. Resting regulars & 3. Construction changes
    # ------------------------------------------------------------------
    tracker_raw = stats.get("lineup_tracker", [])
    tracker = _team_entries(tracker_raw, side)

    if tracker:
        player_entries = defaultdict(list)
        for row in tracker:
            pname = row.get("player_name")
            if pname:
                player_entries[pname].append(row)

        regulars = set()
        avg_slots = {}
        for pname, entries in player_entries.items():
            slots = []
            for e in entries:
                s = e.get("batting_slot")
                if s is not None:
                    try:
                        slots.append(int(s))
                    except Exception:
                        pass
            if len(slots) >= 3:
                avg_s = sum(slots) / len(slots)
                avg_slots[pname] = avg_s
                if avg_s <= 5.5:
                    regulars.add(pname)

        missing = [r for r in regulars if r not in my_names]
        if len(missing) >= 3:
            verdict = _max_verdict(verdict, "PASS")
            reasons.append("missing {} regulars: {}".format(len(missing), ", ".join(missing)))
        elif len(missing) >= 1:
            verdict = _max_verdict(verdict, "CAP")
            reasons.append("missing {} regular(s): {}".format(len(missing), ", ".join(missing)))

        shifts = 0
        for b in my_lineup:
            pname = b.get("name")
            slot = b.get("slot")
            if pname in avg_slots and slot is not None:
                try:
                    if abs(int(slot) - round(avg_slots[pname])) >= 3:
                        shifts += 1
                except Exception:
                    pass
        if shifts >= 5:
            verdict = _max_verdict(verdict, "PASS")
            reasons.append("lineup scrambled ({} players shifted >=3 slots)".format(shifts))
        elif shifts >= 3:
            verdict = _max_verdict(verdict, "CAP")
            reasons.append("construction changed ({} players shifted >=3 slots)".format(shifts))

    # ------------------------------------------------------------------
    # 4. Bullpen fatigue (individual leverage granularity)
    # ------------------------------------------------------------------
    my_bp = _team_entries(stats.get("bullpen", []), side)
    opp_bp = _team_entries(stats.get("bullpen", []), opp)

    my_apps = _top3_apps(my_bp)
    opp_apps = _top3_apps(opp_bp)

    if my_apps >= 9:
        verdict = _max_verdict(verdict, "PASS")
        reasons.append("picked team top pen fatigued ({:.0f} apps/6d)".format(my_apps))
    elif my_apps >= 6:
        verdict = _max_verdict(verdict, "CAP")
        reasons.append("picked team top pen tired ({:.0f} apps/6d)".format(my_apps))

    if model_p <= 0.48 and opp_apps <= 1:
        verdict = _max_verdict(verdict, "CAP")
        reasons.append("opp top pen fresh ({:.0f} apps/6d); underdog path harder".format(opp_apps))

    # ------------------------------------------------------------------
    # Finalize
    # ------------------------------------------------------------------
    if not reasons:
        reason = "lineup consistent with method1_pick"
    else:
        reason = "; ".join(reasons)

    lean = "keep" if verdict == "OK" else ("trim" if verdict == "CAP" else "abandon")

    # ------------------------------------------------------------------
    # data_coverage (descriptive only)
    # ------------------------------------------------------------------
    declared_sources = ["probable_starters", "lineup_tracker", "bullpen", "vs_lhp", "vs_rhp"]
    key_sources_present = [s for s in declared_sources if stats.get(s)]
    key_sources_missing = [s for s in declared_sources if not stats.get(s)]

    opp_lineup = []
    for k, v in lineups.items():
        if k != side:
            opp_lineup = v
            break
    all_batters = list(my_lineup) + list(opp_lineup)

    def _source_has_player(pname, data, fields):
        if not data:
            return False
        if isinstance(data, list):
            for row in data:
                if not isinstance(row, dict):
                    continue
                for f in fields:
                    if row.get(f) == pname:
                        return True
        elif isinstance(data, dict):
            if data.get(pname):
                return True
            for row in data.values():
                if isinstance(row, dict):
                    for f in fields:
                        if row.get(f) == pname:
                            return True
        return False

    hitters_resolved = 0
    for b in all_batters:
        pname = b.get("name")
        if not pname:
            continue
        if (_source_has_player(pname, stats.get("probable_starters"), ["full_name", "player_name"]) or
            _source_has_player(pname, stats.get("lineup_tracker"), ["player_name"]) or
            _source_has_player(pname, stats.get("bullpen"), ["player_name"]) or
            _source_has_player(pname, stats.get("vs_lhp"), ["player_name"]) or
            _source_has_player(pname, stats.get("vs_rhp"), ["player_name"])):
            hitters_resolved += 1

    return {
        "game_id": game_id,
        "lineup_verdict": verdict,
        "lineup_lean": lean,
        "reason": reason,
        "data_coverage": {
            "hitters_resolved": hitters_resolved,
            "hitters_total": 18,
            "key_sources_present": key_sources_present,
            "key_sources_missing": key_sources_missing
        }
    }


# =============================================================================
# SELF-TEST
# =============================================================================
if __name__ == "__main__":
    def _make_batter(slot, name, hand):
        return {"slot": slot, "name": name, "pos": "OF", "bat_hand": hand}

    # ------------------------------------------------------------------
    # Fixture 1: Clear Confirm
    # ------------------------------------------------------------------
    game1 = {"game_id": "G001"}
    lineups1 = {
        "team_a": [
            _make_batter(1, "A1", "R"), _make_batter(2, "A2", "R"),
            _make_batter(3, "A3", "R"), _make_batter(4, "A4", "L"),
            _make_batter(5, "A5", "R"), _make_batter(6, "A6", "R"),
            _make_batter(7, "A7", "S"), _make_batter(8, "A8", "R"),
            _make_batter(9, "A9", "R"),
        ],
        "team_b": [
            _make_batter(1, "B1", "L"), _make_batter(2, "B2", "L"),
            _make_batter(3, "B3", "R"), _make_batter(4, "B4", "L"),
            _make_batter(5, "B5", "R"), _make_batter(6, "B6", "L"),
            _make_batter(7, "B7", "L"), _make_batter(8, "B8", "R"),
            _make_batter(9, "B9", "L"),
        ],
    }
    stats1 = {
        "probable_starters": [{"team_id": "team_b", "full_name": "SPB", "pitch_hand": "L"}],
        "lineup_tracker": [
            {"player_name": "A1", "batting_slot": 1}, {"player_name": "A2", "batting_slot": 2},
            {"player_name": "A3", "batting_slot": 3}, {"player_name": "A4", "batting_slot": 4},
            {"player_name": "A5", "batting_slot": 5}, {"player_name": "A6", "batting_slot": 6},
            {"player_name": "A7", "batting_slot": 7}, {"player_name": "A8", "batting_slot": 8},
            {"player_name": "A9", "batting_slot": 9},
        ],
        "bullpen": [
            {"player_name": "RP1", "team_id": "team_a", "gmLI": 1.8, "appearances_last_6d": 2},
            {"player_name": "RP2", "team_id": "team_a", "gmLI": 1.5, "appearances_last_6d": 1},
            {"player_name": "RP3", "team_id": "team_a", "gmLI": 1.2, "appearances_last_6d": 1},
            {"player_name": "RP4", "team_id": "team_b", "gmLI": 1.9, "appearances_last_6d": 3},
        ],
        "vs_lhp": [
            {"player_name": "A1", "PA": 120, "wOBA": 0.360},
            {"player_name": "A2", "PA": 110, "wOBA": 0.355},
            {"player_name": "A3", "PA": 130, "wOBA": 0.370},
            {"player_name": "A5", "PA": 100, "wOBA": 0.340},
            {"player_name": "A6", "PA":  90, "wOBA": 0.345},
            {"player_name": "A8", "PA":  80, "wOBA": 0.330},
            {"player_name": "A9", "PA":  70, "wOBA": 0.335},
        ],
    }
    pick1 = {"side": "team_a", "leg": "ML", "tier": "1u", "model_p": 0.55}
    print("Fixture 1 (Clear Confirm) :", lineup_gate(game1, lineups1, stats1, pick1))

    # ------------------------------------------------------------------
    # Fixture 2: Mild Concern
    # ------------------------------------------------------------------
    game2 = {"game_id": "G002"}
    lineups2 = {
        "team_a": [
            _make_batter(1, "A1", "R"), _make_batter(2, "A2", "L"),
            _make_batter(3, "A3", "L"), _make_batter(4, "A4", "L"),
            _make_batter(5, "A5", "R"), _make_batter(6, "A6", "L"),
            _make_batter(7, "A7", "R"), _make_batter(8, "A8", "R"),
            _make_batter(9, "A9", "R"),
        ],
        "team_b": [
            _make_batter(1, "B1", "L"), _make_batter(2, "B2", "L"),
            _make_batter(3, "B3", "R"), _make_batter(4, "B4", "L"),
            _make_batter(5, "B5", "R"), _make_batter(6, "B6", "L"),
            _make_batter(7, "B7", "L"), _make_batter(8, "B8", "R"),
            _make_batter(9, "B9", "L"),
        ],
    }
    stats2 = {
        "probable_starters": [{"team_id": "team_b", "full_name": "SPB", "pitch_hand": "L"}],
        "lineup_tracker": [
            {"player_name": "A1", "batting_slot": 1}, {"player_name": "A2", "batting_slot": 2},
            {"player_name": "A3", "batting_slot": 3}, {"player_name": "A4", "batting_slot": 4},
            {"player_name": "A5", "batting_slot": 5}, {"player_name": "A6", "batting_slot": 6},
            {"player_name": "A7", "batting_slot": 7}, {"player_name": "A8", "batting_slot": 8},
            {"player_name": "A9", "batting_slot": 9},
            {"player_name": "REG1", "batting_slot": 2}, {"player_name": "REG1", "batting_slot": 2},
            {"player_name": "REG1", "batting_slot": 2}, {"player_name": "REG1", "batting_slot": 2},
            {"player_name": "REG1", "batting_slot": 2},
        ],
        "bullpen": [
            {"player_name": "RP1", "team_id": "team_a", "gmLI": 1.8, "appearances_last_6d": 3},
            {"player_name": "RP2", "team_id": "team_a", "gmLI": 1.5, "appearances_last_6d": 2},
            {"player_name": "RP3", "team_id": "team_a", "gmLI": 1.2, "appearances_last_6d": 1},
        ],
        "vs_lhp": [
            {"player_name": "A1", "PA": 120, "wOBA": 0.360},
            {"player_name": "A5", "PA": 100, "wOBA": 0.340},
            {"player_name": "A7", "PA":  90, "wOBA": 0.345},
            {"player_name": "A8", "PA":  80, "wOBA": 0.330},
            {"player_name": "A9", "PA":  70, "wOBA": 0.335},
        ],
    }
    pick2 = {"side": "team_a", "leg": "ML", "tier": "1u", "model_p": 0.55}
    print("Fixture 2 (Mild Concern)  :", lineup_gate(game2, lineups2, stats2, pick2))

    # ------------------------------------------------------------------
    # Fixture 3: Contradict
    # ------------------------------------------------------------------
    game3 = {"game_id": "G003"}
    lineups3 = {
        "team_a": [
            _make_batter(1, "SUB1", "L"), _make_batter(2, "SUB2", "L"),
            _make_batter(3, "A3", "L"), _make_batter(4, "A4", "L"),
            _make_batter(5, "A5", "L"), _make_batter(6, "A6", "L"),
            _make_batter(7, "A7", "L"), _make_batter(8, "SUB3", "L"),
            _make_batter(9, "A9", "L"),
        ],
        "team_b": [
            _make_batter(1, "B1", "L"), _make_batter(2, "B2", "L"),
            _make_batter(3, "B3", "R"), _make_batter(4, "B4", "L"),
            _make_batter(5, "B5", "R"), _make_batter(6, "B6", "L"),
            _make_batter(7, "B7", "L"), _make_batter(8, "B8", "R"),
            _make_batter(9, "B9", "L"),
        ],
    }
    stats3 = {
        "probable_starters": [{"team_id": "team_b", "full_name": "SPB", "pitch_hand": "L"}],
        "lineup_tracker": [
            {"player_name": "A1", "batting_slot": 1}, {"player_name": "A1", "batting_slot": 1},
            {"player_name": "A1", "batting_slot": 1}, {"player_name": "A1", "batting_slot": 1},
            {"player_name": "A2", "batting_slot": 2}, {"player_name": "A2", "batting_slot": 2},
            {"player_name": "A2", "batting_slot": 2}, {"player_name": "A2", "batting_slot": 2},
            {"player_name": "REG1", "batting_slot": 3}, {"player_name": "REG1", "batting_slot": 3},
            {"player_name": "REG1", "batting_slot": 3}, {"player_name": "REG1", "batting_slot": 3},
            {"player_name": "REG2", "batting_slot": 4}, {"player_name": "REG2", "batting_slot": 4},
            {"player_name": "REG2", "batting_slot": 4}, {"player_name": "REG2", "batting_slot": 4},
            {"player_name": "REG3", "batting_slot": 5}, {"player_name": "REG3", "batting_slot": 5},
            {"player_name": "REG3", "batting_slot": 5}, {"player_name": "REG3", "batting_slot": 5},
        ],
        "bullpen": [
            {"player_name": "RP1", "team_id": "team_a", "gmLI": 1.8, "appearances_last_6d": 4},
            {"player_name": "RP2", "team_id": "team_a", "gmLI": 1.6, "appearances_last_6d": 3},
            {"player_name": "RP3", "team_id": "team_a", "gmLI": 1.4, "appearances_last_6d": 3},
            {"player_name": "RP4", "team_id": "team_b", "gmLI": 1.9, "appearances_last_6d": 0},
            {"player_name": "RP5", "team_id": "team_b", "gmLI": 1.7, "appearances_last_6d": 0},
            {"player_name": "RP6", "team_id": "team_b", "gmLI": 1.5, "appearances_last_6d": 1},
        ],
        "vs_lhp": [],
    }
    pick3 = {"side": "team_a", "leg": "ML", "tier": "LEAN", "model_p": 0.40}
    print("Fixture 3 (Contradict)    :", lineup_gate(game3, lineups3, stats3, pick3))