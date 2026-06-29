## SECTION 1 — PHILOSOPHY

My edge comes from pricing **distinct scoring paths** instead of a single average game. MLB markets overreact to surface starter quality and underreact to how `starter.hr9`, `starter.gb_pct`, park shape, wind, and bullpen stress create asymmetric upside tails. I want those tails separated, weighted, and then center-disciplined so the model does not hallucinate blanket OVER value on ordinary slates.

## SECTION 2 — SCENARIO CONSTRUCTION

I use **exactly 5 scenarios**. Five is enough to represent the main MLB game states without manufacturing false precision.

1. **Baseline balance**  
   The blended most-likely game using both starters, both bullpens, and the run environment after realistic-center compression.

2. **Away homer burst**  
   `team_a` gets the scoring spike because `team_b.starter` and/or `team_b.bullpen` are vulnerable to power or late damage.

3. **Home homer burst**  
   `team_b` gets the scoring spike because `team_a.starter` and/or `team_a.bullpen` are vulnerable to power or late damage.

4. **Starter control game**  
   Lower-run path where command, ground balls, fresher relief, or suppressive weather keep traffic down.

5. **Late bullpen surge**  
   The side facing the more taxed bullpen gets a late scoring bump. If both bullpens are similarly rested, this becomes a milder trading-chances path, not an automatic extra-runs scenario.

## SECTION 3 — WEIGHTING LOGIC

I start with raw weights:

- Baseline balance: **0.38**
- Away homer burst: **0.16**
- Home homer burst: **0.16**
- Starter control game: **0.18**
- Late bullpen surge: **0.12**

Then I adjust them with these explicit rules and normalize to 1.0.

### Baseline balance weight
- If `abs(base_team_a_runs - base_team_b_runs) >= 0.75`, add **0.05**
- Else if `abs(base_team_a_runs - base_team_b_runs) <= 0.25`, subtract **0.03**
- If total volatility score is high, subtract **0.03**
- If either starter is a debut arm (`gs == 0` and `ip == 0`), subtract **0.05**

### Away homer burst weight
Using `team_a` offense versus `team_b` pitching:
- If `team_b.starter.hr9 >= 1.45`, add **0.07**
- Else if `team_b.starter.hr9 >= 1.25`, add **0.04**
- If `team_b.starter.gb_pct <= 38`, add **0.04**
- If `team_b.starter.gb_pct >= 50`, subtract **0.03**
- If `team_b.starter.k_pct >= 26` and `team_b.starter.bb_pct <= 6.5`, subtract **0.03**
- If `weather.available == true` and `weather.wind_effect` starts with `"out_to"` and `weather.wind_speed_mph >= 10`, add **0.02**
- If `team_b.bullpen.available == true` and `team_b.bullpen.bullpen_ip_last_3d > 10`, add **0.03**
- If `team_a` is facing a debut starter, add **0.02**

### Home homer burst weight
Mirror of the away rules, using `team_b` offense versus `team_a` pitching:
- If `team_a.starter.hr9 >= 1.45`, add **0.07**
- Else if `team_a.starter.hr9 >= 1.25`, add **0.04**
- If `team_a.starter.gb_pct <= 38`, add **0.04**
- If `team_a.starter.gb_pct >= 50`, subtract **0.03**
- If `team_a.starter.k_pct >= 26` and `team_a.starter.bb_pct <= 6.5`, subtract **0.03**
- If `weather.available == true` and `weather.wind_effect` starts with `"out_to"` and `weather.wind_speed_mph >= 10`, add **0.02**
- If `team_a.bullpen.available == true` and `team_a.bullpen.bullpen_ip_last_3d > 10`, add **0.03**
- If `team_b` is facing a debut starter, add **0.02**

### Starter control game weight
- If both starter quality multipliers are under **0.97**, add **0.06**
- If both bullpen multipliers are under **0.99** and both bullpen stress scores are non-positive, add **0.04**
- If `weather.available == true` and `weather.wind_effect == "in"` and `weather.wind_speed_mph >= 10`, add **0.06**
- If run environment is hitter-friendly, subtract **0.08**
- If `weather.available == true` and `weather.wind_effect` starts with `"out_to"` and `weather.wind_speed_mph >= 10`, subtract **0.06**
- If both offenses have `runs_per_game > 4.8`, subtract **0.03**
- If either starter is a debut arm, subtract **0.04**

### Late bullpen surge weight
- If bullpen stress score gap is at least **0.8**, add **0.08**
- Else if bullpen stress score gap is at least **0.4**, add **0.04**
- Else add **0.01**
- If both starters have `days_rest <= 4`, add **0.02**
- If either starter is a debut arm, add **0.03**

## SECTION 4 — RUN ENVIRONMENT MODEL

### 4.1 Offense anchor
I anchor offense to a **shrunk version of `offense.runs_per_game`**, not raw `runs_per_game` itself and not `runs_per_game * wrc_plus`.

For each offense:

`offense_anchor = clamp(4.15 + 0.55*(runs_per_game - 4.15), 3.15, 5.30)`

That keeps the team’s scoring identity but pulls ordinary games back toward a tighter single-game center. I do **not** multiply by `wrc_plus` or `team_woba`, which would double-count offense.

### 4.2 Split modifier
For the batting team:
- If `offense.vs_hand.available == true` and `offense.vs_hand.split_vs` matches the opposing starter `hand`, I use `offense.vs_hand.woba` and `offense.vs_hand.iso`
- Otherwise I use `offense.team_woba` and `offense.team_iso`

Split modifier:

`split_mod = clamp(1 + 0.025*((used_woba - team_woba)/0.010) + 0.015*((used_iso - team_iso)/0.015), 0.90, 1.10)`

### 4.3 Starter multiplier
For a non-debut starter:

`starter_mult = 1`
- `+ 0.10*(fip - 4.10)`
- `+ 0.03*(era - 4.10)`
- `- 0.045*(((k_pct - bb_pct) - 14.0)/8.0)`
- `+ 0.035*((hr9 - 1.10)/0.40)`
- `- 0.025*((gb_pct - 43.0)/12.0)`
- `+ 0.01` if `days_rest <= 4`
- `- 0.01` if `days_rest >= 6`

Clamp to **[0.80, 1.23]**

If `gs == 0` and `ip == 0`, the starter is treated as **league average**:
- `starter_mult = 1.00`
- starter share reduced
- scenario dispersion widened through weights

### 4.4 Bullpen multiplier
If `bullpen.available == false`:
- `bullpen_mult = 1.00`
- bullpen stress score = 0

Otherwise:

`bullpen_quality = 1 + 0.09*(((0.65*pen_fip + 0.35*pen_era) - 3.95))`

Workload adders:
- If `bullpen_ip_last_3d > 13`, add **0.09**
- Else if `bullpen_ip_last_3d > 10`, add **0.05**
- Else if `bullpen_ip_last_3d < 5`, subtract **0.02**

- If `bullpen_ip_last_7d > 27`, add **0.06**
- Else if `bullpen_ip_last_7d > 23`, add **0.03**
- Else if `bullpen_ip_last_7d < 16`, subtract **0.01**

Clamp to **[0.88, 1.22]**

I also create a separate bullpen stress score from the same inning buckets for the late-surge scenario.

### 4.5 Starter share
Baseline starter share is **0.62**
- `+ 0.01` if `days_rest >= 5`
- `- 0.01` if `days_rest <= 4`
- `+ 0.01` if `gs >= 18` and `ip / gs >= 5.8`
- `- 0.03` if `gs <= 8` or `ip / gs < 5.2`
- `+ 0.01` if the bullpen behind him had `bullpen_ip_last_3d > 10`
- Debut arm: starter share = **0.56**

Clamp to **[0.55, 0.67]**

### 4.6 Park and weather
If `weather.available == false`, I treat the entire park/weather environment as neutral:
- `env_run = 1.00`
- `env_hr = 1.00`

If `weather.available == true`:
- Start from `park.park_factor_runs` for run environment
- Start from `park.park_factor_hr` for HR environment
- Temperature adjustment: `0.0025 * (temp_f - 72)`, clamped to **[-0.05, 0.05]**
- Wind adjustment:
  - `wind_effect` starts with `"out_to"`: run adj `+0.0045 * wind_speed_mph`, HR adj `+0.0050 * wind_speed_mph`
  - `wind_effect == "in"`: run adj `-0.0038 * wind_speed_mph`, HR adj `-0.0042 * wind_speed_mph`
  - `wind_effect` contains `"cross"`: very small adjustment only
  - `"calm"`: no wind adjustment
- If `park.roof != "open"`, I cut weather effects sharply

Final clamps:
- `env_run` in **[0.90, 1.16]**
- `env_hr` in **[0.88, 1.18]**

### 4.7 Baseline expected runs
For `team_a`:

`team_a_runs = offense_anchor_a * split_mod_a * (1 + 0.58*(pitch_mult_vs_team_a - 1)) * (1 + 0.34*(env_run - 1)) * 0.97`

For `team_b`:

`team_b_runs = offense_anchor_b * split_mod_b * (1 + 0.58*(pitch_mult_vs_team_b - 1)) * (1 + 0.34*(env_run - 1)) * 1.00`

Where:
- `pitch_mult_vs_team_a = starter_share_b * starter_mult_b + (1 - starter_share_b) * bullpen_mult_b`
- `pitch_mult_vs_team_b = starter_share_a * starter_mult_a + (1 - starter_share_a) * bullpen_mult_a`

### 4.7b Realistic-center compression
After computing baseline runs, I apply explicit range discipline to the **pair total**, proportionally to both teams:

- If `base_team_a_runs + base_team_b_runs > 8.75`, reduce **82% of the excess over 8.75**
- If `base_team_a_runs + base_team_b_runs < 6.2`, add back **45% of the deficit below 6.2**

This is the anti-fake-edge safeguard. It keeps neutral games from living around 9.3+ before market comparison while still allowing real hitter environments and weak-pitching games to stay elevated through the scenario tails.

### 4.8 Scenario run shifts
- **Away homer burst**: add `0.22 + 0.72*positive_away_power_signal + 0.06*home_bullpen_stress`, clamped to **[0.18, 0.62]**, with only a small secondary bump to `team_b` in strong run environments
- **Home homer burst**: mirror of away
- **Starter control game**: subtract `0.48 + 0.45*max(0, env_run - 1) + 0.10*max(0, away_power_signal + home_power_signal)`, clamped to **[0.45, 0.85]**
- **Late bullpen surge**: add `0.26 + 0.12*abs(stress_gap)`, clamped to **[0.22, 0.62]**, to the side facing the more taxed pen; trim the other side slightly
- If both bullpens are similarly rested, late-trading path is only a **modest** scoring lift: **+0.16** to the more likely winner side and **+0.10** to the other side

## SECTION 5 — EDGE GATE

For moneyline sides, backend applies:

- **3u:** edge ≥ **0.058**
- **1u:** edge ≥ **0.034** and < **0.058**
- **LEAN:** edge ≥ **0.020** and < **0.034**
- **PASS:** edge < **0.020**

### Side-specific overrides
- If `dispersion_verdict == "CAP"`, max stake is **1u**
- If `dispersion_verdict == "PASS"`, no side bet
- If `doubleheader == 1`, max side stake is **1u**
- No **3u** favorite at a price shorter than **-160**; downgrade one tier
- No side bet at a favorite price shorter than **-190**
- Underdogs at **+190 or longer** are capped at **1u**
- If both moneyline and total qualify for **3u** in the same game, only the stronger edge stays **3u**; the other is downgraded to **1u**

## SECTION 6 — DISPERSION RULES

These are based **only** on my scenario table.

Let:
- `p_a = sum(weight where winner_flag_team_a == 1)`
- `mean_total = sum(weight * total_runs)`
- `mean_diff = sum(weight * (team_a_runs - team_b_runs))`
- `sd_total = sqrt(sum(weight * (total_runs - mean_total)^2))`
- `sd_diff = sqrt(sum(weight * ((team_a_runs - team_b_runs) - mean_diff)^2))`

### Verdict rules
- **PASS** if:
  - `sd_total >= 1.95`, or
  - `sd_diff >= 1.60`, or
  - `0.47 <= p_a <= 0.53` **and** `sd_diff >= 1.20`

- **CAP** if not PASS and:
  - `sd_total >= 1.25`, or
  - `sd_diff >= 0.95`, or
  - `0.44 <= p_a <= 0.56`

- **OK** otherwise

## SECTION 7 — TOTALS GATE

For totals, backend applies to `abs(mean_total - market_total)`:

- **3u:** gap ≥ **1.20**
- **1u:** gap ≥ **0.80** and < **1.20**
- **LEAN:** gap ≥ **0.50** and < **0.80**
- **PASS:** gap < **0.50**

### Totals modifiers
- If `weather.available == false`:
  - add **0.20** to all **OVER** thresholds
  - add **0.10** to all **UNDER** thresholds

- If `weather.available == true` and either:
  - `weather.wind_effect` starts with `"out_to"` and `weather.wind_speed_mph >= 10`, or
  - `park.park_factor_runs >= 1.08`
  
  then reduce **OVER** thresholds by **0.10**

- If `weather.available == true` and `weather.wind_effect == "in"` and `weather.wind_speed_mph >= 10`, reduce **UNDER** thresholds by **0.10**

- If `dispersion_verdict == "CAP"`, max totals stake is **1u**
- If `dispersion_verdict == "PASS"`, no totals bet

## SECTION 8 — EXECUTION DECLARATION

**Option B — RUNNABLE CODE**

```python
import math

def mlb_quant_scenarios(game):
    def clamp(x, lo, hi):
        return max(lo, min(hi, x))

    def split_mod(offense, opp_hand):
        base_woba = offense["team_woba"]
        base_iso = offense["team_iso"]
        vs = offense.get("vs_hand", {})
        if vs.get("available") and vs.get("split_vs") == opp_hand:
            use_woba = vs["woba"]
            use_iso = vs["iso"]
        else:
            use_woba = base_woba
            use_iso = base_iso
        mod = 1.0 + 0.025 * ((use_woba - base_woba) / 0.010) + 0.015 * ((use_iso - base_iso) / 0.015)
        return clamp(mod, 0.90, 1.10), use_iso

    def offense_anchor(rpg):
        return clamp(4.15 + 0.55 * (rpg - 4.15), 3.15, 5.30)

    def env_factors(g):
        weather = g["weather"]
        if not weather.get("available", False):
            return 1.0, 1.0, 0.0, ""
        park = g["park"]
        temp_f = weather["temp_f"]
        wind_speed = weather["wind_speed_mph"]
        wind_effect = weather["wind_effect"]
        roof = str(park.get("roof", "open")).lower()

        temp_adj = clamp((temp_f - 72.0) * 0.0025, -0.05, 0.05)
        run_wind = 0.0
        hr_wind = 0.0

        if isinstance(wind_effect, str) and wind_effect.startswith("out_to"):
            run_wind = clamp(wind_speed * 0.0045, 0.0, 0.07)
            hr_wind = clamp(wind_speed * 0.0050, 0.0, 0.08)
        elif wind_effect == "in":
            run_wind = clamp(-wind_speed * 0.0038, -0.06, 0.0)
            hr_wind = clamp(-wind_speed * 0.0042, -0.07, 0.0)
        elif isinstance(wind_effect, str) and ("cross" in wind_effect):
            run_wind = clamp(wind_speed * 0.0015, -0.02, 0.02)
            hr_wind = clamp(wind_speed * 0.0010, -0.015, 0.015)

        if roof != "open":
            temp_adj *= 0.60
            run_wind *= 0.40
            hr_wind *= 0.40

        env_run = clamp(park["park_factor_runs"] * (1.0 + temp_adj + run_wind), 0.90, 1.16)
        env_hr = clamp(park["park_factor_hr"] * (1.0 + 0.5 * temp_adj + hr_wind), 0.88, 1.18)
        return env_run, env_hr, wind_speed, wind_effect

    def starter_multiplier(starter):
        gs = starter.get("gs", 0) or 0
        ip = starter.get("ip", 0) or 0
        if gs == 0 and ip == 0:
            return 1.0, True
        k_pct = starter.get("k_pct", 22.0) or 22.0
        bb_pct = starter.get("bb_pct", 8.0) or 8.0
        kb = k_pct - bb_pct
        q = 1.0
        q += 0.10 * ((starter.get("fip", 4.10) - 4.10) / 1.0)
        q += 0.03 * ((starter.get("era", 4.10) - 4.10) / 1.0)
        q -= 0.045 * ((kb - 14.0) / 8.0)
        q += 0.035 * (((starter.get("hr9", 1.10) or 1.10) - 1.10) / 0.40)
        q -= 0.025 * (((starter.get("gb_pct", 43.0) or 43.0) - 43.0) / 12.0)
        days_rest = starter.get("days_rest", 5) or 5
        if days_rest <= 4:
            q += 0.01
        elif days_rest >= 6:
            q -= 0.01
        return clamp(q, 0.80, 1.23), False

    def bullpen_multiplier(bullpen):
        if not bullpen.get("available", False):
            return 1.0, 0.0
        era = bullpen["pen_era"]
        fip = bullpen["pen_fip"]
        ip3 = bullpen["bullpen_ip_last_3d"]
        ip7 = bullpen["bullpen_ip_last_7d"]

        quality = 1.0 + 0.09 * (((0.65 * fip + 0.35 * era) - 3.95) / 1.0)
        stress_adj = 0.0
        stress_score = 0.0

        if ip3 > 13:
            stress_adj += 0.09
            stress_score += 1.8
        elif ip3 > 10:
            stress_adj += 0.05
            stress_score += 1.0
        elif ip3 < 5:
            stress_adj -= 0.02
            stress_score -= 0.5

        if ip7 > 27:
            stress_adj += 0.06
            stress_score += 1.1
        elif ip7 > 23:
            stress_adj += 0.03
            stress_score += 0.6
        elif ip7 < 16:
            stress_adj -= 0.01
            stress_score -= 0.3

        return clamp(quality + stress_adj, 0.88, 1.22), stress_score

    def starter_share(starter, bullpen, is_debut):
        if is_debut:
            return 0.56
        share = 0.62
        days_rest = starter.get("days_rest", 5) or 5
        gs = starter.get("gs", 0) or 0
        ip = starter.get("ip", 0) or 0.0
        ip_per_gs = (ip / gs) if gs else 0.0

        if days_rest >= 5:
            share += 0.01
        if days_rest <= 4:
            share -= 0.01
        if gs >= 18 and ip_per_gs >= 5.8:
            share += 0.01
        if gs <= 8 or ip_per_gs < 5.2:
            share -= 0.03
        if bullpen.get("available", False) and (bullpen.get("bullpen_ip_last_3d", 0) or 0) > 10:
            share += 0.01

        return clamp(share, 0.55, 0.67)

    def power_signal(offense, opp_starter, opp_bullpen, env_hr, opp_hand):
        _, use_iso = split_mod(offense, opp_hand)
        gs = opp_starter.get("gs", 0) or 0
        ip = opp_starter.get("ip", 0) or 0
        debut = (gs == 0 and ip == 0)

        hr9 = opp_starter.get("hr9", 1.10) or 1.10
        gb = opp_starter.get("gb_pct", 43.0) or 43.0
        k_pct = opp_starter.get("k_pct", 22.0) or 22.0
        bb_pct = opp_starter.get("bb_pct", 8.0) or 8.0

        s = 0.0
        if debut:
            s += 0.05
        if hr9 >= 1.45:
            s += 0.16
        elif hr9 >= 1.25:
            s += 0.10
        elif hr9 <= 0.90:
            s -= 0.06

        if gb <= 36:
            s += 0.10
        elif gb >= 50:
            s -= 0.06

        if k_pct >= 26 and bb_pct <= 6.5:
            s -= 0.07

        if use_iso >= 0.175:
            s += 0.06
        elif use_iso <= 0.140:
            s -= 0.04

        if env_hr > 1.05:
            s += 0.06
        elif env_hr < 0.96:
            s -= 0.03

        if opp_bullpen.get("available", False) and (opp_bullpen.get("bullpen_ip_last_3d", 0) or 0) > 10:
            s += 0.05

        return clamp(s, -0.15, 0.35)

    def compress_pair(a_runs, b_runs, hi_total=8.75, lo_total=6.2):
        total = a_runs + b_runs
        if total > hi_total and total > 0:
            cut = 0.82 * (total - hi_total)
            a_runs -= cut * (a_runs / total)
            b_runs -= cut * (b_runs / total)
        elif total < lo_total:
            add = 0.45 * (lo_total - total)
            if total > 0:
                a_runs += add * (a_runs / total)
                b_runs += add * (b_runs / total)
            else:
                a_runs += add / 2.0
                b_runs += add / 2.0
        return clamp(a_runs, 1.70, 6.10), clamp(b_runs, 1.70, 6.10)

    def finalize_runs(a_runs, b_runs, prefer_team_a):
        a_runs = round(max(0.0, a_runs), 2)
        b_runs = round(max(0.0, b_runs), 2)
        if a_runs == b_runs:
            if prefer_team_a:
                a_runs = round(a_runs + 0.10, 2)
            else:
                b_runs = round(b_runs + 0.10, 2)
        total_runs = round(a_runs + b_runs, 2)
        winner_flag_team_a = 1 if a_runs > b_runs else 0
        return a_runs, b_runs, total_runs, winner_flag_team_a

    def rounded_weights(raw_weights):
        total = sum(raw_weights)
        norm = [w / total for w in raw_weights]
        scaled = [w * 10000.0 for w in norm]
        floors = [int(math.floor(x)) for x in scaled]
        remainder = 10000 - sum(floors)
        order = sorted(range(len(norm)), key=lambda i: (scaled[i] - floors[i], norm[i]), reverse=True)
        for idx in order[:remainder]:
            floors[idx] += 1
        return [f / 10000.0 for f in floors]

    team_a = game["team_a"]
    team_b = game["team_b"]

    env_run, env_hr, wind_speed, wind_effect = env_factors(game)

    a_split_mod, _ = split_mod(team_a["offense"], team_b["starter"]["hand"])
    b_split_mod, _ = split_mod(team_b["offense"], team_a["starter"]["hand"])

    starter_mult_a, debut_a = starter_multiplier(team_a["starter"])
    starter_mult_b, debut_b = starter_multiplier(team_b["starter"])

    bullpen_mult_a, stress_a = bullpen_multiplier(team_a["bullpen"])
    bullpen_mult_b, stress_b = bullpen_multiplier(team_b["bullpen"])

    share_a = starter_share(team_a["starter"], team_a["bullpen"], debut_a)
    share_b = starter_share(team_b["starter"], team_b["bullpen"], debut_b)

    pitch_mult_vs_batting_a = share_b * starter_mult_b + (1.0 - share_b) * bullpen_mult_b
    pitch_mult_vs_batting_b = share_a * starter_mult_a + (1.0 - share_a) * bullpen_mult_a

    base_a = offense_anchor(team_a["offense"]["runs_per_game"])
    base_a *= a_split_mod
    base_a *= (1.0 + 0.58 * (pitch_mult_vs_batting_a - 1.0))
    base_a *= (1.0 + 0.34 * (env_run - 1.0))
    base_a *= 0.97

    base_b = offense_anchor(team_b["offense"]["runs_per_game"])
    base_b *= b_split_mod
    base_b *= (1.0 + 0.58 * (pitch_mult_vs_batting_b - 1.0))
    base_b *= (1.0 + 0.34 * (env_run - 1.0))
    base_b *= 1.00

    base_a, base_b = compress_pair(base_a, base_b, hi_total=8.75, lo_total=6.2)
    base_a = clamp(base_a, 1.90, 6.10)
    base_b = clamp(base_b, 1.90, 6.10)

    power_a = power_signal(team_a["offense"], team_b["starter"], team_b["bullpen"], env_hr, team_b["starter"]["hand"])
    power_b = power_signal(team_b["offense"], team_a["starter"], team_a["bullpen"], env_hr, team_a["starter"]["hand"])

    control_signal = 0.0
    if starter_mult_a < 0.97:
        control_signal += 0.04
    if starter_mult_b < 0.97:
        control_signal += 0.04
    if bullpen_mult_a < 0.99 and stress_a <= 0:
        control_signal += 0.02
    if bullpen_mult_b < 0.99 and stress_b <= 0:
        control_signal += 0.02
    if env_run > 1.08:
        control_signal -= 0.08
    elif env_run < 0.97:
        control_signal += 0.05
    if wind_effect == "in" and wind_speed >= 10:
        control_signal += 0.06
    if isinstance(wind_effect, str) and wind_effect.startswith("out_to") and wind_speed >= 10:
        control_signal -= 0.06
    if team_a["offense"]["runs_per_game"] > 4.8 and team_b["offense"]["runs_per_game"] > 4.8:
        control_signal -= 0.03

    debut_count = (1 if debut_a else 0) + (1 if debut_b else 0)
    total_vol_score = abs(env_run - 1.0) * 2.0 + abs(power_a) + abs(power_b) + 0.20 * abs(stress_a - stress_b) + 0.40 * debut_count

    w_base = 0.38
    if abs(base_a - base_b) >= 0.75:
        w_base += 0.05
    elif abs(base_a - base_b) <= 0.25:
        w_base -= 0.03
    if total_vol_score > 0.45:
        w_base -= 0.03
    if debut_count > 0:
        w_base -= 0.05
    w_base = clamp(w_base, 0.28, 0.48)

    w_away = 0.16
    if power_a >= 0.20:
        w_away += 0.07
    elif power_a >= 0.10:
        w_away += 0.04
    elif power_a <= -0.05:
        w_away -= 0.03
    if env_run > 1.08:
        w_away += 0.02
    if stress_b > 0.8:
        w_away += 0.03
    if debut_b:
        w_away += 0.02
    w_away = clamp(w_away, 0.06, 0.30)

    w_home = 0.16
    if power_b >= 0.20:
        w_home += 0.07
    elif power_b >= 0.10:
        w_home += 0.04
    elif power_b <= -0.05:
        w_home -= 0.03
    if env_run > 1.08:
        w_home += 0.02
    if stress_a > 0.8:
        w_home += 0.03
    if debut_a:
        w_home += 0.02
    w_home = clamp(w_home, 0.06, 0.30)

    w_under = 0.18
    if control_signal >= 0.10:
        w_under += 0.06
    elif control_signal <= -0.05:
        w_under -= 0.06
    if debut_count > 0:
        w_under -= 0.04
    w_under = clamp(w_under, 0.06, 0.28)

    stress_gap = stress_b - stress_a
    w_bull = 0.12
    if abs(stress_gap) >= 0.8:
        w_bull += 0.08
    elif abs(stress_gap) >= 0.4:
        w_bull += 0.04
    else:
        w_bull += 0.01
    if (team_a["starter"].get("days_rest", 5) or 5) <= 4 and (team_b["starter"].get("days_rest", 5) or 5) <= 4:
        w_bull += 0.02
    if debut_count > 0:
        w_bull += 0.03
    w_bull = clamp(w_bull, 0.07, 0.25)

    away_bump = clamp(0.22 + 0.72 * max(0.0, power_a) + 0.06 * max(0.0, stress_b), 0.18, 0.62)
    home_bump = clamp(0.22 + 0.72 * max(0.0, power_b) + 0.06 * max(0.0, stress_a), 0.18, 0.62)
    low_cut = clamp(0.48 + 0.45 * max(0.0, env_run - 1.0) + 0.10 * max(0.0, power_a + power_b), 0.45, 0.85)
    pen_bump = clamp(0.26 + 0.12 * abs(stress_gap), 0.22, 0.62)

    baseline_pref_a = base_a > base_b
    s1_a, s1_b, s1_t, s1_w = finalize_runs(base_a, base_b, baseline_pref_a)

    s2_a = base_a + away_bump
    s2_b = base_b + (0.05 if env_run > 1.08 else 0.00)
    if s2_a <= s2_b:
        s2_a = s2_b + 0.24
    s2_a, s2_b, s2_t, s2_w = finalize_runs(s2_a, s2_b, True)

    s3_a = base_a + (0.05 if env_run > 1.08 else 0.00)
    s3_b = base_b + home_bump
    if s3_b <= s3_a:
        s3_b = s3_a + 0.24
    s3_a, s3_b, s3_t, s3_w = finalize_runs(s3_a, s3_b, False)

    under_a = max(0.30, base_a - low_cut * (0.95 if base_a > base_b else 1.00))
    under_b = max(0.30, base_b - low_cut * (0.95 if base_b > base_a else 1.00))
    s4_a, s4_b, s4_t, s4_w = finalize_runs(under_a, under_b, baseline_pref_a)

    if stress_b > stress_a + 0.35:
        late_title = "Late away surge"
        late_a = base_a + pen_bump
        late_b = max(0.30, base_b - 0.08)
        if late_a <= late_b:
            late_a = late_b + 0.20
        late_pref_a = True
    elif stress_a > stress_b + 0.35:
        late_title = "Late home surge"
        late_a = max(0.30, base_a - 0.08)
        late_b = base_b + pen_bump
        if late_b <= late_a:
            late_b = late_a + 0.20
        late_pref_a = False
    else:
        late_title = "Trading chances late"
        if base_a >= base_b:
            late_a = base_a + 0.16
            late_b = base_b + 0.10
            late_pref_a = True
        else:
            late_a = base_a + 0.10
            late_b = base_b + 0.16
            late_pref_a = False

    s5_a, s5_b, s5_t, s5_w = finalize_runs(late_a, late_b, late_pref_a)

    raw_scenarios = [
        {"title": "Baseline balance", "raw_weight": w_base, "team_a_runs": s1_a, "team_b_runs": s1_b, "total_runs": s1_t, "winner_flag_team_a": s1_w},
        {"title": "Away homer burst", "raw_weight": w_away, "team_a_runs": s2_a, "team_b_runs": s2_b, "total_runs": s2_t, "winner_flag_team_a": s2_w},
        {"title": "Home homer burst", "raw_weight": w_home, "team_a_runs": s3_a, "team_b_runs": s3_b, "total_runs": s3_t, "winner_flag_team_a": s3_w},
        {"title": "Starter control game", "raw_weight": w_under, "team_a_runs": s4_a, "team_b_runs": s4_b, "total_runs": s4_t, "winner_flag_team_a": s4_w},
        {"title": late_title, "raw_weight": w_bull, "team_a_runs": s5_a, "team_b_runs": s5_b, "total_runs": s5_t, "winner_flag_team_a": s5_w},
    ]

    final_weights = rounded_weights([s["raw_weight"] for s in raw_scenarios])
    for s, w in zip(raw_scenarios, final_weights):
        s["weight"] = w

    raw_scenarios.sort(key=lambda x: (-x["weight"], -x["raw_weight"], x["title"]))

    scenarios = []
    for i, s in enumerate(raw_scenarios, start=1):
        scenarios.append({
            "scenario_id": i,
            "title": s["title"],
            "weight": round(s["weight"], 4),
            "team_a_runs": round(s["team_a_runs"], 2),
            "team_b_runs": round(s["team_b_runs"], 2),
            "total_runs": round(s["total_runs"], 2),
            "winner_flag_team_a": int(s["winner_flag_team_a"])
        })

    mean_total = sum(s["weight"] * s["total_runs"] for s in scenarios)
    mean_diff = sum(s["weight"] * (s["team_a_runs"] - s["team_b_runs"]) for s in scenarios)
    sd_total = math.sqrt(sum(s["weight"] * ((s["total_runs"] - mean_total) ** 2) for s in scenarios))
    sd_diff = math.sqrt(sum(s["weight"] * (((s["team_a_runs"] - s["team_b_runs"]) - mean_diff) ** 2) for s in scenarios))
    p_a = sum(s["weight"] for s in scenarios if s["winner_flag_team_a"] == 1)

    if sd_total >= 1.95 or sd_diff >= 1.60 or (0.47 <= p_a <= 0.53 and sd_diff >= 1.20):
        verdict = "PASS"
    elif sd_total >= 1.25 or sd_diff >= 0.95 or (0.44 <= p_a <= 0.56):
        verdict = "CAP"
    else:
        verdict = "OK"

    return {
        "game_id": game["game_id"],
        "dispersion_verdict": verdict,
        "scenarios": scenarios
    }
```

## CHANGE CONFIRMATION — FOUR TOUCHED SECTIONS

1. **Section 4.1**  
   Tightened the offense shrink from `4.20 + 0.60*(runs_per_game - 4.20)` to `4.15 + 0.55*(runs_per_game - 4.15)`, with clamp narrowed to **[3.15, 5.30]**.

2. **Section 4.7b**  
   Lowered the compression knee from **9.0** to **8.75** and increased the excess reduction from **75%** to **82%**. The low-total rebound rule stays **45% below 6.2**.

3. **Section 4.8**  
   Reduced positive tail magnitudes:
   - homer burst base/adders tightened to `0.22 + 0.72*signal + 0.06*stress`, clamp **[0.18, 0.62]**
   - late bullpen surge tightened to `0.26 + 0.12*abs(stress_gap)`, clamp **[0.22, 0.62]**
   - neutral late-trading path reduced to **+0.16 / +0.10**

4. **Section 8 code**  
   Updated only to implement those Section 4 changes. Wind handling, schema, scenario ordering, weight normalization, gates, and dispersion mechanics are unchanged.