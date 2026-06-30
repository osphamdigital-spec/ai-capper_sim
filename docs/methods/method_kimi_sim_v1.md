## SECTION 1 — PHILOSOPHY

Market prices overweight recent bullpen ERA and starter ERA while underweighting the interaction between flyball starter profiles, live wind vectors, and cumulative relief workload. My edge comes from pricing the path-dependent collapse of overworked pens and the run-suppression/run-creation zones created by specific wind-direction/speed combinations that the market treats as generic "weather."

## SECTION 2 — SCENARIO CONSTRUCTION

I use exactly five scenarios. Five captures the essential convexity of MLB game states—fatigue-induced blowouts, pitcher duels, weather-flattened environments, and carry days—without overfitting to noise.

| Scenario | Title | Definition |
|---|---|---|
| 1 | Away Pen Crumbles | Away bullpen enters early and leaks; home offense scores at elevated rate while away offense faces average-to-good relief. |
| 2 | Home Pen Crumbles | Home bullpen enters early and leaks; away offense capitalizes against tired home relief. |
| 3 | Grind Out Duel | Both starters work deep; low-scoring, bullpen-minimal path. |
| 4 | Wind Flattens Late | Despite park factors or flyball starters, wind or temperature suppresses extra-base damage; low slugging environment. |
| 5 | Flyball Carry Game | Wind out + low groundball rates + park boost conspire to lift run totals; both offenses over-perform power output. |

## SECTION 3 — WEIGHTING LOGIC

All weights begin from a base vector: Away Pen Crumbles 0.15, Home Pen Crumbles 0.20, Grind Out Duel 0.25, Wind Flattens Late 0.20, Flyball Carry Game 0.20.  
I then apply sequential if/then adjustments using exact contract fields. After all rules, weights are renormalized to sum to 1.0 and clamped at minimum 0.01 before normalization.

1. `IF team_a.bullpen.bullpen_ip_last_3d > 8.0 AND team_a.bullpen.bullpen_ip_last_7d > 22.0 THEN` Away Pen Crumbles +0.06, Grind Out Duel −0.06.
2. `IF team_b.bullpen.bullpen_ip_last_3d > 8.0 AND team_b.bullpen.bullpen_ip_last_7d > 22.0 THEN` Home Pen Crumbles +0.06, Grind Out Duel −0.06.
3. `IF weather.available == true AND weather.wind_speed_mph >= 12 AND (weather.wind_effect contains "out_to") AND (team_a.starter.gb_pct < 42.0 OR team_b.starter.gb_pct < 42.0) THEN` Flyball Carry Game +0.08, Wind Flattens Late −0.08.
4. `IF weather.available == true AND weather.wind_speed_mph >= 10 AND (weather.wind_effect contains "in_from") THEN` Wind Flattens Late +0.10, Flyball Carry Game −0.10.
5. `IF park.park_factor_runs >= 1.08 THEN` Flyball Carry Game +0.04, Grind Out Duel −0.04.
6. `IF park.park_factor_runs <= 0.95 THEN` Wind Flattens Late +0.04, Flyball Carry Game −0.04.
7. `IF team_a.starter.era < team_a.starter.fip - 0.50 THEN` Away Pen Crumbles +0.04, Grind Out Duel −0.04.
8. `IF team_b.starter.era < team_b.starter.fip - 0.50 THEN` Home Pen Crumbles +0.04, Grind Out Duel −0.04.
9. `IF team_a.offense.team_k_pct > 23.0 AND team_b.offense.team_k_pct > 23.0 AND team_a.starter.k_pct > 22.0 AND team_b.starter.k_pct > 22.0 THEN` Grind Out Duel +0.05, Flyball Carry Game −0.05.
10. `IF (team_a.starter.gs == 0 AND team_a.starter.ip == 0) OR (team_b.starter.gs == 0 AND team_b.starter.ip == 0) THEN` Flyball Carry Game +0.05, Grind Out Duel −0.05 (wider dispersion for unknown arms).

## SECTION 4 — RUN ENVIRONMENT MODEL

I derive per-team expected runs through a chained adjustment on `runs_per_game`. I do **not** stack `wrc_plus` or `team_woba` on top of `runs_per_game`; I use `runs_per_game` as the single offensive rate and deploy `team_woba` only to refine platoon splits.

**Step A — Platoon Refinement**  
If `vs_hand.available` is true, adjust baseline by `(vs_hand.woba - team_woba) * 12`. Otherwise, no platoon adjustment.

**Step B — Opponent Starter Suppression**  
`starter_effect = (opponent_starter.fip - 4.20) * 0.25`. If the opponent is a debut/rookie (`gs == 0` and `ip == 0`), override `fip` to 4.20 (league-average) before applying this step.

**Step C — Opponent Bullpen Fatigue**  
Add relief fatigue penalties to the offense’s expected runs:
- `+0.35` if `opponent_bullpen.bullpen_ip_last_3d > 8.0`
- `+0.15` if `opponent_bullpen.bullpen_ip_last_7d > 22.0`
- `+0.15` if `opponent_bullpen.pen_fip > 4.00`  
If `bullpen.available` is false, skip this block entirely.

**Step D — Park Multiplier**  
Multiply the subtotal by `(0.30 + 0.70 * park.park_factor_runs)`. This dampens extreme park factors so totals stay in realistic MLB ranges.

**Step E — Weather Multiplier**  
If `weather.available` is true:
- Wind out (`out_to_*`) at speed ≥ 10 mph: multiply by `1.00 + (wind_speed_mph - 8) * 0.006`
- Wind in (`in_from_*`) at speed ≥ 10 mph: multiply by `1.00 - (wind_speed_mph - 8) * 0.005`
- Temp > 85°F: multiply by `1.015`
- Temp < 55°F: multiply by `0.97`

**Scenario Run Mapping**  
From the base expectation above, each scenario shifts the distribution:
- Away Pen Crumbles: away team −0.30 runs, home team +0.70 runs
- Home Pen Crumbles: away team +0.60 runs, home team −0.20 runs
- Grind Out Duel: both teams −0.90 runs
- Wind Flattens Late: both teams −0.60 runs
- Flyball Carry Game: both teams +0.30 runs

If a tie emerges after shifting, I nudge the away team upward by 0.05 and the home team downward by 0.05.

## SECTION 5 — EDGE GATE

The backend compares `model_p` to `implied_p`. I set the following hard thresholds for moneyline execution:

- **3u:** edge ≥ 0.08  
- **1u:** edge ≥ 0.04 and < 0.08  
- **LEAN:** edge ≥ 0.02 and < 0.04  
- **PASS:** edge < 0.02  

**Price-ceiling override:** If the offered line on the chosen side is worse than −170 (implied probability > ~63.0%), downgrade any 3u or 1u signal by one tier (3u→1u, 1u→LEAN). If both sides are worse than −170, override to LEAN regardless of raw edge.

## SECTION 6 — DISPERSION RULES

My dispersion metric is derived entirely from the scenario table:

1. Compute `max_weight` = maximum scenario weight in the table.
2. Compute `run_range` = `max(total_runs across scenarios) - min(total_runs across scenarios)`.

Verdict mapping:
- **PASS:** `max_weight > 0.60` OR `run_range > 4.5`
- **CAP:** (`0.50 < max_weight ≤ 0.60`) OR (`3.5 < run_range ≤ 4.5`)
- **OK:** `max_weight ≤ 0.50` AND `run_range ≤ 3.5`

These thresholds reflect my view that scenario concentration or run-total disagreement beyond these bands degrades bettable edge, and stake should be restricted or withheld.

## SECTION 7 — TOTALS GATE

Separate over/under gate driven by `mean_total` vs `market_total` gap:

- **3u:** gap ≥ 1.2  
- **1u:** gap ≥ 0.7 and < 1.2  
- **LEAN:** gap ≥ 0.4 and < 0.7  
- **PASS:** gap < 0.4  

**Environmental modifiers:**
- If `weather.available` is true, `wind_speed_mph >= 15`, and `wind_effect` contains `out_to`: raise LEAN threshold to 0.5 and 1u threshold to 0.8.
- If `weather.available` is true, `wind_speed_mph >= 12`, and `wind_effect` contains `in_from`: lower 1u threshold to 0.6 and 3u threshold to 1.0.

## SECTION 8 — EXECUTION DECLARATION (mandatory)

**Option B — RUNNABLE CODE**

```python
import math

def mlb_scenario_table(data):
    game_id = data["game_id"]
    team_a = data["team_a"]
    team_b = data["team_b"]
    park = data.get("park", {})
    weather = data.get("weather", {})

    def expected_runs(offense, opp_starter, opp_bullpen):
        base = offense["runs_per_game"]

        vs_hand = offense.get("vs_hand", {})
        if vs_hand.get("available", False):
            woba_diff = vs_hand.get("woba", offense["team_woba"]) - offense["team_woba"]
            base += woba_diff * 12.0

        starter_fip = opp_starter.get("fip", 4.20)
        if opp_starter.get("gs", 0) == 0 and opp_starter.get("ip", 0) == 0:
            starter_fip = 4.20
        base += (starter_fip - 4.20) * 0.25

        pen = opp_bullpen
        if pen.get("available", False):
            if pen.get("bullpen_ip_last_3d", 0) > 8.0:
                base += 0.35
            if pen.get("bullpen_ip_last_7d", 0) > 22.0:
                base += 0.15
            if pen.get("pen_fip", 4.00) > 4.00:
                base += 0.15

        park_factor = park.get("park_factor_runs", 1.0)
        base *= (0.30 + 0.70 * park_factor)

        if weather.get("available", False):
            wind_speed = weather.get("wind_speed_mph", 8)
            wind_effect = weather.get("wind_effect", "")
            if wind_speed >= 10:
                if "out_to" in wind_effect:
                    base *= (1.00 + (wind_speed - 8) * 0.006)
                elif "in_from" in wind_effect:
                    base *= (1.00 - (wind_speed - 8) * 0.005)
            temp = weather.get("temp_f", 70)
            if temp > 85:
                base *= 1.015
            elif temp < 55:
                base *= 0.97

        return base

    base_a = expected_runs(team_a["offense"], team_b["starter"], team_b["bullpen"])
    base_b = expected_runs(team_b["offense"], team_a["starter"], team_a["bullpen"])

    w1 = 0.15
    w2 = 0.20
    w3 = 0.25
    w4 = 0.20
    w5 = 0.20

    a_pen = team_a.get("bullpen", {})
    if a_pen.get("available", False):
        if a_pen.get("bullpen_ip_last_3d", 0) > 8.0 and a_pen.get("bullpen_ip_last_7d", 0) > 22.0:
            w1 += 0.06
            w3 -= 0.06

    b_pen = team_b.get("bullpen", {})
    if b_pen.get("available", False):
        if b_pen.get("bullpen_ip_last_3d", 0) > 8.0 and b_pen.get("bullpen_ip_last_7d", 0) > 22.0:
            w2 += 0.06
            w3 -= 0.06

    if weather.get("available", False):
        wind_speed = weather.get("wind_speed_mph", 0)
        wind_effect = weather.get("wind_effect", "")
        if wind_speed >= 12 and "out_to" in wind_effect:
            if team_a.get("starter", {}).get("gb_pct", 50.0) < 42.0 or team_b.get("starter", {}).get("gb_pct", 50.0) < 42.0:
                w5 += 0.08
                w4 -= 0.08
        if wind_speed >= 10 and "in_from" in wind_effect:
            w4 += 0.10
            w5 -= 0.10

    if park.get("park_factor_runs", 1.0) >= 1.08:
        w5 += 0.04
        w3 -= 0.04
    if park.get("park_factor_runs", 1.0) <= 0.95:
        w4 += 0.04
        w5 -= 0.04

    a_start = team_a.get("starter", {})
    if a_start.get("era", 4.50) < a_start.get("fip", 4.50) - 0.50:
        w1 += 0.04
        w3 -= 0.04

    b_start = team_b.get("starter", {})
    if b_start.get("era", 4.50) < b_start.get("fip", 4.50) - 0.50:
        w2 += 0.04
        w3 -= 0.04

    a_off = team_a.get("offense", {})
    b_off = team_b.get("offense", {})
    if (a_off.get("team_k_pct", 0) > 23.0 and b_off.get("team_k_pct", 0) > 23.0 and
        a_start.get("k_pct", 0) > 22.0 and b_start.get("k_pct", 0) > 22.0):
        w3 += 0.05
        w5 -= 0.05

    if a_start.get("gs", 0) == 0 and a_start.get("ip", 0) == 0:
        w5 += 0.05
        w3 -= 0.05
    if b_start.get("gs", 0) == 0 and b_start.get("ip", 0) == 0:
        w5 += 0.05
        w3 -= 0.05

    w1 = max(0.01, w1)
    w2 = max(0.01, w2)
    w3 = max(0.01, w3)
    w4 = max(0.01, w4)
    w5 = max(0.01, w5)

    total_w = w1 + w2 + w3 + w4 + w5
    w1 /= total_w
    w2 /= total_w
    w3 /= total_w
    w4 /= total_w
    w5 /= total_w

    s1_a = base_a - 0.30
    s1_b = base_b + 0.70
    s2_a = base_a + 0.60
    s2_b = base_b - 0.20
    s3_a = base_a - 0.90
    s3_b = base_b - 0.90
    s4_a = base_a - 0.60
    s4_b = base_b - 0.60
    s5_a = base_a + 0.30
    s5_b = base_b + 0.30

    def fix(a, b):
        if abs(a - b) < 0.001:
            a += 0.05
            b -= 0.05
        return round(a, 2), round(b, 2)

    s1_a, s1_b = fix(s1_a, s1_b)
    s2_a, s2_b = fix(s2_a, s2_b)
    s3_a, s3_b = fix(s3_a, s3_b)
    s4_a, s4_b = fix(s4_a, s4_b)
    s5_a, s5_b = fix(s5_a, s5_b)

    raw = [
        {"title": "Away Pen Crumbles", "weight": w1, "team_a_runs": s1_a, "team_b_runs": s1_b, "winner_flag_team_a": 1 if s1_a > s1_b else 0},
        {"title": "Home Pen Crumbles", "weight": w2, "team_a_runs": s2_a, "team_b_runs": s2_b, "winner_flag_team_a": 1 if s2_a > s2_b else 0},
        {"title": "Grind Out Duel", "weight": w3, "team_a_runs": s3_a, "team_b_runs": s3_b, "winner_flag_team_a": 1 if s3_a > s3_b else 0},
        {"title": "Wind Flattens Late", "weight": w4, "team_a_runs": s4_a, "team_b_runs": s4_b, "winner_flag_team_a": 1 if s4_a > s4_b else 0},
        {"title": "Flyball Carry Game", "weight": w5, "team_a_runs": s5_a, "team_b_runs": s5_b, "winner_flag_team_a": 1 if s5_a > s5_b else 0},
    ]

    for s in raw:
        s["total_runs"] = round(s["team_a_runs"] + s["team_b_runs"], 2)

    raw.sort(key=lambda x: x["weight"], reverse=True)

    for idx, s in enumerate(raw, 1):
        s["scenario_id"] = idx
        s["weight"] = round(s["weight"], 4)

    weight_sum = sum(s["weight"] for s in raw)
    if abs(weight_sum - 1.0) > 1e-6:
        raw[0]["weight"] = round(raw[0]["weight"] + (1.0 - weight_sum), 4)

    max_w = max(s["weight"] for s in raw)
    totals = [s["total_runs"] for s in raw]
    run_range = max(totals) - min(totals)

    if max_w > 0.60 or run_range > 4.5:
        dispersion_verdict = "PASS"
    elif max_w > 0.50 or run_range > 3.5:
        dispersion_verdict = "CAP"
    else:
        dispersion_verdict = "OK"

    return {
        "game_id": game_id,
        "dispersion_verdict": dispersion_verdict,
        "scenarios": raw
    }
```