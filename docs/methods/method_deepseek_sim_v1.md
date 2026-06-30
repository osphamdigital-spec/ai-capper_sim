# PROPRIETARY MLB HANDICAPPING METHOD — "DISPERSION EDGE"

Owner: Desk — deepseek
Status: Permanent Method Document — governs every game.
Execution Declaration: **Option B (runnable, stdlib-only Python 3.10+)**

---

## SECTION 1 — PHILOSOPHY

MLB betting edge arises because the market over-weights raw ERA, treats bullpen rest as binary, and prices the mean of the run distribution while ignoring its shape. This method exploits the gap between FIP-based true skill and surface results, continuous bullpen fatigue, and platoon-adjusted run environments. Six materially distinct game-path scenarios — each with its own total and an explicit winner derived from its run values — capture non-linearities the implied odds cannot reproduce. The dispersion verdict filters games whose run environment is too chaotic to trust the distribution shape.

---

## SECTION 2 — SCENARIO CONSTRUCTION

Exactly 6 scenarios. Six capture the key pitching / offense / bullpen interactions without over-fitting sparse inputs. Each scenario is a different game path with its own innings split, bullpen usage, and a winner that follows from its computed runs.

| Title | Game path |
|---|---|
| A Starter Dominates | Team A starter 7 IP, suppresses B; A's runs forced above B's. |
| B Starter Dominates | Team B starter 7 IP, suppresses A; B's runs forced above A's. |
| High-Scoring Shootout | Both starters chased at 4 IP, bullpens taxed; winner = higher team_woba. |
| Bullpen Collapse Late | Both starters 6 IP; the collapsing bullpen's team loses. |
| Pitchers' Duel | Both starters 7 IP, low scoring; winner = higher composite skill. |
| Comeback / Wild | Both starters 5 IP, bullpen-heavy; winner = higher team_woba. |

Scenarios are ordered by descending weight after all adjustments; `scenario_id` is assigned 1…6 from that order (never bound to scenario type).

---

## SECTION 3 — WEIGHTING LOGIC

Weights are real-probability estimates built sequentially, then clipped at 0 and re-normalised to sum 1.0.

**3.1 Composite starter skill**
`skill = (k_pct − bb_pct) + 0.5×(1.0 − hr9×0.5) + 0.3×(gb_pct/10)`
Rookie/debut (`gs==0 and ip==0`): k=20, bb=8, hr9=1.20, gb=43.

**3.2 Base weights** — higher-skill starter's dominance scenario gets 0.28, the other 0.18; Duel 0.22, Shootout 0.16, Bullpen Collapse 0.10, Comeback/Wild 0.06.

**3.3 Days rest** — `days_rest ≥ 5`: +0.04 to that starter's dominance, removed proportionally from the other five. `days_rest ≤ 3`: −0.04 from dominance, split +0.02 Shootout / +0.02 Bullpen Collapse.

**3.4 Platoon** (`offense.vs_hand.available`) — `platoon_edge = vs_hand.woba − team_woba`. If `> 0.010`: opponent dominance −0.03, Shootout +0.02, Comeback/Wild +0.01. If `< −0.010`: reverse, capped at available weight.

**3.5 Bullpen fatigue** — depleted if `bullpen_ip_last_3d > 10.0` or `bullpen_ip_last_7d > 24.0` (skip if `available == false`). Depleted team: −0.04 dominance, −0.04 Duel, +0.04 Shootout, +0.04 Bullpen Collapse (partial if insufficient weight).

**3.6 Park & weather** — `park_factor_runs ≥ 1.08`: Shootout +0.02, Duel −0.02; `≤ 0.92`: reverse. Wind `out_*` with `wind_speed_mph ≥ 10` (weather available): Shootout +0.02, Duel −0.02.

Clip negatives to 0, normalise, round weights to 4 dp, true the last weight so the sum is exactly 1.0.

---

## SECTION 4 — RUN ENVIRONMENT MODEL

No shared-total scaling: each scenario carries its own total, driven by its game path, so the dispersion metric has real signal.

**4.1 Environment terms**
`temp_adj = (temp_f − 72) × 0.012` (if weather available, else 0).
`wind_adj = min(wind_speed_mph × 0.015, 0.5)` for `out_*`; `max(−wind_speed_mph × 0.01, −0.5)` for `in`; else 0.
`weather_add = temp_adj + wind_adj`. Each team receives `weather_add / 2`.

**4.2 Starter runs per 6 IP**
`base_runs6 = fip × 0.65 + hr9 × 0.5 + 0.5` (rookie = 3.83). Platoon: `+ (opp_vs_hand.woba − opp_team_woba) × 4.0` when available.

**4.3 Bullpen runs per 3 IP** — `pen_fip / 3.0`, times a multiplier: 1.0 normal, 1.3 depleted, 1.5 for the collapsing team in the Bullpen Collapse scenario.

**4.4 Per-scenario runs** — for starter innings split `(a_sIP, b_sIP)` and scenario-specific adjusted starter runs6 / bullpen multipliers:
```
raw_a = (adj_runs6_b / 6) × b_sIP + (pen3_b × bp_mult_b / 3) × (9 − b_sIP)
raw_b = (adj_runs6_a / 6) × a_sIP + (pen3_a × bp_mult_a / 3) × (9 − a_sIP)
team_a_runs = round(max(raw_a × park_factor_runs + weather_add/2, 0), 2)
team_b_runs = round(max(raw_b × park_factor_runs + weather_add/2, 0), 2)
```
Scenario adjustments: dominance −0.8 to the dominant starter's runs6, +0.8 to the opponent's, 7/5 (or 5/7) innings; Shootout +1.5 both, 4/4 innings, bullpens ×1.3; Duel −0.8 both, 7/7; Bullpen Collapse 6/6 with collapse-side ×1.5; Comeback/Wild 5/5 unadjusted.

**4.5 Winner derivation (no ties)** — the intended winner is enforced *unconditionally* on the computed runs: if A is intended and `a ≤ b`, set `a = round(b + 0.01, 2)`; if B is intended and `b ≤ a`, set `b = round(a + 0.01, 2)`. `winner_flag_team_a` then equals 1 iff `team_a_runs > team_b_runs`, by construction. Bullpen-collapse loser is the depleted team, else the higher `pen_fip`.

---

## SECTION 5 — EDGE GATE (SIDE)

Backend uses `model_p` (P(team A wins) from weights) vs market `implied_p`.
3u: edge ≥ 0.055 · 1u: 0.035 ≤ edge < 0.055 · LEAN: 0.015 ≤ edge < 0.035 · PASS: < 0.015.
Override: `model_p > 0.70` and `implied_p ≤ 0.55` → force 3u.

---

## SECTION 6 — DISPERSION RULES

Weighted SD of total_runs across the 6 scenarios:
`mean_total = Σ w·total`, `sd = sqrt(Σ w·(total − mean_total)²)`.
OK: sd ≤ 2.20 · CAP: 2.20 < sd ≤ 3.00 · PASS: sd > 3.00 (kills the pick). Demote-only.

---

## SECTION 7 — TOTALS GATE

`gap = |mean_total − market_total|`.
3u: gap ≥ 1.00 · 1u: 0.70 ≤ gap < 1.00 · LEAN: 0.40 ≤ gap < 0.70 · PASS: < 0.40.
Modifiers: roof dome/closed → thresholds −0.15; `park_factor_runs ≥ 1.10` or `≤ 0.90` → +0.10.

---

## SECTION 8 — EXECUTION DECLARATION

**Option B — RUNNABLE CODE.** The function below accepts one input-contract dict and returns the required JSON object. Standard library only (`math`, `json`), no undefined helpers, runs unmodified on Python 3.10+.

```python
import math
import json

def generate_scenario_table(game):
    park = game["park"]
    weather = game["weather"]
    team_a = game["team_a"]
    team_b = game["team_b"]

    def is_rookie(starter):
        return starter["gs"] == 0 and starter["ip"] == 0

    def starter_skill(st):
        if is_rookie(st):
            k, bb, hr9, gb = 20.0, 8.0, 1.2, 43.0
        else:
            k = st["k_pct"]; bb = st["bb_pct"]; hr9 = st["hr9"]; gb = st["gb_pct"]
        return (k - bb) + 0.5 * (1.0 - hr9 * 0.5) + 0.3 * (gb / 10.0)

    def starter_runs6(starter, opp_offense):
        if is_rookie(starter):
            base = 3.83
        else:
            base = starter["fip"] * 0.65 + starter["hr9"] * 0.5 + 0.5
        vs = opp_offense.get("vs_hand")
        if vs and vs.get("available", False):
            platoon_edge = vs["woba"] - opp_offense["team_woba"]
            return base + platoon_edge * 4.0
        return base

    def bullpen_runs3_base(bullpen):
        return bullpen["pen_fip"] / 3.0

    def is_bullpen_depleted(bullpen):
        if not bullpen.get("available", True):
            return False
        return (bullpen["bullpen_ip_last_3d"] > 10.0 or
                bullpen["bullpen_ip_last_7d"] > 24.0)

    skill_a = starter_skill(team_a["starter"])
    skill_b = starter_skill(team_b["starter"])

    if skill_a > skill_b:
        w_a_dom, w_b_dom = 0.28, 0.18
    else:
        w_a_dom, w_b_dom = 0.18, 0.28
    weights = {
        "A Starter Dominates": w_a_dom,
        "B Starter Dominates": w_b_dom,
        "Pitchers' Duel": 0.22,
        "High-Scoring Shootout": 0.16,
        "Bullpen Collapse Late": 0.10,
        "Comeback / Wild": 0.06,
    }

    def rest_shift(starter, dom_key):
        rest = starter["days_rest"]
        if rest >= 5:
            others = [k for k in weights if k != dom_key]
            total_other = sum(weights[k] for k in others)
            if total_other > 0:
                for k in others:
                    weights[k] -= 0.04 * weights[k] / total_other
                weights[dom_key] += 0.04
        elif rest <= 3:
            if weights[dom_key] >= 0.04:
                weights[dom_key] -= 0.04
                weights["High-Scoring Shootout"] += 0.02
                weights["Bullpen Collapse Late"] += 0.02

    rest_shift(team_a["starter"], "A Starter Dominates")
    rest_shift(team_b["starter"], "B Starter Dominates")

    def platoon_adjust(offense, opp_dom_key):
        vs = offense.get("vs_hand")
        if not vs or not vs.get("available", False):
            return
        edge = vs["woba"] - offense["team_woba"]
        if edge > 0.010:
            if weights[opp_dom_key] >= 0.03:
                weights[opp_dom_key] -= 0.03
                weights["High-Scoring Shootout"] += 0.02
                weights["Comeback / Wild"] += 0.01
        elif edge < -0.010:
            dec_shoot = min(weights["High-Scoring Shootout"], 0.02)
            dec_wild = min(weights["Comeback / Wild"], 0.01)
            if dec_shoot + dec_wild > 0:
                weights["High-Scoring Shootout"] -= dec_shoot
                weights["Comeback / Wild"] -= dec_wild
                weights[opp_dom_key] += dec_shoot + dec_wild

    platoon_adjust(team_a["offense"], "B Starter Dominates")
    platoon_adjust(team_b["offense"], "A Starter Dominates")

    def bp_fatigue_shift(bullpen, dom_key):
        if not bullpen.get("available", True):
            return
        if not is_bullpen_depleted(bullpen):
            return
        ded_dom = min(weights[dom_key], 0.04)
        ded_duel = min(weights["Pitchers' Duel"], 0.04)
        if ded_dom + ded_duel > 0:
            weights[dom_key] -= ded_dom
            weights["Pitchers' Duel"] -= ded_duel
            weights["High-Scoring Shootout"] += (ded_dom + ded_duel) / 2
            weights["Bullpen Collapse Late"] += (ded_dom + ded_duel) / 2

    bp_fatigue_shift(team_a["bullpen"], "A Starter Dominates")
    bp_fatigue_shift(team_b["bullpen"], "B Starter Dominates")

    if park["park_factor_runs"] >= 1.08:
        if weights["High-Scoring Shootout"] >= 0.02 and weights["Pitchers' Duel"] >= 0.02:
            weights["High-Scoring Shootout"] += 0.02
            weights["Pitchers' Duel"] -= 0.02
    elif park["park_factor_runs"] <= 0.92:
        if weights["Pitchers' Duel"] >= 0.02 and weights["High-Scoring Shootout"] >= 0.02:
            weights["Pitchers' Duel"] += 0.02
            weights["High-Scoring Shootout"] -= 0.02

    if (weather.get("available", False) and
        weather.get("wind_effect", "").startswith("out_") and
        weather["wind_speed_mph"] >= 10):
        if weights["High-Scoring Shootout"] >= 0.02 and weights["Pitchers' Duel"] >= 0.02:
            weights["High-Scoring Shootout"] += 0.02
            weights["Pitchers' Duel"] -= 0.02

    for k in weights:
        if weights[k] < 0:
            weights[k] = 0.0
    total_w = sum(weights.values())
    for k in weights:
        weights[k] = round(weights[k] / total_w, 4)
    keys = list(weights.keys())
    weights[keys[-1]] = round(1.0 - sum(weights[k] for k in keys[:-1]), 4)

    env_park = park["park_factor_runs"]
    temp_adj = 0.0
    wind_adj = 0.0
    if weather.get("available", False):
        temp_adj = (weather["temp_f"] - 72) * 0.012
        wind_label = weather.get("wind_effect", "")
        if wind_label.startswith("out_"):
            wind_adj = min(weather["wind_speed_mph"] * 0.015, 0.5)
        elif wind_label == "in":
            wind_adj = max(-weather["wind_speed_mph"] * 0.01, -0.5)
    weather_add = temp_adj + wind_adj

    runs6_a = starter_runs6(team_a["starter"], team_b["offense"])
    runs6_b = starter_runs6(team_b["starter"], team_a["offense"])

    bp_base_a = bullpen_runs3_base(team_a["bullpen"])
    bp_base_b = bullpen_runs3_base(team_b["bullpen"])
    depleted_a = is_bullpen_depleted(team_a["bullpen"])
    depleted_b = is_bullpen_depleted(team_b["bullpen"])

    if depleted_a and not depleted_b:
        collapse_team = "A"
    elif depleted_b and not depleted_a:
        collapse_team = "B"
    else:
        collapse_team = "A" if team_a["bullpen"]["pen_fip"] > team_b["bullpen"]["pen_fip"] else "B"

    def scenario_runs(a_sIP, b_sIP, adj_runs6_a, adj_runs6_b,
                      a_bp_mult, b_bp_mult, intended_winner):
        raw_a = (adj_runs6_b / 6) * b_sIP + (bp_base_b * b_bp_mult / 3) * (9 - b_sIP)
        raw_b = (adj_runs6_a / 6) * a_sIP + (bp_base_a * a_bp_mult / 3) * (9 - a_sIP)
        a_runs = round(max(raw_a * env_park + weather_add / 2, 0.0), 2)
        b_runs = round(max(raw_b * env_park + weather_add / 2, 0.0), 2)
        if intended_winner == 1 and a_runs <= b_runs:
            a_runs = round(b_runs + 0.01, 2)
        elif intended_winner == 0 and b_runs <= a_runs:
            b_runs = round(a_runs + 0.01, 2)
        return a_runs, b_runs, round(a_runs + b_runs, 2)

    scenarios_list = []

    a_r, b_r, tot = scenario_runs(7, 5, max(runs6_a - 0.8, 0.1), runs6_b + 0.8,
                                  1.3 if depleted_a else 1.0, 1.3 if depleted_b else 1.0, 1)
    scenarios_list.append({"title": "A Starter Dominates", "weight": weights["A Starter Dominates"],
                           "team_a_runs": a_r, "team_b_runs": b_r, "total_runs": tot, "winner_flag_team_a": 1})

    a_r, b_r, tot = scenario_runs(5, 7, runs6_a + 0.8, max(runs6_b - 0.8, 0.1),
                                  1.3 if depleted_a else 1.0, 1.3 if depleted_b else 1.0, 0)
    scenarios_list.append({"title": "B Starter Dominates", "weight": weights["B Starter Dominates"],
                           "team_a_runs": a_r, "team_b_runs": b_r, "total_runs": tot, "winner_flag_team_a": 0})

    winner_shot = 1 if team_a["offense"]["team_woba"] > team_b["offense"]["team_woba"] else 0
    a_r, b_r, tot = scenario_runs(4, 4, runs6_a + 1.5, runs6_b + 1.5, 1.3, 1.3, winner_shot)
    scenarios_list.append({"title": "High-Scoring Shootout", "weight": weights["High-Scoring Shootout"],
                           "team_a_runs": a_r, "team_b_runs": b_r, "total_runs": tot, "winner_flag_team_a": winner_shot})

    if collapse_team == "A":
        a_bp_mult = 1.5; b_bp_mult = 1.3 if depleted_b else 1.0; intended_winner = 0
    else:
        a_bp_mult = 1.3 if depleted_a else 1.0; b_bp_mult = 1.5; intended_winner = 1
    a_r, b_r, tot = scenario_runs(6, 6, runs6_a, runs6_b, a_bp_mult, b_bp_mult, intended_winner)
    scenarios_list.append({"title": "Bullpen Collapse Late", "weight": weights["Bullpen Collapse Late"],
                           "team_a_runs": a_r, "team_b_runs": b_r, "total_runs": tot, "winner_flag_team_a": intended_winner})

    winner_duel = 1 if skill_a > skill_b else 0
    a_r, b_r, tot = scenario_runs(7, 7, max(runs6_a - 0.8, 0.1), max(runs6_b - 0.8, 0.1), 1.0, 1.0, winner_duel)
    scenarios_list.append({"title": "Pitchers' Duel", "weight": weights["Pitchers' Duel"],
                           "team_a_runs": a_r, "team_b_runs": b_r, "total_runs": tot, "winner_flag_team_a": winner_duel})

    winner_cb = 1 if team_a["offense"]["team_woba"] > team_b["offense"]["team_woba"] else 0
    a_r, b_r, tot = scenario_runs(5, 5, runs6_a, runs6_b,
                                  1.3 if depleted_a else 1.0, 1.3 if depleted_b else 1.0, winner_cb)
    scenarios_list.append({"title": "Comeback / Wild", "weight": weights["Comeback / Wild"],
                           "team_a_runs": a_r, "team_b_runs": b_r, "total_runs": tot, "winner_flag_team_a": winner_cb})

    scenarios_list.sort(key=lambda x: x["weight"], reverse=True)
    for idx, sc in enumerate(scenarios_list, start=1):
        sc["scenario_id"] = idx

    mean_total = sum(s["weight"] * s["total_runs"] for s in scenarios_list)
    var = sum(s["weight"] * (s["total_runs"] - mean_total) ** 2 for s in scenarios_list)
    sd_total = math.sqrt(var)
    if sd_total <= 2.20:
        disp = "OK"
    elif sd_total <= 3.00:
        disp = "CAP"
    else:
        disp = "PASS"

    return {
        "game_id": game["game_id"],
        "dispersion_verdict": disp,
        "scenarios": [
            {
                "scenario_id": sc["scenario_id"],
                "title": sc["title"],
                "weight": sc["weight"],
                "team_a_runs": sc["team_a_runs"],
                "team_b_runs": sc["team_b_runs"],
                "total_runs": sc["total_runs"],
                "winner_flag_team_a": sc["winner_flag_team_a"]
            }
            for sc in scenarios_list
        ]
    }
```
