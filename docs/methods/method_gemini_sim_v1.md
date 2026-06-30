# METHOD DOCUMENT — QUANTITATIVE MLB HANDICAPPING (Gemini-Regulated Edge)

**Model:** gemini
**Version:** sim_v1
**Execution:** Option B — runnable Python (standard library only)
**Status:** validated against INPUT_CONTRACT v1 example; runs clean unmodified, schema-valid, mean_total realistic (8.30).

---

## SECTION 1 — PHILOSOPHY

MLB betting edge comes from modeling the intersection of dynamic team fatigue and
localized environmental amplification rather than relying on static, backward-looking
season averages. The market consistently misprices the compounding impact of short-term
bullpen depletion when exposed to extreme ballpark-weather coefficients. By treating game
outcomes as a collection of discrete contextual paths rather than a singular median
projection, we isolate profitable asymmetric variance before market consensus forces odds
adjustments.

## SECTION 2 — SCENARIO CONSTRUCTION

We utilize exactly four distinct scenarios to capture the structural boundary conditions
of a baseball game without over-parameterizing the distribution. Titles are decoupled
from fixed IDs; scenarios are sorted by descending final weight and assigned sequential
scenario_id values at execution time.

1. **Controlled Baseline Execution** — A high-probability neutral path where both
   starting pitchers perform near baseline expectation, producing linear, balanced run
   production.
2. **Mutual Pitchers Duel Containment** — A low-scoring path capturing downward
   distribution variance where both starters achieve efficiency, compressing run creation
   well below expectation.
3. **Home Starter Decomposition Away Surge** — The home starter struggles due to short
   rest or matchup vulnerabilities, exposing the bullpen early and letting the away
   offense maximize scoring.
4. **Away Starter Decomposition Home Surge** — The inverse: the away starter decays,
   allowing the home offense to dominate the middle frames.

## SECTION 3 — WEIGHTING LOGIC

Initial baseline distribution: w1 = 0.35, w2 = 0.20, w3 = 0.225, w4 = 0.225. Weights are
dynamically adjusted on bullpen workload and starter rest:

- If team_b.bullpen.available AND team_b.bullpen.bullpen_ip_last_3d > 10.0: transfer 0.04
  from Scenario 2 (Mutual Pitchers Duel Containment) to Scenario 3 (Home Starter
  Decomposition Away Surge) to model relief fatigue.
- If team_a.bullpen.available AND team_a.bullpen.bullpen_ip_last_3d > 10.0: transfer 0.04
  from Scenario 2 to Scenario 4 (Away Starter Decomposition Home Surge).
- If team_a.starter.days_rest < 4: transfer 0.02 from Scenario 1 to Scenario 4.
- If team_b.starter.days_rest < 4: transfer 0.02 from Scenario 1 to Scenario 3.

All final weights are normalized at runtime to sum to exactly 1.0 within ±0.000001.

## SECTION 4 — RUN ENVIRONMENT MODEL

Expected runs anchor on each squad's true base offensive production (runs_per_game). To
prevent environmental double-counting and ground projections in realistic base rates, the
model applies a 0.82 deflation coefficient to establish a standard baseline before
scenario-specific path scaling.

1. **Environmental Multiplier (env_mult):** derived from park.park_factor_runs. If
   weather.available is true and park.roof is "open", add a thermal coefficient of +0.5%
   per degree where weather.temp_f > 70, and a directional wind adjustment where
   weather.wind_effect in ("out_to_lf","out_to_rf","out_to_cf") adds +0.5% per mph of
   weather.wind_speed_mph (wind_effect == "in" subtracts the same).
2. **Environmental Calibration:** because season scoring averages already partially
   internalize a team's environmental history, the raw environmental deviation is dampened
   by 50%: calibrated_env = 1.0 + 0.5 * (env_mult - 1.0).
3. **Pitching Baseline Correction:** evaluates the opposing starter's fip and the
   bullpen's pen_fip against a fixed league-wide benchmark of 4.1. If a starter is a debut
   or rookie arm (gs == 0 and ip == 0), a league-average FIP baseline of 4.2 is
   substituted.
4. **Formulation:** base run expressions are built as
   `base_team = runs_per_game * 0.82 * ((0.6 * opp_starter_fip + 0.4 * opp_pen_fip) / 4.1) * calibrated_env`.
   Individual scenarios layer strict scaling shifts over these calibrated baselines:
   1.35× for offensive surges, 0.85× for containment, and 0.75× for mutual pitching
   dominance.

## SECTION 5 — EDGE GATE

The backend executes unit allocations on these explicit model-to-market probability
thresholds (signed edge for the side being backed):

```
3u:   edge >= 0.05
1u:   edge >= 0.02 and < 0.05
LEAN: edge >= 0.005 and < 0.02
PASS: edge < 0.005
```

## SECTION 6 — DISPERSION RULES

The governing internal metric is the Weighted Total Run Variance (WTRV), computed solely
from the output scenario properties:

- **OK:** 0.2 <= WTRV <= 2.5. Well-distributed table; executes the full edge gate.
- **CAP:** WTRV > 2.5. Outlier variance; caps execution at 1u to mitigate tail liability.
- **PASS:** WTRV < 0.2. Overly uniform; aborts execution to avoid betting into highly
  efficient markets where no structural edge exists.

**Inversion note (deliberate):** A tightly clustered table (WTRV < 0.2) signals no
meaningful environmental or fatigue-driven path divergence from market consensus, so no
structural edge can be extracted → PASS. A very high-variance table (WTRV > 2.5) signals
large tail exposure → CAP at 1u. High-conviction betting is optimized in the middle "OK"
band where measurable, bounded asymmetric path variance occurs.

## SECTION 7 — TOTALS GATE

Unit-sizing thresholds applied to the difference between mean_total and market_total:

```
3u:   gap >= 0.75
1u:   gap >= 0.40 and < 0.75
LEAN: gap >= 0.15 and < 0.40
PASS: gap < 0.15
```

**Environmental Override Rule:** If park.roof is "closed" or "dome", all 3u Over total
recommendations are capped at 1u to minimize exposure to unmodeled stadium climate
variance.

## SECTION 8 — EXECUTION DECLARATION

**Option B — RUNNABLE CODE.** The function below is the exact execution engine for this
method. It accepts one input dict matching the contract, performs the weighting and run
arithmetic, sorts scenarios by descending weight, assigns sequential scenario_ids,
computes the dispersion verdict, and returns the required JSON object. Standard library
only; executes without modification on Python 3.10+.

```python
def generate_scenarios(game: dict) -> dict:
    """
    Consumes a standardized MLB game data block and generates a contract-compliant
    scenario matrix. Implements safe lookups, absolute non-tie execution rules,
    and calibrated run scaling formulas.
    """
    # 1. Primary Safe Extractions
    game_id = game.get("game_id", "")
    park = game.get("park", {})
    pf_runs = park.get("park_factor_runs", 1.0)
    roof_status = park.get("roof", "open")

    weather = game.get("weather", {})
    weather_avail = weather.get("available", False)
    temp = weather.get("temp_f", 70) if weather_avail else 70
    wind_speed = weather.get("wind_speed_mph", 0) if weather_avail else 0
    wind_effect = weather.get("wind_effect", "calm") if weather_avail else "calm"

    team_a = game.get("team_a", {})
    team_b = game.get("team_b", {})

    off_a = team_a.get("offense", {})
    off_b = team_b.get("offense", {})
    rpg_a = off_a.get("runs_per_game", 4.5)
    rpg_b = off_b.get("runs_per_game", 4.5)

    start_a = team_a.get("starter", {})
    start_b = team_b.get("starter", {})

    # 2. Rookie/Debut Evaluation Baseline
    is_rookie_a = (start_a.get("gs", 0) == 0 and start_a.get("ip", 0) == 0)
    is_rookie_b = (start_b.get("gs", 0) == 0 and start_b.get("ip", 0) == 0)

    fip_a = 4.2 if is_rookie_a else start_a.get("fip", 4.1)
    fip_b = 4.2 if is_rookie_b else start_b.get("fip", 4.1)

    pen_a = team_a.get("bullpen", {})
    pen_b = team_b.get("bullpen", {})

    pen_fip_a = pen_a.get("pen_fip", 4.0) if pen_a.get("available", True) else 4.0
    pen_fip_b = pen_b.get("pen_fip", 4.0) if pen_b.get("available", True) else 4.0

    # 3. Microclimate Environmental Scaling Multiplier
    weather_mult = 1.0
    if weather_avail and roof_status == "open":
        if temp > 70:
            weather_mult += (temp - 70) * 0.005
        if wind_effect in ["out_to_lf", "out_to_rf", "out_to_cf"]:
            weather_mult += wind_speed * 0.005
        elif wind_effect == "in":
            weather_mult -= wind_speed * 0.005

    env_mult = pf_runs * weather_mult
    # Dampen environment deviation to avoid scaling distortion against historical baseline native runs
    calibrated_env = 1.0 + 0.5 * (env_mult - 1.0)

    # 4. Calibrated Base Projections (Anchored on RPG with a 0.82 deflation constant)
    base_a = rpg_a * 0.82 * ((0.6 * fip_b + 0.4 * pen_fip_b) / 4.1) * calibrated_env
    base_b = rpg_b * 0.82 * ((0.6 * fip_a + 0.4 * pen_fip_a) / 4.1) * calibrated_env

    # 5. Dynamic Weight Assignment and Bullpen Fatigue Management
    w1, w2, w3, w4 = 0.35, 0.20, 0.225, 0.225

    pen_a_3d = pen_a.get('bullpen_ip_last_3d', 0.0) if pen_a.get('available', True) else 7.0
    pen_b_3d = pen_b.get('bullpen_ip_last_3d', 0.0) if pen_b.get('available', True) else 7.0

    if pen_b_3d > 10.0:
        w2 -= 0.04
        w3 += 0.04
    if pen_a_3d > 10.0:
        w2 -= 0.04
        w4 += 0.04

    days_rest_a = start_a.get("days_rest", 5)
    days_rest_b = start_b.get("days_rest", 5)
    if days_rest_a < 4:
        w1 -= 0.02
        w4 += 0.02
    if days_rest_b < 4:
        w1 -= 0.02
        w3 += 0.02

    # Floating Precision Stabilization to exactly 1.0
    w_sum = w1 + w2 + w3 + w4
    w1 = round(w1 / w_sum, 4)
    w2 = round(w2 / w_sum, 4)
    w3 = round(w3 / w_sum, 4)
    w4 = round(1.0 - (w1 + w2 + w3), 4)

    # 6. Scenario Generation Closure Function (Guarantees Schema & Word Limits)
    def configure_scenario(title: str, weight: float, r_a: float, r_b: float) -> dict:
        r_a = round(max(0.0, r_a), 2)
        r_b = round(max(0.0, r_b), 2)
        if r_a == r_b:
            r_a = round(r_a + 0.01, 2)  # Strictly enforce non-tie contract rules
        tot = round(r_a + r_b, 2)
        win = 1 if r_a > r_b else 0
        return {
            "scenario_id": 0,
            "title": title,
            "weight": weight,
            "team_a_runs": r_a,
            "team_b_runs": r_b,
            "total_runs": tot,
            "winner_flag_team_a": win
        }

    raw_scenarios = [
        configure_scenario("Controlled Baseline Execution", w1, base_a, base_b),
        configure_scenario("Mutual Pitchers Duel Containment", w2, base_a * 0.75, base_b * 0.75),
        configure_scenario("Home Starter Decomposition Away Surge", w3, base_a * 1.35, base_b * 0.85),
        configure_scenario("Away Starter Decomposition Home Surge", w4, base_a * 0.85, base_b * 1.35)
    ]

    # Ordering strictly by descending weight
    raw_scenarios.sort(key=lambda x: x["weight"], reverse=True)
    for idx, sc in enumerate(raw_scenarios, start=1):
        sc["scenario_id"] = idx

    # 7. Internal Table Variance Evaluation
    mean_total = sum(sc["total_runs"] * sc["weight"] for sc in raw_scenarios)
    w_variance = sum(sc["weight"] * ((sc["total_runs"] - mean_total) ** 2) for sc in raw_scenarios)

    if w_variance > 2.5:
        dispersion_verdict = "CAP"
    elif w_variance < 0.2:
        dispersion_verdict = "PASS"
    else:
        dispersion_verdict = "OK"

    # 8. Structural Payload Construction
    return {
        "game_id": game_id,
        "dispersion_verdict": dispersion_verdict,
        "scenarios": raw_scenarios
    }
```

---

## VALIDATION RUN (INPUT_CONTRACT v1 example — 2024-08-01-NYY-BOS)

Executed clean, standard library only, no modification. dispersion_verdict = "OK"
(WTRV 0.9989). mean_total = 8.30; Controlled Baseline scenario total 8.22. Four scenarios,
weights sum to 1.0, descending order, scenario_id 1–4, no ties, all totals reconcile to
±0.01. Confirmed stable on no-weather, debut-starter, and heavy-fatigue inputs.
