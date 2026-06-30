# Lineup gate for confirmed MLB lineups.
#
# Thresholds:
# - Common case is OK. This gate only demotes Method 1; it never flips or promotes.
# - Split strength is measured from confirmed 1-9 hitters versus the listed starter hand.
# - We compare actual lineup quality to a team's own best-vs-hand build from the same split file.
# - CAP triggers on real but not fatal contradiction, typically:
#     * picked-side lineup shortfall >= 8 points vs best-vs-hand build, or
#     * 1 top-6 split regular absent / flagged, or
#     * selected bullpen has 2 more fatigued trusted relievers than opponent, or
#     * opponent shows a strong platoon-forward build.
# - PASS is reserved for stronger contradiction, typically:
#     * picked-side shortfall >= 18 plus absence/flag support, or
#     * 2 flagged top-6 absences, or
#     * picked-side shortfall >= 14 while opponent shows elite platoon stack
#       (actual split score >= 112 and 7+ platoon-edge bats), or
#     * combined concern points >= 5.
# - Missing source/file/field is treated as neutral. If data are not actionable, return OK.

import copy
import re
import unicodedata


SLOT_WEIGHTS = [1.22, 1.16, 1.12, 1.08, 1.03, 0.98, 0.93, 0.88, 0.84]
BAD_FLAGS = {"inj", "dnp", "il", "susp", "aaa"}
DECLARED_SOURCES = [
    "splits_vs_LHP",
    "splits_vs_RHP",
    "lineup_tracker",
    "Bullpen",
    "pitchers_xfip_siera",
]


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def norm_text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = value.lower().strip()
    value = value.replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    value = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def parse_float(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip().replace(",", "").replace("%", "")
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def flatten_records(obj):
    if obj is None:
        return []
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if isinstance(obj, dict):
        if isinstance(obj.get("records"), list):
            return [x for x in obj["records"] if isinstance(x, dict)]
        out = []
        for k, v in obj.items():
            if isinstance(v, list):
                out.extend([x for x in v if isinstance(x, dict)])
            elif isinstance(v, dict):
                rec = dict(v)
                if "player_name" not in rec:
                    rec["player_name"] = k
                out.append(rec)
        return out
    return []


def team_identifiers(game, side_key):
    ids = {norm_text(side_key)}
    entity = game.get(side_key)
    if isinstance(entity, dict):
        for k in ("name", "team_name", "abbr", "abbreviation", "code", "id", "mlb_id", "nickname"):
            if k in entity:
                ids.add(norm_text(entity.get(k)))
    elif entity is not None:
        ids.add(norm_text(entity))
    return {x for x in ids if x}


def map_pick_side(game, side_value):
    side_norm = norm_text(side_value)
    team_a_ids = team_identifiers(game, "team_a")
    team_b_ids = team_identifiers(game, "team_b")

    if side_norm in team_a_ids or side_norm in {"team a", "teama", "a", "away"}:
        return "team_a"
    if side_norm in team_b_ids or side_norm in {"team b", "teamb", "b", "home"}:
        return "team_b"
    return None


def extract_team_records(source_data, team_ids):
    if source_data is None:
        return []

    if isinstance(source_data, dict):
        for k, v in source_data.items():
            if norm_text(k) in team_ids:
                return flatten_records(v)
        teams = source_data.get("teams")
        if isinstance(teams, dict):
            for k, v in teams.items():
                if norm_text(k) in team_ids:
                    return flatten_records(v)

    records = flatten_records(source_data)
    if not records:
        return []

    matched = []
    untagged = []
    for rec in records:
        rec_team = norm_text(rec.get("team"))
        if rec_team:
            if rec_team in team_ids:
                matched.append(rec)
        else:
            untagged.append(rec)

    if matched:
        return matched
    if untagged and not matched:
        return untagged
    return []


def get_player_name(rec):
    return rec.get("player_name")


def starter_hand_for_team(game, side_key):
    entity = game.get(side_key, {})
    hand = None
    if isinstance(entity, dict):
        starter = entity.get("starter", {})
        if isinstance(starter, dict):
            hand = starter.get("hand")
    if not isinstance(hand, str):
        return None
    hand = hand.strip().upper()
    if hand.startswith("R"):
        return "R"
    if hand.startswith("L"):
        return "L"
    return None


def has_platoon_edge(bat_hand, opp_hand):
    if opp_hand not in {"L", "R"}:
        return False
    if not isinstance(bat_hand, str):
        return False
    bh = bat_hand.strip().upper()[:1]
    if bh == "S":
        return True
    if opp_hand == "R":
        return bh == "L"
    return bh == "R"


def player_split_score(rec):
    pa = parse_float(rec.get("PA"))
    wrc = parse_float(rec.get("wRC+"))
    woba = parse_float(rec.get("wOBA"))
    avg = parse_float(rec.get("AVG"))
    slg = parse_float(rec.get("SLG"))

    if pa is None and wrc is None and woba is None and avg is None and slg is None:
        return None, 0.0

    pa = 0.0 if pa is None else pa
    rel = clamp(pa / 150.0, 0.0, 1.0)

    wrc = 100.0 if wrc is None else wrc
    woba = 0.320 if woba is None else woba
    iso = 0.170
    if avg is not None and slg is not None:
        iso = max(0.0, slg - avg)

    wrc_reg = 100.0 + rel * (wrc - 100.0)
    woba_idx = 100.0 + 400.0 * (woba - 0.320)
    woba_reg = 100.0 + rel * (woba_idx - 100.0)
    iso_idx = 100.0 + 180.0 * (iso - 0.170)
    iso_reg = 100.0 + rel * (iso_idx - 100.0)

    score = 0.55 * wrc_reg + 0.30 * woba_reg + 0.15 * iso_reg
    return clamp(score, 70.0, 135.0), pa


def tracker_flags_by_player(tracker_records):
    latest = {}
    for rec in tracker_records:
        name = norm_text(get_player_name(rec))
        if not name:
            continue
        date_val = rec.get("game_date")
        date_key = str(date_val) if date_val is not None else ""
        flag = norm_text(rec.get("flag"))
        prev = latest.get(name)
        if prev is None or date_key >= prev[0]:
            latest[name] = (date_key, flag)
    return {k: v[1] for k, v in latest.items()}


def lineup_metrics(team_lineup, split_records, tracker_records, opp_starter_hand):
    if not team_lineup or opp_starter_hand not in {"L", "R"} or not split_records:
        return {
            "enough": False,
            "actual": 100.0,
            "best": 100.0,
            "shortfall": 0.0,
            "absent_regulars": 0,
            "flagged_absent": 0,
            "top5_weak": 0,
            "platoon_adv": 0,
        }

    score_map = {}
    pa_map = {}
    for rec in split_records:
        name = norm_text(get_player_name(rec))
        if not name:
            continue
        score, pa = player_split_score(rec)
        if score is None:
            continue
        score_map[name] = score
        pa_map[name] = pa

    if not score_map:
        return {
            "enough": False,
            "actual": 100.0,
            "best": 100.0,
            "shortfall": 0.0,
            "absent_regulars": 0,
            "flagged_absent": 0,
            "top5_weak": 0,
            "platoon_adv": 0,
        }

    tracker_flags = tracker_flags_by_player(tracker_records)
    lineup_names = set()
    actual_scores = []
    platoon_adv = 0

    for i, hitter in enumerate(team_lineup[:9]):
        nm = norm_text(hitter.get("name"))
        lineup_names.add(nm)
        score = score_map.get(nm, 100.0)
        actual_scores.append(score)
        if has_platoon_edge(hitter.get("bat_hand"), opp_starter_hand):
            platoon_adv += 1

    while len(actual_scores) < 9:
        actual_scores.append(100.0)

    total_w = sum(SLOT_WEIGHTS)
    actual = sum(s * w for s, w in zip(actual_scores[:9], SLOT_WEIGHTS)) / total_w

    eligible = []
    for nm, score in score_map.items():
        pa = pa_map.get(nm, 0.0) or 0.0
        if pa >= 35.0:
            eligible.append((nm, score, pa))
    if not eligible:
        eligible = [(nm, score, pa_map.get(nm, 0.0) or 0.0) for nm, score in score_map.items()]

    eligible_sorted = sorted(eligible, key=lambda x: (x[1], x[2]), reverse=True)
    best_scores = [x[1] for x in eligible_sorted[:9]]
    while len(best_scores) < 9:
        best_scores.append(100.0)
    best = sum(s * w for s, w in zip(best_scores[:9], SLOT_WEIGHTS)) / total_w
    shortfall = max(0.0, best - actual)

    regular_pool = [x for x in eligible_sorted if x[2] >= 60.0]
    if len(regular_pool) < 6:
        regular_pool = eligible_sorted[:6]
    else:
        regular_pool = regular_pool[:6]

    absent_regulars = 0
    flagged_absent = 0
    for nm, _, _ in regular_pool:
        if nm not in lineup_names:
            absent_regulars += 1
            if tracker_flags.get(nm) in BAD_FLAGS:
                flagged_absent += 1

    top5_weak = sum(1 for s in actual_scores[:5] if s <= 90.0)

    return {
        "enough": True,
        "actual": round(actual, 1),
        "best": round(best, 1),
        "shortfall": round(shortfall, 1),
        "absent_regulars": absent_regulars,
        "flagged_absent": flagged_absent,
        "top5_weak": top5_weak,
        "platoon_adv": platoon_adv,
    }


def bullpen_metrics(bullpen_records, pitcher_records):
    if not bullpen_records:
        return {"enough": False, "fatigued": 0, "extreme": 0}

    pitch_map = {}
    for rec in pitcher_records:
        nm = norm_text(get_player_name(rec))
        if nm:
            pitch_map[nm] = rec

    trusted = []
    for rec in bullpen_records:
        nm = norm_text(get_player_name(rec))
        if not nm:
            continue
        apps = parse_float(rec.get("appearances_last_6d"))
        if apps is None:
            continue

        pr = pitch_map.get(nm, {})
        gmli = parse_float(pr.get("gmLI"))
        stuff = parse_float(pr.get("Stuff+"))
        xfip = parse_float(pr.get("xFIP"))
        k_pct = parse_float(rec.get("K%"))
        bb_pct = parse_float(rec.get("BB%"))
        kb = None if k_pct is None or bb_pct is None else (k_pct - bb_pct)

        is_trusted = False
        if gmli is not None and gmli >= 1.05:
            is_trusted = True
        if stuff is not None and stuff >= 103.0:
            is_trusted = True
        if xfip is not None and xfip <= 3.90:
            is_trusted = True
        if kb is not None and kb >= 15.0:
            is_trusted = True

        if not is_trusted:
            continue

        leverage_rank = (
            gmli if gmli is not None else 0.0,
            -(xfip if xfip is not None else 9.99),
            stuff if stuff is not None else 0.0,
            kb if kb is not None else 0.0,
        )
        trusted.append((leverage_rank, apps))

    if not trusted:
        return {"enough": False, "fatigued": 0, "extreme": 0}

    trusted.sort(reverse=True)
    top = trusted[:4]
    fatigued = sum(1 for _, apps in top if apps >= 4.0)
    extreme = sum(1 for _, apps in top if apps >= 5.0)
    return {"enough": True, "fatigued": fatigued, "extreme": extreme}


def source_has_content(source_data):
    if source_data is None:
        return False
    if isinstance(source_data, list):
        return any(isinstance(x, dict) for x in source_data)
    if isinstance(source_data, dict):
        if isinstance(source_data.get("records"), list):
            return any(isinstance(x, dict) for x in source_data["records"])
        for v in source_data.values():
            if source_has_content(v):
                return True
        return False
    return False


def record_has_usable_payload(rec):
    if not isinstance(rec, dict):
        return False
    for k, v in rec.items():
        if k in {"team", "player_name"}:
            continue
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return True
    return False


def player_names_for_team_source(source_data, team_ids):
    names = set()
    for rec in extract_team_records(source_data, team_ids):
        if not record_has_usable_payload(rec):
            continue
        nm = norm_text(get_player_name(rec))
        if nm:
            names.add(nm)
    return names


def compute_data_coverage(game, lineups, stats):
    key_sources_present = [name for name in DECLARED_SOURCES if source_has_content(stats.get(name))]
    key_sources_missing = [name for name in DECLARED_SOURCES if name not in key_sources_present]

    side_source_names = {"team_a": set(), "team_b": set()}
    for side_key in ("team_a", "team_b"):
        team_ids = team_identifiers(game, side_key)
        for source_name in DECLARED_SOURCES:
            side_source_names[side_key].update(player_names_for_team_source(stats.get(source_name), team_ids))

    hitters_resolved = 0
    for side_key in ("team_a", "team_b"):
        lineup = lineups.get(side_key) or []
        for i in range(9):
            hitter = lineup[i] if i < len(lineup) and isinstance(lineup[i], dict) else {}
            nm = norm_text(hitter.get("name"))
            if nm and nm in side_source_names[side_key]:
                hitters_resolved += 1

    return {
        "hitters_resolved": hitters_resolved,
        "hitters_total": 18,
        "key_sources_present": key_sources_present,
        "key_sources_missing": key_sources_missing,
    }


def lineup_gate(game, lineups, stats, method1_pick) -> dict:
    game_id = game.get("game_id")
    data_coverage = compute_data_coverage(game, lineups, stats)
    pick_side_raw = method1_pick.get("side")
    pick_side = map_pick_side(game, pick_side_raw)

    if pick_side not in {"team_a", "team_b"}:
        return {
            "game_id": game_id,
            "lineup_verdict": "OK",
            "lineup_lean": pick_side_raw,
            "reason": "No actionable lineup gate: could not map pick side to team_a/team_b.",
            "data_coverage": data_coverage,
        }

    opp_side = "team_b" if pick_side == "team_a" else "team_a"
    pick_lineup = lineups.get(pick_side) or []
    opp_lineup = lineups.get(opp_side) or []

    pick_team_ids = team_identifiers(game, pick_side)
    opp_team_ids = team_identifiers(game, opp_side)

    pick_opp_starter_hand = starter_hand_for_team(game, opp_side)
    opp_opp_starter_hand = starter_hand_for_team(game, pick_side)

    pick_split_source = "splits_vs_LHP" if pick_opp_starter_hand == "L" else "splits_vs_RHP" if pick_opp_starter_hand == "R" else None
    opp_split_source = "splits_vs_LHP" if opp_opp_starter_hand == "L" else "splits_vs_RHP" if opp_opp_starter_hand == "R" else None

    pick_split_records = extract_team_records(stats.get(pick_split_source), pick_team_ids) if pick_split_source else []
    opp_split_records = extract_team_records(stats.get(opp_split_source), opp_team_ids) if opp_split_source else []

    tracker_pick = extract_team_records(stats.get("lineup_tracker"), pick_team_ids)
    tracker_opp = extract_team_records(stats.get("lineup_tracker"), opp_team_ids)

    bullpen_pick = extract_team_records(stats.get("Bullpen"), pick_team_ids)
    bullpen_opp = extract_team_records(stats.get("Bullpen"), opp_team_ids)
    pitcher_pick = extract_team_records(stats.get("pitchers_xfip_siera"), pick_team_ids)
    pitcher_opp = extract_team_records(stats.get("pitchers_xfip_siera"), opp_team_ids)

    pick_metrics = lineup_metrics(pick_lineup, pick_split_records, tracker_pick, pick_opp_starter_hand)
    opp_metrics = lineup_metrics(opp_lineup, opp_split_records, tracker_opp, opp_opp_starter_hand)
    pick_pen = bullpen_metrics(bullpen_pick, pitcher_pick)
    opp_pen = bullpen_metrics(bullpen_opp, pitcher_opp)

    concern = 0
    notes = []

    if pick_metrics["enough"]:
        if pick_metrics["shortfall"] >= 18.0:
            concern += 3
            notes.append(f"picked lineup is {pick_metrics['shortfall']:.1f} pts below best-vs-{pick_opp_starter_hand} build")
        elif pick_metrics["shortfall"] >= 14.0:
            concern += 2
            notes.append(f"picked lineup is {pick_metrics['shortfall']:.1f} pts below best-vs-{pick_opp_starter_hand} build")
        elif pick_metrics["shortfall"] >= 8.0:
            concern += 1
            notes.append(f"picked lineup is {pick_metrics['shortfall']:.1f} pts below best-vs-{pick_opp_starter_hand} build")

        if pick_metrics["flagged_absent"] >= 2:
            concern += 2
            notes.append(f"{pick_metrics['flagged_absent']} top split regulars are out/flagged")
        elif pick_metrics["flagged_absent"] == 1:
            concern += 1
            notes.append("1 top split regular is out/flagged")
        elif pick_metrics["absent_regulars"] >= 1:
            concern += 1
            notes.append(f"{pick_metrics['absent_regulars']} top split regulars missing from lineup")

        if pick_metrics["top5_weak"] >= 3:
            concern += 2
            notes.append(f"{pick_metrics['top5_weak']} weak split bats sit in the top five slots")
        elif pick_metrics["top5_weak"] >= 2:
            concern += 1
            notes.append(f"{pick_metrics['top5_weak']} weak split bats sit in the top five slots")

        if pick_metrics["platoon_adv"] <= 3 and pick_metrics["actual"] <= 98.0:
            concern += 1
            notes.append("picked lineup lacks much platoon leverage")

    if opp_metrics["enough"]:
        if opp_metrics["actual"] >= 114.0 and opp_metrics["shortfall"] <= 4.0 and opp_metrics["platoon_adv"] >= 7:
            concern += 2
            notes.append(f"opponent shows elite platoon stack vs {opp_opp_starter_hand}")
        elif opp_metrics["actual"] >= 108.0 and opp_metrics["shortfall"] <= 6.0 and opp_metrics["platoon_adv"] >= 6:
            concern += 1
            notes.append(f"opponent lineup is strong and platoon-forward vs {opp_opp_starter_hand}")

    pen_diff = 0
    if pick_pen["enough"] and opp_pen["enough"]:
        pen_diff = pick_pen["fatigued"] - opp_pen["fatigued"]
        if pick_pen["fatigued"] >= 3 and opp_pen["fatigued"] == 0:
            concern += 2
            notes.append("picked bullpen has 3 fatigued trusted relievers while opponent pen is fresh")
        elif pen_diff >= 2:
            concern += 1
            notes.append("picked bullpen is more taxed in trusted leverage arms")

        if pick_pen["extreme"] >= 2 and opp_pen["extreme"] == 0:
            concern += 1
            notes.append("picked bullpen has multiple extreme-use leverage arms")

    if pick_metrics["enough"] and opp_metrics["enough"]:
        if pick_metrics["shortfall"] >= 14.0 and opp_metrics["actual"] >= 108.0:
            concern += 1

    hard_pass = False
    if pick_metrics["enough"] and (
        pick_metrics["shortfall"] >= 22.0
        or (pick_metrics["shortfall"] >= 18.0 and (pick_metrics["flagged_absent"] >= 1 or pick_metrics["absent_regulars"] >= 2))
        or (pick_metrics["flagged_absent"] >= 2 and pick_metrics["shortfall"] >= 12.0)
    ):
        hard_pass = True

    if pick_metrics["enough"] and opp_metrics["enough"]:
        if pick_metrics["shortfall"] >= 14.0 and opp_metrics["actual"] >= 112.0 and opp_metrics["platoon_adv"] >= 7:
            hard_pass = True

    if concern >= 5:
        hard_pass = True

    if hard_pass:
        verdict = "PASS"
        lean = "none"
    elif concern >= 2:
        verdict = "CAP"
        lean = "none"
    else:
        verdict = "OK"
        lean = pick_side_raw

    if verdict == "OK":
        if pick_metrics["enough"] or opp_metrics["enough"] or (pick_pen["enough"] and opp_pen["enough"]):
            reason = "No meaningful lineup contradiction from confirmed order."
            if pick_metrics["enough"]:
                reason += f" Picked side actual vs-hand score {pick_metrics['actual']:.1f}"
                reason += f" with only {pick_metrics['shortfall']:.1f} pts of shortfall."
        else:
            reason = "No actionable lineup contradiction from available lineup data."
    else:
        reason = "; ".join(notes[:4]) if notes else "Confirmed lineup contradicts the pick."
        if verdict == "CAP":
            reason = "Mild lineup concern: " + reason + "."
        else:
            reason = "Lineup contradiction: " + reason + "."

    return {
        "game_id": game_id,
        "lineup_verdict": verdict,
        "lineup_lean": lean,
        "reason": reason,
        "data_coverage": data_coverage,
    }


if __name__ == "__main__":
    base_game = {
        "game_id": "TEST-MLB-001",
        "team_a": {
            "name": "Roaders",
            "abbr": "ROA",
            "starter": {"hand": "L"},
        },
        "team_b": {
            "name": "Homers",
            "abbr": "HOM",
            "starter": {"hand": "R"},
        },
    }

    base_stats = {
        "splits_vs_RHP": {
            "team_a": [
                {"team": "ROA", "player_name": "Slugger One", "wRC+": 160, "wOBA": 0.390, "AVG": 0.280, "SLG": 0.560, "PA": 180},
                {"team": "ROA", "player_name": "OnBase Two", "wRC+": 140, "wOBA": 0.370, "AVG": 0.290, "SLG": 0.470, "PA": 170},
                {"team": "ROA", "player_name": "Switch Three", "wRC+": 125, "wOBA": 0.350, "AVG": 0.265, "SLG": 0.450, "PA": 150},
                {"team": "ROA", "player_name": "Cleanup Four", "wRC+": 130, "wOBA": 0.360, "AVG": 0.275, "SLG": 0.500, "PA": 160},
                {"team": "ROA", "player_name": "Lefty Five", "wRC+": 110, "wOBA": 0.335, "AVG": 0.250, "SLG": 0.430, "PA": 140},
                {"team": "ROA", "player_name": "Solid Six", "wRC+": 105, "wOBA": 0.330, "AVG": 0.245, "SLG": 0.410, "PA": 120},
                {"team": "ROA", "player_name": "Catch Seven", "wRC+": 95, "wOBA": 0.315, "AVG": 0.230, "SLG": 0.380, "PA": 100},
                {"team": "ROA", "player_name": "Speed Eight", "wRC+": 90, "wOBA": 0.305, "AVG": 0.245, "SLG": 0.350, "PA": 110},
                {"team": "ROA", "player_name": "Nine Man", "wRC+": 88, "wOBA": 0.300, "AVG": 0.220, "SLG": 0.340, "PA": 90},
                {"team": "ROA", "player_name": "Bench Weak", "wRC+": 70, "wOBA": 0.280, "AVG": 0.200, "SLG": 0.300, "PA": 40},
                {"team": "ROA", "player_name": "Bench Light", "wRC+": 76, "wOBA": 0.288, "AVG": 0.210, "SLG": 0.315, "PA": 38},
            ]
        },
        "splits_vs_LHP": {
            "team_b": [
                {"team": "HOM", "player_name": "Right Mash", "wRC+": 145, "wOBA": 0.382, "AVG": 0.276, "SLG": 0.532, "PA": 155},
                {"team": "HOM", "player_name": "Switch Pop", "wRC+": 134, "wOBA": 0.368, "AVG": 0.268, "SLG": 0.490, "PA": 148},
                {"team": "HOM", "player_name": "Right Three", "wRC+": 128, "wOBA": 0.356, "AVG": 0.263, "SLG": 0.475, "PA": 135},
                {"team": "HOM", "player_name": "Right Four", "wRC+": 121, "wOBA": 0.346, "AVG": 0.255, "SLG": 0.452, "PA": 126},
                {"team": "HOM", "player_name": "Left Neutral", "wRC+": 92, "wOBA": 0.309, "AVG": 0.238, "SLG": 0.360, "PA": 118},
                {"team": "HOM", "player_name": "Switch Six", "wRC+": 115, "wOBA": 0.338, "AVG": 0.249, "SLG": 0.430, "PA": 122},
                {"team": "HOM", "player_name": "Right Seven", "wRC+": 110, "wOBA": 0.334, "AVG": 0.246, "SLG": 0.418, "PA": 116},
                {"team": "HOM", "player_name": "Left Eight", "wRC+": 85, "wOBA": 0.300, "AVG": 0.231, "SLG": 0.340, "PA": 108},
                {"team": "HOM", "player_name": "Right Nine", "wRC+": 102, "wOBA": 0.326, "AVG": 0.242, "SLG": 0.402, "PA": 111},
                {"team": "HOM", "player_name": "Left Bench", "wRC+": 78, "wOBA": 0.292, "AVG": 0.225, "SLG": 0.325, "PA": 44},
            ]
        },
        "lineup_tracker": {
            "team_a": [
                {"team": "ROA", "player_name": "Slugger One", "game_date": "2026-06-29", "flag": ""},
                {"team": "ROA", "player_name": "OnBase Two", "game_date": "2026-06-29", "flag": ""},
                {"team": "ROA", "player_name": "Cleanup Four", "game_date": "2026-06-29", "flag": ""},
                {"team": "ROA", "player_name": "Bench Weak", "game_date": "2026-06-29", "flag": ""},
            ],
            "team_b": [
                {"team": "HOM", "player_name": "Right Mash", "game_date": "2026-06-29", "flag": ""},
                {"team": "HOM", "player_name": "Switch Pop", "game_date": "2026-06-29", "flag": ""},
            ],
        },
        "Bullpen": {
            "team_a": [
                {"team": "ROA", "player_name": "Closer Ace", "appearances_last_6d": 2, "K%": 31, "BB%": 7},
                {"team": "ROA", "player_name": "Setup A", "appearances_last_6d": 2, "K%": 29, "BB%": 8},
                {"team": "ROA", "player_name": "Setup B", "appearances_last_6d": 1, "K%": 28, "BB%": 9},
                {"team": "ROA", "player_name": "Middle C", "appearances_last_6d": 2, "K%": 24, "BB%": 9},
            ],
            "team_b": [
                {"team": "HOM", "player_name": "Closer Home", "appearances_last_6d": 2, "K%": 30, "BB%": 7},
                {"team": "HOM", "player_name": "Setup Home A", "appearances_last_6d": 1, "K%": 27, "BB%": 8},
                {"team": "HOM", "player_name": "Setup Home B", "appearances_last_6d": 2, "K%": 25, "BB%": 8},
                {"team": "HOM", "player_name": "Middle Home", "appearances_last_6d": 2, "K%": 22, "BB%": 9},
            ],
        },
        "pitchers_xfip_siera": {
            "team_a": [
                {"team": "ROA", "player_name": "Closer Ace", "xFIP": 2.95, "gmLI": 1.90, "Stuff+": 114},
                {"team": "ROA", "player_name": "Setup A", "xFIP": 3.20, "gmLI": 1.45, "Stuff+": 109},
                {"team": "ROA", "player_name": "Setup B", "xFIP": 3.55, "gmLI": 1.22, "Stuff+": 105},
                {"team": "ROA", "player_name": "Middle C", "xFIP": 3.88, "gmLI": 0.92, "Stuff+": 101},
            ],
            "team_b": [
                {"team": "HOM", "player_name": "Closer Home", "xFIP": 3.05, "gmLI": 1.82, "Stuff+": 112},
                {"team": "HOM", "player_name": "Setup Home A", "xFIP": 3.30, "gmLI": 1.36, "Stuff+": 108},
                {"team": "HOM", "player_name": "Setup Home B", "xFIP": 3.65, "gmLI": 1.12, "Stuff+": 103},
                {"team": "HOM", "player_name": "Middle Home", "xFIP": 4.05, "gmLI": 0.88, "Stuff+": 99},
            ],
        },
    }

    lineup_ok = {
        "team_a": [
            {"slot": 1, "name": "OnBase Two", "pos": "2B", "bat_hand": "L"},
            {"slot": 2, "name": "Slugger One", "pos": "RF", "bat_hand": "L"},
            {"slot": 3, "name": "Cleanup Four", "pos": "1B", "bat_hand": "R"},
            {"slot": 4, "name": "Switch Three", "pos": "3B", "bat_hand": "S"},
            {"slot": 5, "name": "Lefty Five", "pos": "DH", "bat_hand": "L"},
            {"slot": 6, "name": "Solid Six", "pos": "CF", "bat_hand": "R"},
            {"slot": 7, "name": "Catch Seven", "pos": "C", "bat_hand": "R"},
            {"slot": 8, "name": "Speed Eight", "pos": "SS", "bat_hand": "L"},
            {"slot": 9, "name": "Nine Man", "pos": "LF", "bat_hand": "R"},
        ],
        "team_b": [
            {"slot": 1, "name": "Left Neutral", "pos": "LF", "bat_hand": "L"},
            {"slot": 2, "name": "Right Mash", "pos": "1B", "bat_hand": "R"},
            {"slot": 3, "name": "Switch Pop", "pos": "DH", "bat_hand": "S"},
            {"slot": 4, "name": "Left Eight", "pos": "CF", "bat_hand": "L"},
            {"slot": 5, "name": "Right Three", "pos": "3B", "bat_hand": "R"},
            {"slot": 6, "name": "Left Bench", "pos": "RF", "bat_hand": "L"},
            {"slot": 7, "name": "Right Four", "pos": "2B", "bat_hand": "R"},
            {"slot": 8, "name": "Right Nine", "pos": "SS", "bat_hand": "R"},
            {"slot": 9, "name": "Switch Six", "pos": "C", "bat_hand": "S"},
        ],
    }

    stats_cap = copy.deepcopy(base_stats)
    stats_cap["lineup_tracker"]["team_a"] = [
        {"team": "ROA", "player_name": "Slugger One", "game_date": "2026-06-30", "flag": "DNP"},
        {"team": "ROA", "player_name": "OnBase Two", "game_date": "2026-06-30", "flag": ""},
        {"team": "ROA", "player_name": "Cleanup Four", "game_date": "2026-06-30", "flag": ""},
    ]
    stats_cap["Bullpen"]["team_a"] = [
        {"team": "ROA", "player_name": "Closer Ace", "appearances_last_6d": 4, "K%": 31, "BB%": 7},
        {"team": "ROA", "player_name": "Setup A", "appearances_last_6d": 4, "K%": 29, "BB%": 8},
        {"team": "ROA", "player_name": "Setup B", "appearances_last_6d": 2, "K%": 28, "BB%": 9},
        {"team": "ROA", "player_name": "Middle C", "appearances_last_6d": 3, "K%": 24, "BB%": 9},
    ]
    lineup_cap = {
        "team_a": [
            {"slot": 1, "name": "OnBase Two", "pos": "2B", "bat_hand": "L"},
            {"slot": 2, "name": "Bench Weak", "pos": "RF", "bat_hand": "R"},
            {"slot": 3, "name": "Cleanup Four", "pos": "1B", "bat_hand": "R"},
            {"slot": 4, "name": "Switch Three", "pos": "3B", "bat_hand": "S"},
            {"slot": 5, "name": "Lefty Five", "pos": "DH", "bat_hand": "L"},
            {"slot": 6, "name": "Solid Six", "pos": "CF", "bat_hand": "R"},
            {"slot": 7, "name": "Catch Seven", "pos": "C", "bat_hand": "R"},
            {"slot": 8, "name": "Speed Eight", "pos": "SS", "bat_hand": "L"},
            {"slot": 9, "name": "Nine Man", "pos": "LF", "bat_hand": "R"},
        ],
        "team_b": lineup_ok["team_b"],
    }

    stats_pass = copy.deepcopy(base_stats)
    stats_pass["lineup_tracker"]["team_a"] = [
        {"team": "ROA", "player_name": "Slugger One", "game_date": "2026-06-30", "flag": "IL"},
        {"team": "ROA", "player_name": "OnBase Two", "game_date": "2026-06-30", "flag": "DNP"},
        {"team": "ROA", "player_name": "Cleanup Four", "game_date": "2026-06-30", "flag": ""},
    ]
    stats_pass["Bullpen"]["team_a"] = [
        {"team": "ROA", "player_name": "Closer Ace", "appearances_last_6d": 5, "K%": 31, "BB%": 7},
        {"team": "ROA", "player_name": "Setup A", "appearances_last_6d": 5, "K%": 29, "BB%": 8},
        {"team": "ROA", "player_name": "Setup B", "appearances_last_6d": 4, "K%": 28, "BB%": 9},
        {"team": "ROA", "player_name": "Middle C", "appearances_last_6d": 2, "K%": 24, "BB%": 9},
    ]
    stats_pass["Bullpen"]["team_b"] = [
        {"team": "HOM", "player_name": "Closer Home", "appearances_last_6d": 1, "K%": 30, "BB%": 7},
        {"team": "HOM", "player_name": "Setup Home A", "appearances_last_6d": 1, "K%": 27, "BB%": 8},
        {"team": "HOM", "player_name": "Setup Home B", "appearances_last_6d": 1, "K%": 25, "BB%": 8},
        {"team": "HOM", "player_name": "Middle Home", "appearances_last_6d": 1, "K%": 22, "BB%": 9},
    ]
    lineup_pass = {
        "team_a": [
            {"slot": 1, "name": "Bench Weak", "pos": "RF", "bat_hand": "R"},
            {"slot": 2, "name": "Bench Light", "pos": "LF", "bat_hand": "R"},
            {"slot": 3, "name": "Cleanup Four", "pos": "1B", "bat_hand": "R"},
            {"slot": 4, "name": "Lefty Five", "pos": "DH", "bat_hand": "L"},
            {"slot": 5, "name": "Solid Six", "pos": "CF", "bat_hand": "R"},
            {"slot": 6, "name": "Catch Seven", "pos": "C", "bat_hand": "R"},
            {"slot": 7, "name": "Speed Eight", "pos": "SS", "bat_hand": "L"},
            {"slot": 8, "name": "Nine Man", "pos": "2B", "bat_hand": "R"},
            {"slot": 9, "name": "Unknown Fill", "pos": "3B", "bat_hand": "R"},
        ],
        "team_b": [
            {"slot": 1, "name": "Right Mash", "pos": "1B", "bat_hand": "R"},
            {"slot": 2, "name": "Switch Pop", "pos": "DH", "bat_hand": "S"},
            {"slot": 3, "name": "Right Three", "pos": "3B", "bat_hand": "R"},
            {"slot": 4, "name": "Right Four", "pos": "2B", "bat_hand": "R"},
            {"slot": 5, "name": "Switch Six", "pos": "C", "bat_hand": "S"},
            {"slot": 6, "name": "Right Seven", "pos": "RF", "bat_hand": "R"},
            {"slot": 7, "name": "Right Nine", "pos": "SS", "bat_hand": "R"},
            {"slot": 8, "name": "Left Neutral", "pos": "LF", "bat_hand": "L"},
            {"slot": 9, "name": "Left Eight", "pos": "CF", "bat_hand": "L"},
        ],
    }

    pick = {"side": "team_a", "leg": "ML", "tier": "1u", "model_p": 0.56}

    fixtures = [
        ("ok", base_game, lineup_ok, base_stats, pick),
        ("cap", base_game, lineup_cap, stats_cap, pick),
        ("pass", base_game, lineup_pass, stats_pass, pick),
    ]

    for label, game, lineup, stats, method_pick in fixtures:
        result = lineup_gate(game, lineup, stats, method_pick)
        print(label + " verdict=" + result["lineup_verdict"] + " data_coverage=" + str(result["data_coverage"]))