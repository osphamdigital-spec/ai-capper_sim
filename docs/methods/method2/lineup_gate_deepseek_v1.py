import datetime

#
# Lineup Gate: detects lineup-driven contradiction to a Method 1 side.
#
# The gate only demotes confidence (OK -> CAP -> PASS); it never upgrades.
# It checks two things that team-level stats miss:
# 1) Platoon stack vs. opposing starter handedness.
#    Compares lineup average split wOBA (weighted equally across 1-9)
#    against the team’s seasonal split wOBA for that hand.
#    Thresholds (relative to team split):
#       delta >= -0.015  → OK
#       -0.035 < delta < -0.015 → CAP (mild mismatch)
#       delta <= -0.035 → PASS (severe mismatch)
# 2) Resting regulars: using last 7 days of lineup_tracker,
#    identify players who appeared in a top-5 slot at least 5 times.
#    If such a regular is absent from today’s lineup and has a
#    season wOBA > 0.320 (and is not on IL/INJ), it’s a concern.
#    One such missing regular → CAP, two or more → PASS.
#
# The final verdict is the worst of the two signals (demote chain OK->CAP->PASS).
# If platoon data is insufficient (<5 batters with split data) it is ignored.
# Any missing data → OK to avoid false negatives.
#

def lineup_gate(game, lineups, stats, method1_pick):
    # Normalize side
    side = method1_pick.get("side", "").lower()
    if side in ("team_a", "a"):
        side_key = "team_a"
        opp_key = "team_b"
    elif side in ("team_b", "b"):
        side_key = "team_b"
        opp_key = "team_a"
    else:
        # unknown side, treat as OK
        return {
            "game_id": game.get("game_id", ""),
            "lineup_verdict": "OK",
            "lineup_lean": "support",
            "reason": "Unknown side; no contradiction detected."
        }

    # 1) Platoon stack
    side_team_id = game[side_key]["team_id"]
    opp_starter_hand = game[opp_key]["starter"]["hand"]

    team_splits_data = stats.get("team_splits", {})
    # support dict keyed by team_id
    team_split = None
    if isinstance(team_splits_data, dict):
        team_vals = team_splits_data.get(side_team_id, {})
        if opp_starter_hand == "L":
            team_split = team_vals.get("wOBA_vs_LHP")
        else:
            team_split = team_vals.get("wOBA_vs_RHP")

    split_source_name = "splits_vs_LHP" if opp_starter_hand == "L" else "splits_vs_RHP"
    split_data = stats.get(split_source_name, {})
    # Assume dict player_name -> {"wOBA": float}
    # could be list; handle both
    if isinstance(split_data, list):
        split_lookup = {entry["Player"]: entry["wOBA"] for entry in split_data if "Player" in entry and "wOBA" in entry}
    else:
        split_lookup = {name: v["wOBA"] for name, v in split_data.items() if isinstance(v, dict) and "wOBA" in v}

    side_lineup = lineups.get(side_key, [])
    split_wobas = []
    for batter in side_lineup:
        name = batter.get("name", "")
        woba = split_lookup.get(name)
        if woba is not None:
            split_wobas.append(woba)

    platoon_concern = 0  # 0=OK, 1=CAP, 2=PASS
    if len(split_wobas) >= 5 and team_split is not None and team_split > 0:
        avg_split = sum(split_wobas) / len(split_wobas)
        delta = avg_split - team_split
        if delta <= -0.035:
            platoon_concern = 2
        elif delta < -0.015:
            platoon_concern = 1

    # 2) Resting regulars
    tracker_data = stats.get("lineup_tracker", {})
    team_tracker = []
    if isinstance(tracker_data, dict):
        team_tracker = tracker_data.get(side_team_id, [])
    elif isinstance(tracker_data, list):
        # try to filter by team
        team_tracker = [e for e in tracker_data if e.get("team") == side_team_id]

    today_str = game.get("date", "")
    # parse date strings (expect "YYYY-MM-DD")
    try:
        today = datetime.datetime.strptime(today_str, "%Y-%m-%d").date()
    except:
        today = datetime.date.today()

    # last 7 days (strictly before today)
    recent_entries = []
    for e in team_tracker:
        try:
            d = datetime.datetime.strptime(e["date"], "%Y-%m-%d").date()
        except:
            continue
        if (today - d).days >= 1 and (today - d).days <= 7:
            recent_entries.append(e)

    # Count top-5 appearances per player
    regular_counts = {}
    for e in recent_entries:
        slot = e.get("slot")
        try:
            slot = int(slot)
        except:
            continue
        if slot in (1,2,3,4,5):
            player = e.get("player")
            if player:
                regular_counts[player] = regular_counts.get(player, 0) + 1

    # Determine regulars: >=5 appearances
    regulars = {p for p, cnt in regular_counts.items() if cnt >= 5}

    # Check for resting regulars
    today_lineup_names = set(b.get("name","") for b in side_lineup)
    season_woba_data = stats.get("player_season_woba", {})
    if isinstance(season_woba_data, list):
        woba_lookup = {e["player"]: e["wOBA"] for e in season_woba_data}  # adjust key?
    else:
        woba_lookup = season_woba_data  # assume dict name->wOBA

    missing_concern = 0
    missing_regulars = []
    for reg in regulars:
        if reg not in today_lineup_names:
            # check if officially injured
            reg_entries = [e for e in recent_entries if e.get("player") == reg]
            # take the most recent entry's flag (if any)
            reg_entries.sort(key=lambda x: x.get("date"), reverse=True)
            flag = ""
            if reg_entries:
                flag = reg_entries[0].get("flag","")
            if flag in ("INJ","IL"):
                continue  # forced absence, not a rest surprise
            # else resting
            woba = woba_lookup.get(reg, 0)
            if woba > 0.320:
                missing_regulars.append(reg)

    if len(missing_regulars) >= 2:
        missing_concern = 2
    elif len(missing_regulars) == 1:
        missing_concern = 1

    # Combine concerns (demote only, worst of the two)
    concern = max(platoon_concern, missing_concern)
    if concern == 2:
        verdict = "PASS"
        lean = "contradiction"
    elif concern == 1:
        verdict = "CAP"
        lean = "mild_concern"
    else:
        verdict = "OK"
        lean = "support"

    # Build reason string
    parts = []
    if platoon_concern > 0:
        parts.append(f"Platoon delta {delta:.3f} ({'severe' if platoon_concern==2 else 'mild'})")
    if missing_concern > 0:
        parts.append(f"Missing regular(s) with wOBA>.320: {', '.join(missing_regulars)}")
    reason = "; ".join(parts) if parts else "Lineup consistent with Method 1 side."

    return {
        "game_id": game.get("game_id", ""),
        "lineup_verdict": verdict,
        "lineup_lean": lean,
        "reason": reason
    }


if __name__ == "__main__":
    # Self-test with three fixtures
    # Minimal mock game/lineups/stats structures
    base_game = {
        "game_id": "TEST123",
        "date": "2025-06-10",
        "team_a": {
            "team_id": "NYY",
            "starter": {"hand": "R"}
        },
        "team_b": {
            "team_id": "BOS",
            "starter": {"hand": "L"}
        }
    }

    # Mock stats: we'll populate only needed ones
    def test_fixture(game, lineups, stats, side):
        method1_pick = {"side": side, "leg": "ML", "tier": "3u", "model_p": 0.62}
        return lineup_gate(game, lineups, stats, method1_pick)

    # --- Fixture 1: Clear confirm (OK) ---
    # side = team_a (NYY) vs LHP, team split wOBA .330, lineup avg .340 (good)
    game1 = dict(base_game)
    lineups_ok = {
        "team_a": [
            {"slot":1,"name":"Judge","pos":"RF","bat_hand":"R"},
            {"slot":2,"name":"Soto","pos":"DH","bat_hand":"L"},
            # ... fill to 9
            {"slot":9,"name":"Cabrera","pos":"3B","bat_hand":"R"}
        ],
        "team_b": [{"slot":1,"name":"Devers","pos":"DH","bat_hand":"L"}]  # minimal
    }
    stats_ok = {
        "team_splits": {"NYY": {"wOBA_vs_LHP": 0.330, "wOBA_vs_RHP": 0.320},
                        "BOS": {"wOBA_vs_LHP": 0.310, "wOBA_vs_RHP": 0.315}},
        "splits_vs_LHP": {
            "Judge": {"wOBA": 0.380}, "Soto": {"wOBA": 0.410}, "Cabrera": {"wOBA": 0.280}
        },
        "splits_vs_RHP": {},
        "player_season_woba": {"Judge": 0.400, "Soto": 0.420, "Cabrera": 0.290},
        "lineup_tracker": {
            "NYY": [
                {"date":"2025-06-09","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-09","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-08","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-08","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-07","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-07","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-06","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-06","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-05","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-05","player":"Soto","team":"NYY","slot":"2","flag":""}
            ]
        }
    }
    # Fill enough split wOBA entries for >=5 batters, but only 3 have data? To pass count check we need >=5. We'll add fake batters with wOBA >.330 so avg high.
    for i in range(4,10):
        name = f"Player{i}"
        stats_ok["splits_vs_LHP"][name] = {"wOBA": 0.350 + i*0.01}
    # lineup has 9, but we only put 3 names in the lineup; adjust lineup to include all 9 with names matching
    lineups_ok["team_a"] = [dict(slot=1,name="Judge",pos="RF",bat_hand="R"),
                            dict(slot=2,name="Soto",pos="DH",bat_hand="L")] + [
                                dict(slot=i,name=f"Player{i}",pos="UT",bat_hand="R") for i in range(3,10)] 
    res1 = test_fixture(game1, lineups_ok, stats_ok, side="team_a")
    print(res1)

    # --- Fixture 2: Mild concern (CAP) ---
    # side BOS, facing RHP, team split wOBA .315, lineup avg .295 (delta -0.020)
    game2 = dict(base_game)
    lineups_cap = {
        "team_a": [{"slot":1,"name":"Judge","pos":"RF","bat_hand":"R"}],
        "team_b": [
            {"slot":1,"name":"Devers","pos":"DH","bat_hand":"L"},
            {"slot":2,"name":"Story","pos":"SS","bat_hand":"R"},
            {"slot":3,"name":"Casas","pos":"1B","bat_hand":"L"},
            {"slot":4,"name":"Yoshida","pos":"LF","bat_hand":"L"},
            {"slot":5,"name":"Abreu","pos":"RF","bat_hand":"L"},
            {"slot":6,"name":"Duran","pos":"CF","bat_hand":"L"},
            {"slot":7,"name":"Valdez","pos":"2B","bat_hand":"R"},
            {"slot":8,"name":"McGuire","pos":"C","bat_hand":"L"},
            {"slot":9,"name":"Hamilton","pos":"SS","bat_hand":"R"}
        ]
    }
    stats_cap = {
        "team_splits": {"NYY": {"wOBA_vs_LHP": 0.330, "wOBA_vs_RHP": 0.320},
                        "BOS": {"wOBA_vs_LHP": 0.310, "wOBA_vs_RHP": 0.315}},
        "splits_vs_RHP": {
            "Devers": {"wOBA": 0.300}, "Story": {"wOBA": 0.290}, "Casas": {"wOBA": 0.280},
            "Yoshida": {"wOBA": 0.310}, "Abreu": {"wOBA": 0.295}, "Duran": {"wOBA": 0.285},
            "Valdez": {"wOBA": 0.275}, "McGuire": {"wOBA": 0.270}, "Hamilton": {"wOBA": 0.310}
        },
        "splits_vs_LHP": {},
        "player_season_woba": {},
        "lineup_tracker": {"BOS": []}
    }
    res2 = test_fixture(game2, lineups_cap, stats_cap, side="team_b")
    print(res2)

    # --- Fixture 3: Contradiction (PASS) ---
    # side NYY vs LHP, team split .330, lineup avg .290 (delta -0.040) + missing Judge (wOBA .400)
    game3 = dict(base_game)
    lineups_pass = {
        "team_a": [
            {"slot":1,"name":"Soto","pos":"DH","bat_hand":"L"},
            # missing Judge
            {"slot":3,"name":"Cabrera","pos":"3B","bat_hand":"R"},
            {"slot":4,"name":"Torres","pos":"2B","bat_hand":"R"},
            {"slot":5,"name":"Rizzo","pos":"1B","bat_hand":"L"},
            {"slot":6,"name":"LeMahieu","pos":"DH","bat_hand":"R"},
            {"slot":7,"name":"Bader","pos":"CF","bat_hand":"R"},
            {"slot":8,"name":"Trevino","pos":"C","bat_hand":"R"},
            {"slot":9,"name":"Peraza","pos":"SS","bat_hand":"R"}
        ],
        "team_b": [{"slot":1,"name":"Devers","pos":"DH","bat_hand":"L"}]
    }
    stats_pass = {
        "team_splits": {"NYY": {"wOBA_vs_LHP": 0.330, "wOBA_vs_RHP": 0.320},
                        "BOS": {"wOBA_vs_LHP": 0.310, "wOBA_vs_RHP": 0.315}},
        "splits_vs_LHP": {
            "Soto": {"wOBA": 0.300}, "Cabrera": {"wOBA": 0.280}, "Torres": {"wOBA": 0.290},
            "Rizzo": {"wOBA": 0.270}, "LeMahieu": {"wOBA": 0.260}, "Bader": {"wOBA": 0.300},
            "Trevino": {"wOBA": 0.285}, "Peraza": {"wOBA": 0.275}
        },
        "player_season_woba": {"Judge": 0.400, "Soto": 0.340},
        "lineup_tracker": {
            "NYY": [
                {"date":"2025-06-09","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-09","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-08","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-08","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-07","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-07","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-06","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-06","player":"Soto","team":"NYY","slot":"2","flag":""},
                {"date":"2025-06-05","player":"Judge","team":"NYY","slot":"1","flag":""},
                {"date":"2025-06-05","player":"Soto","team":"NYY","slot":"2","flag":""}
            ]
        }
    }
    res3 = test_fixture(game3, lineups_pass, stats_pass, side="team_a")
    print(res3)