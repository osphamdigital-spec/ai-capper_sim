"""
Lineup Gate for Method 1 MLB Betting System

Philosophy Alignment:
Method 1 targets mispriced compounding fatigue, environmental extremes, and bullpen exhaustion.
This gate evaluates confirmed lineups to ensure they do not contradict the core scenario drivers:
- "Starter Fade Slugfest" & "Weather Park Breakout" require healthy, potent lineups.
- "Chalk Favorite Grind" requires a reliable late-game bullpen to hold leads.
- "Pitching Duel Suppress" relies on offensive suppression (mismatches/missing bats).

Thresholds (Concern Score):
- Score < 3: OK (Lineup supports or is neutral to the pick)
- 3 <= Score < 6: CAP (Mild concern: 1 missing top bat, or moderate platoon vulnerability)
- Score >= 6: PASS (Severe contradiction: >1 missing top bats, extreme platoon mismatch, 
                     or heavy ML favorite relying on an exhausted bullpen)
                     
Demotion Only: This gate can only reduce conviction (OK -> CAP -> PASS). It never promotes.
"""

def lineup_gate(game, lineups, stats, method1_pick):
    def get_stat(source_dict, name, field, default):
        if not source_dict or not isinstance(source_dict, dict):
            return default
        player_data = source_dict.get(name)
        if not player_data or not isinstance(player_data, dict):
            return default
        return player_data.get(field, default)

    def eval_lineup(team_lineup, opp_starter_hand, stats_lhp, stats_rhp, stats_status):
        mismatch_count = 0
        missing_top_count = 0
        splits_src = stats_lhp if opp_starter_hand == "L" else stats_rhp
        if not splits_src:
            splits_src = {}

        for p in team_lineup:
            name = p.get("name", "")
            slot = p.get("slot", 99)

            # Platoon Mismatch Check
            wrc = get_stat(splits_src, name, "wRC+", 100)
            pa = get_stat(splits_src, name, "PA", 0)
            if pa > 50 and wrc < 85:
                mismatch_count += 1

            # Missing Regulars Check (Slots 1-5)
            status = get_stat(stats_status, name, "status", "ACTIVE")
            if slot <= 5 and status in ["INJ", "DNP", "IL", "SUSP"]:
                missing_top_count += 1

        return mismatch_count, missing_top_count

    def get_pen_fatigue(pen_stats):
        if not pen_stats or not isinstance(pen_stats, dict):
            return 0
        fatigued = 0
        for k, v in pen_stats.items():
            if isinstance(v, dict) and "appearances_6d" in v:
                if v["appearances_6d"] >= 3:
                    fatigued += 1
            elif isinstance(v, dict):
                for k2, v2 in v.items():
                    if isinstance(v2, dict) and v2.get("appearances_6d", 0) >= 3:
                        fatigued += 1
        return fatigued

    # Extract core identifiers
    game_id = game.get("game_id", "unknown")
    side = method1_pick.get("side", "")
    leg = method1_pick.get("leg", "ML")
    model_p = method1_pick.get("model_p", 0.5)
    
    team_a_name = game.get("team_a", "team_a")
    team_b_name = game.get("team_b", "team_b")

    backing_a = (side == team_a_name)
    backing_b = (side == team_b_name)
    backing_over = (side.upper() == "OVER")
    backing_under = (side.upper() == "UNDER")

    # Starter hands
    a_starter_hand = game.get("team_a", {}).get("starter", {}).get("hand", "R")
    b_starter_hand = game.get("team_b", {}).get("starter", {}).get("hand", "R")

    # Lineup Evaluations
    a_lineup = lineups.get("team_a", [])
    b_lineup = lineups.get("team_b", [])
    
    stats_lhp = stats.get("splits_lhp", {})
    stats_rhp = stats.get("splits_rhp", {})
    stats_status = stats.get("lineup_status", {})
    stats_pen = stats.get("bullpen_fatigue", {})

    a_mm, a_miss = eval_lineup(a_lineup, b_starter_hand, stats_lhp, stats_rhp, stats_status)
    b_mm, b_miss = eval_lineup(b_lineup, a_starter_hand, stats_lhp, stats_rhp, stats_status)
    pen_fatigue = get_pen_fatigue(stats_pen)

    # Decision Logic
    verdict = "OK"
    reason = "Lineup supports or does not contradict the pick."
    concern_score = 0

    # 1. Missing Bats & Platoon Mismatches
    if backing_a or backing_over:
        if a_miss > 0: concern_score += a_miss * 2
        if a_mm > 3: concern_score += (a_mm - 3) * 2
        
    if backing_b or backing_over:
        if b_miss > 0: concern_score += b_miss * 2
        if b_mm > 3: concern_score += (b_mm - 3) * 2

    if backing_under:
        # For UNDER, we WANT offensive suppression. Fully healthy/no mismatches is a concern.
        if a_miss == 0 and b_miss == 0 and a_mm < 2 and b_mm < 2:
            concern_score += 3

    # 2. Bullpen Fatigue (Method 1 specific)
    # Method 1 heavily weights "Starter Fade Slugfest" when bullpens are tired.
    # If betting ML Favorite (Chalk Grind), tired bullpen is a severe negative.
    if leg == "ML" and not backing_under and not backing_over:
        if pen_fatigue >= 3:
            concern_score += 4
        elif pen_fatigue >= 2:
            concern_score += 2

    # 3. Apply Thresholds
    if concern_score >= 6:
        verdict = "PASS"
        reason = "Severe lineup contradiction (Score: {}). Missing top bats, extreme platoon mismatches, or exhausted bullpen for ML favorite.".format(concern_score)
    elif concern_score >= 3:
        verdict = "CAP"
        reason = "Mild lineup concern (Score: {}). Some missing bats or platoon vulnerabilities detected.".format(concern_score)

    # 4. Edge Case: High model_p Favorite with moderate bullpen risk
    if verdict == "OK" and leg == "ML" and model_p > 0.65 and pen_fatigue >= 2:
        verdict = "CAP"
        reason = "High model_p favorite facing late-game bullpen fatigue risk."

    # Data Coverage Calculation
    declared_sources = ["bullpen_fatigue", "splits_lhp", "splits_rhp", "lineup_status"]
    key_sources_present = []
    key_sources_missing = []
    for src in declared_sources:
        src_data = stats.get(src, {})
        if src_data and isinstance(src_data, dict) and len(src_data) > 0:
            key_sources_present.append(src)
        else:
            key_sources_missing.append(src)
            
    hitters_resolved = 0
    all_hitters = list(a_lineup) + list(b_lineup)
    for p in all_hitters:
        name = p.get("name", "")
        if not name:
            continue
        found = False
        for src in declared_sources:
            src_data = stats.get(src, {})
            if isinstance(src_data, dict) and name in src_data:
                found = True
                break
        if found:
            hitters_resolved += 1

    data_coverage = {
        "hitters_resolved": hitters_resolved,
        "hitters_total": 18,
        "key_sources_present": key_sources_present,
        "key_sources_missing": key_sources_missing
    }

    return {
        "game_id": game_id,
        "lineup_verdict": verdict,
        "lineup_lean": side,
        "reason": reason,
        "data_coverage": data_coverage
    }


if __name__ == "__main__":
    # Fixture 1: Clear Confirm (OK)
    # Betting Team A ML. Team A is healthy, no mismatches. Team B has missing bats.
    game1 = {"game_id": "2025_04_01_NYY@BOS", "team_a": "NYY", "team_b": "BOS", 
             "team_a": {"starter": {"hand": "R"}}, "team_b": {"starter": {"hand": "R"}}}
    lineups1 = {
        "team_a": [{"slot": i, "name": "NYY_Batter_{}".format(i), "pos": "SS", "bat_hand": "R"} for i in range(1, 10)],
        "team_b": [{"slot": i, "name": "BOS_Batter_{}".format(i), "pos": "SS", "bat_hand": "R"} for i in range(1, 10)]
    }
    stats1 = {
        "splits_rhp": {"NYY_Batter_{}".format(i): {"wRC+": 110, "PA": 100} for i in range(1, 10)},
        "lineup_status": {"BOS_Batter_2": {"status": "INJ", "slot": 2}, "BOS_Batter_3": {"status": "DNP", "slot": 3}},
        "bullpen_fatigue": {}
    }
    pick1 = {"side": "NYY", "leg": "ML", "tier": "3u", "model_p": 0.58}
    print("Fixture 1 (Confirm):", lineup_gate(game1, lineups1, stats1, pick1))

    # Fixture 2: Mild Concern (CAP)
    # Betting OVER. Team A has 1 missing top bat.
    game2 = {"game_id": "2025_04_02_LAD@SF", "team_a": "LAD", "team_b": "SF",
             "team_a": {"starter": {"hand": "L"}}, "team_b": {"starter": {"hand": "R"}}}
    lineups2 = {
        "team_a": [{"slot": i, "name": "LAD_Batter_{}".format(i), "pos": "CF", "bat_hand": "L"} for i in range(1, 10)],
        "team_b": [{"slot": i, "name": "SF_Batter_{}".format(i), "pos": "CF", "bat_hand": "R"} for i in range(1, 10)]
    }
    stats2 = {
        "splits_lhp": {"LAD_Batter_{}".format(i): {"wRC+": 105, "PA": 80} for i in range(1, 10)},
        "splits_rhp": {"SF_Batter_{}".format(i): {"wRC+": 100, "PA": 90} for i in range(1, 10)},
        "lineup_status": {"LAD_Batter_1": {"status": "IL", "slot": 1}},
        "bullpen_fatigue": {}
    }
    pick2 = {"side": "OVER", "leg": "Total", "tier": "1u", "model_p": 0.55}
    print("Fixture 2 (Mild):", lineup_gate(game2, lineups2, stats2, pick2))

    # Fixture 3: Contradict (PASS)
    # Betting Team B ML (Favorite). Team B has 2 missing top bats AND exhausted bullpen.
    game3 = {"game_id": "2025_04_03_HOU@TEX", "team_a": "HOU", "team_b": "TEX",
             "team_a": {"starter": {"hand": "R"}}, "team_b": {"starter": {"hand": "R"}}}
    lineups3 = {
        "team_a": [{"slot": i, "name": "HOU_Batter_{}".format(i), "pos": "1B", "bat_hand": "R"} for i in range(1, 10)],
        "team_b": [{"slot": i, "name": "TEX_Batter_{}".format(i), "pos": "1B", "bat_hand": "R"} for i in range(1, 10)]
    }
    stats3 = {
        "splits_rhp": {"TEX_Batter_{}".format(i): {"wRC+": 115, "PA": 120} for i in range(1, 10)},
        "lineup_status": {"TEX_Batter_2": {"status": "INJ", "slot": 2}, "TEX_Batter_4": {"status": "SUSP", "slot": 4}},
        "bullpen_fatigue": {"TEX_RP_1": {"appearances_6d": 3}, "TEX_RP_2": {"appearances_6d": 4}, "TEX_RP_3": {"appearances_6d": 3}}
    }
    pick3 = {"side": "TEX", "leg": "ML", "tier": "3u", "model_p": 0.68}
    print("Fixture 3 (Contradict):", lineup_gate(game3, lineups3, stats3, pick3))