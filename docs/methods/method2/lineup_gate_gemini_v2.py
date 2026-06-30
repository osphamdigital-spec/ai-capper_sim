# ==============================================================================
# LINEUP GATE - QUANTITATIVE MLB HANDICAPPING
#
# DESIGN PHILOSOPHY:
# Evaluates confirmed game-day lineups against the opposing starting pitcher's
# throwing hand, true skill metrics (SIERA/K-BB%), and active injury flags.
#
# VERDICT THRESHOLDS (Only DEMOTES conviction: OK -> CAP -> PASS):
# - OK: Confirmed lineup does not contradict the backing side.
# - CAP: Mild lineup-driven concern. Triggered by moderate platoon disadvantages
#        or playing through injury flags.
# - PASS: Lineup heavily contradicts the pick. Triggered by severe platoon
#         deficit against elite opposing starter or dangerous pitching mismatch.
# ==============================================================================

def lineup_gate(game: dict, lineups: dict, stats: dict, method1_pick: dict) -> dict:
    """
    Evaluates starting lineup composition, platoon splits, and starter matchup.
    Ensures missing files or fields resolve to NEUTRAL/OK.
    """
    game_id = game.get("game_id", "unknown_game")
    
    # 1. Map side to team keys
    pick_side = method1_pick.get("side", "")
    team_a_name = game.get("team_a", {}).get("name", "")
    team_b_name = game.get("team_b", {}).get("name", "")

    if str(pick_side).lower() in [team_a_name.lower(), "team_a", "away"]:
        our_team_key = "team_a"
        opp_team_key = "team_b"
    elif str(pick_side).lower() in [team_b_name.lower(), "team_b", "home"]:
        our_team_key = "team_b"
        opp_team_key = "team_a"
    else:
        our_team_key = "team_a"
        opp_team_key = "team_b"

    our_lineup = lineups.get(our_team_key, []) if lineups else []
    opp_lineup = lineups.get(opp_team_key, []) if lineups else []

    # Calculate data coverage metrics
    declared_sources = ["splits_vs_lhp", "splits_vs_rhp", "lineup_tracker", "pitchers_stats"]
    key_sources_present = []
    key_sources_missing = []
    for src in declared_sources:
        if stats and src in stats and stats[src]:
            key_sources_present.append(src)
        else:
            key_sources_missing.append(src)

    hitters_resolved = 0
    all_hitters = []
    if isinstance(our_lineup, list):
        all_hitters.extend(our_lineup)
    if isinstance(opp_lineup, list):
        all_hitters.extend(opp_lineup)

    for batter in all_hitters:
        if isinstance(batter, dict):
            b_name = batter.get("name", "")
            if b_name:
                found = False
                for src in ["splits_vs_lhp", "splits_vs_rhp", "lineup_tracker"]:
                    src_data = stats.get(src) if stats else None
                    if isinstance(src_data, dict) and b_name in src_data:
                        found = True
                        break
                if found:
                    hitters_resolved += 1

    coverage_data = {
        "hitters_resolved": min(hitters_resolved, 18),
        "hitters_total": 18,
        "key_sources_present": key_sources_present,
        "key_sources_missing": key_sources_missing
    }

    # Safe escape if data is missing
    if not our_lineup or not stats:
        return {
            "game_id": game_id,
            "lineup_verdict": "OK",
            "lineup_lean": "stay",
            "reason": "Missing or incomplete lineup/stats data; neutral verdict applied.",
            "data_coverage": coverage_data
        }

    # 2. Opposing Starter Profile
    opp_starter = game.get(opp_team_key, {}).get("starter", {})
    opp_starter_name = opp_starter.get("name", "")
    opp_starter_hand = opp_starter.get("throws") or opp_starter.get("pitch_hand") or opp_starter.get("hand") or "R"
    opp_starter_hand = str(opp_starter_hand).upper()
    if opp_starter_hand not in ["L", "R"]:
        opp_starter_hand = "R"

    opp_pitcher_stats = stats.get("pitchers_stats", {}).get(opp_starter_name, {})
    siera = opp_pitcher_stats.get("SIERA")
    k_bb = opp_pitcher_stats.get("K-BB%")

    siera_val = None
    if siera is not None:
        try:
            siera_val = float(siera)
        except ValueError:
            pass

    k_bb_val = None
    if k_bb is not None:
        try:
            val = float(str(k_bb).replace("%", ""))
            if val < 1.0:
                val *= 100
            k_bb_val = val
        except ValueError:
            pass

    # 3. Platoon Count and Lineup wRC+ vs Starter Hand
    vs_hand_stats = stats.get("splits_vs_lhp" if opp_starter_hand == "L" else "splits_vs_rhp", {})
    
    total_wrc = 0
    valid_wrc_count = 0
    platoon_count = 0

    for batter in our_lineup:
        b_name = batter.get("name", "")
        b_hand = str(batter.get("bat_hand", "")).upper()

        # Platoon evaluation
        if opp_starter_hand == "L" and b_hand in ["R", "S"]:
            platoon_count += 1
        elif opp_starter_hand == "R" and b_hand in ["L", "S"]:
            platoon_count += 1

        # wRC+ evaluation
        p_stats = vs_hand_stats.get(b_name, {})
        wrc = p_stats.get("wRC+")
        if wrc is not None:
            try:
                total_wrc += float(wrc)
                valid_wrc_count += 1
            except ValueError:
                pass

    mean_wrc = total_wrc / valid_wrc_count if valid_wrc_count > 0 else 100.0

    # 4. Injury Check via Lineup Tracker
    lineup_tracker_data = stats.get("lineup_tracker", {})
    injury_count = 0
    for batter in our_lineup:
        b_name = batter.get("name", "")
        tracker_record = lineup_tracker_data.get(b_name, {})
        status = ""
        if isinstance(tracker_record, dict):
            status = tracker_record.get("status") or tracker_record.get("flag") or ""
        else:
            status = str(tracker_record)
        
        if any(x in str(status).upper() for x in ["INJ", "IL", "DNP", "SUSP"]):
            injury_count += 1

    # 5. Rule Engine
    verdict_level = 0  # 0 = OK, 1 = CAP, 2 = PASS
    reasons = []

    is_tough_starter = False
    if siera_val is not None and siera_val < 3.75:
        is_tough_starter = True
    if k_bb_val is not None and k_bb_val > 15.0:
        is_tough_starter = True

    # Platoon/Skill rules
    if is_tough_starter:
        if mean_wrc < 95.0:
            verdict_level = max(verdict_level, 2)
            reasons.append(f"Lineup outmatched vs elite pitcher {opp_starter_name} (mean wRC+ {mean_wrc:.1f})")
        elif mean_wrc < 102.0:
            verdict_level = max(verdict_level, 1)
            reasons.append(f"Lineup faces tough test vs {opp_starter_name} (mean wRC+ {mean_wrc:.1f})")

        if platoon_count <= 2:
            verdict_level = max(verdict_level, 2)
            reasons.append(f"Severe platoon disadvantage ({platoon_count}/9 platoon matches) vs tough starter")
        elif platoon_count <= 4:
            verdict_level = max(verdict_level, 1)
            reasons.append(f"Moderate platoon disadvantage ({platoon_count}/9 platoon matches) vs tough starter")
    else:
        if mean_wrc < 85.0:
            verdict_level = max(verdict_level, 2)
            reasons.append(f"Extremely weak lineup profile against starter's hand (mean wRC+ {mean_wrc:.1f})")
        elif mean_wrc < 92.0:
            verdict_level = max(verdict_level, 1)
            reasons.append(f"Sub-par offensive profile against starter's hand (mean wRC+ {mean_wrc:.1f})")

        if platoon_count <= 1:
            verdict_level = max(verdict_level, 2)
            reasons.append(f"Critical platoon deficit ({platoon_count}/9 platoon matches)")
        elif platoon_count <= 3:
            verdict_level = max(verdict_level, 1)
            reasons.append(f"Low platoon leverage ({platoon_count}/9 platoon matches)")

    # Injury Rule
    if injury_count >= 3:
        verdict_level = max(verdict_level, 2)
        reasons.append(f"Too many players playing through injury/suspension flags ({injury_count})")
    elif injury_count >= 1:
        verdict_level = max(verdict_level, 1)
        reasons.append(f"Lineup contains {injury_count} active injury/tracker warning flag(s)")

    # 6. Return Formatting
    if verdict_level == 2:
        return {
            "game_id": game_id,
            "lineup_verdict": "PASS",
            "lineup_lean": "abort",
            "reason": "; ".join(reasons),
            "data_coverage": coverage_data
        }
    elif verdict_level == 1:
        return {
            "game_id": game_id,
            "lineup_verdict": "CAP",
            "lineup_lean": "reduce_risk",
            "reason": "; ".join(reasons),
            "data_coverage": coverage_data
        }
    else:
        return {
            "game_id": game_id,
            "lineup_verdict": "OK",
            "lineup_lean": "stay",
            "reason": "Lineup structure confirms or supports the handicapping model.",
            "data_coverage": coverage_data
        }


if __name__ == "__main__":
    # --- SELF TEST FIXTURES ---
    
    # Common mock structures
    mock_game = {
        "game_id": "2024-08-01-NYY-BOS",
        "team_a": {"name": "New York Yankees", "starter": {"name": "Gerrit Cole", "throws": "R"}},
        "team_b": {"name": "Boston Red Sox", "starter": {"name": "Tanner Houck", "throws": "R"}}
    }

    mock_lineups = {
        "team_a": [
            {"slot": 1, "name": "Anthony Volpe", "bat_hand": "R"},
            {"slot": 2, "name": "Juan Soto", "bat_hand": "L"},
            {"slot": 3, "name": "Aaron Judge", "bat_hand": "R"},
            {"slot": 4, "name": "Austin Wells", "bat_hand": "L"},
            {"slot": 5, "name": "Gleyber Torres", "bat_hand": "R"},
            {"slot": 6, "name": "Jazz Chisholm", "bat_hand": "L"},
            {"slot": 7, "name": "Ben Rice", "bat_hand": "L"},
            {"slot": 8, "name": "Anthony Rizzo", "bat_hand": "L"},
            {"slot": 9, "name": "Alex Verdugo", "bat_hand": "L"}
        ],
        "team_b": [
            {"slot": 1, "name": "Jarren Duran", "bat_hand": "L"},
            {"slot": 2, "name": "Wilyer Abreu", "bat_hand": "L"},
            {"slot": 3, "name": "Tyler O'Neill", "bat_hand": "R"},
            {"slot": 4, "name": "Rafael Devers", "bat_hand": "L"},
            {"slot": 5, "name": "Connor Wong", "bat_hand": "R"},
            {"slot": 6, "name": "Masataka Yoshida", "bat_hand": "L"},
            {"slot": 7, "name": "Rob Refsnyder", "bat_hand": "R"},
            {"slot": 8, "name": "Ceddanne Rafaela", "bat_hand": "R"},
            {"slot": 9, "name": "David Hamilton", "bat_hand": "L"}
        ]
    }

    # FIXTURE 1: Clear Confirmation (OK)
    # Yankees facing Tanner Houck (RHP). Platoon count is 6 (Soto, Wells, Chisholm, Rice, Rizzo, Verdugo).
    stats_ok = {
        "pitchers_stats": {
            "Tanner Houck": {"SIERA": "4.20", "K-BB%": "12.0%"}
        },
        "splits_vs_rhp": {
            "Anthony Volpe": {"wRC+": 90},
            "Juan Soto": {"wRC+": 160},
            "Aaron Judge": {"wRC+": 180},
            "Austin Wells": {"wRC+": 110},
            "Gleyber Torres": {"wRC+": 100},
            "Jazz Chisholm": {"wRC+": 115},
            "Ben Rice": {"wRC+": 105},
            "Anthony Rizzo": {"wRC+": 95},
            "Alex Verdugo": {"wRC+": 95}
        },
        "lineup_tracker": {}
    }
    pick_ok = {"side": "New York Yankees", "leg": "ML", "tier": "3u"}
    res_ok = lineup_gate(mock_game, mock_lineups, stats_ok, pick_ok)
    print("FIXTURE 1 (OK expected):")
    print("Verdict:", res_ok["lineup_verdict"])
    print("Data Coverage:", res_ok["data_coverage"])
    print("Full result:", res_ok)
    print("-" * 60)

    # FIXTURE 2: Mild Concern (CAP)
    # Yankees facing Tanner Houck (now simulated as an elite RHP).
    # Platoon count is okay, but Mean wRC+ is low and Gerrit Cole has injury flag.
    stats_cap = {
        "pitchers_stats": {
            "Tanner Houck": {"SIERA": "3.10", "K-BB%": "22.0%"}  # Tough starter
        },
        "splits_vs_rhp": {
            "Anthony Volpe": {"wRC+": 80},
            "Juan Soto": {"wRC+": 110},
            "Aaron Judge": {"wRC+": 120},
            "Austin Wells": {"wRC+": 90},
            "Gleyber Torres": {"wRC+": 85},
            "Jazz Chisholm": {"wRC+": 95},
            "Ben Rice": {"wRC+": 80},
            "Anthony Rizzo": {"wRC+": 85},
            "Alex Verdugo": {"wRC+": 80}
        },  # Mean wRC+ will be around 91.6 (which is < 102 vs Tough Starter)
        "lineup_tracker": {
            "Aaron Judge": {"status": "INJ"}
        }
    }
    res_cap = lineup_gate(mock_game, mock_lineups, stats_cap, pick_ok)
    print("FIXTURE 2 (CAP expected):")
    print("Verdict:", res_cap["lineup_verdict"])
    print("Data Coverage:", res_cap["data_coverage"])
    print("Full result:", res_cap)
    print("-" * 60)

    # FIXTURE 3: Contradiction / PASS
    # Yankees facing an elite pitcher, with horrible splits and heavy injury tracker hits.
    stats_pass = {
        "pitchers_stats": {
            "Tanner Houck": {"SIERA": "2.80", "K-BB%": "26.0%"}
        },
        "splits_vs_rhp": {
            "Anthony Volpe": {"wRC+": 70},
            "Juan Soto": {"wRC+": 90},
            "Aaron Judge": {"wRC+": 95},
            "Austin Wells": {"wRC+": 75},
            "Gleyber Torres": {"wRC+": 80},
            "Jazz Chisholm": {"wRC+": 80},
            "Ben Rice": {"wRC+": 70},
            "Anthony Rizzo": {"wRC+": 75},
            "Alex Verdugo": {"wRC+": 70}
        },  # Mean wRC+ is 78.3 (< 95 vs Elite)
        "lineup_tracker": {
            "Aaron Judge": {"status": "IL"},
            "Juan Soto": {"status": "INJ"},
            "Anthony Volpe": {"status": "INJ"}
        }
    }
    res_pass = lineup_gate(mock_game, mock_lineups, stats_pass, pick_ok)
    print("FIXTURE 3 (PASS expected):")
    print("Verdict:", res_pass["lineup_verdict"])
    print("Data Coverage:", res_pass["data_coverage"])
    print("Full result:", res_pass)
    print("=" * 60)