# method2_predictor_kimi_v2.md

## Section 1 — Philosophy

Method 2 exploits the **confirmed batting order** to measure lineup construction quality, platoon alignment, and granular batter-vs-arsenal matchups that team aggregates wash out. The market prices team identity, not the specific nine hitters facing a specific pitch mix; when a lineup is stacked with hitters who excel against the starter's two most-used pitches, or when a manager rests three regulars in a favorable platoon spot, the true win probability shifts materially from the team-aggregate baseline.

## Section 2 — Layer 1 Feature Manifest

**Historical-safe base (also used by Method 1):**

| feature | source | transformation | purpose | historical_safe | leakage_rule |
|---|---|---|---|---|---|
| `away_sp_fip` | `pitcher_stats_daily.fip` | raw passthrough | starter run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_xfip` | `pitcher_stats_daily.xfip` | raw passthrough | starter expected run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_ip` | `pitcher_stats_daily.ip` | raw passthrough | starter workload | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_gs` | `pitcher_stats_daily.gs` | raw passthrough | starter games started | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_fip` | `pitcher_stats_daily.fip` | raw passthrough | starter run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_xfip` | `pitcher_stats_daily.xfip` | raw passthrough | starter expected run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_ip` | `pitcher_stats_daily.ip` | raw passthrough | starter workload | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_gs` | `pitcher_stats_daily.gs` | raw passthrough | starter games started | TRUE | `stat_date <= games.stats_through_date` |
| `away_pen_fip` | `bullpen_usage.pen_fip` | raw passthrough | bullpen quality | TRUE | per `game_id`, `team` |
| `home_pen_fip` | `bullpen_usage.pen_fip` | raw passthrough | bullpen quality | TRUE | per `game_id`, `team` |
| `away_bullpen_ip_last_3d` | `bullpen_usage.bullpen_ip_last_3d` | raw passthrough | bullpen fatigue | TRUE | per `game_id`, `team` |
| `home_bullpen_ip_last_3d` | `bullpen_usage.bullpen_ip_last_3d` | raw passthrough | bullpen fatigue | TRUE | per `game_id`, `team` |
| `away_bullpen_ip_last_7d` | `bullpen_usage.bullpen_ip_last_7d` | raw passthrough | bullpen fatigue | TRUE | per `game_id`, `team` |
| `home_bullpen_ip_last_7d` | `bullpen_usage.bullpen_ip_last_7d` | raw passthrough | bullpen fatigue | TRUE | per `game_id`, `team` |
| `park_factor_runs` | `games.park_factor_runs` | raw passthrough (`/100`) | park effect | TRUE | prior season only |
| `temp_f` | `games.temp_f` | raw passthrough | temperature | TRUE | game-time weather |
| `humidity_pct` | `games.humidity_pct` | raw passthrough | humidity | TRUE | game-time weather |
| `pressure_hpa` | `games.pressure_hpa` | raw passthrough | pressure | TRUE | game-time weather |
| `wind_effect` | `games.wind_effect` | raw passthrough | wind direction | TRUE | game-time weather |
| `elevation_ft` | `stadiums.elevation_ft` | raw passthrough | altitude | TRUE | static |
| `doubleheader` | `games.doubleheader` | raw passthrough | fatigue flag | TRUE | game metadata |

**M2-only confirmed-lineup features:**

| feature | source | transformation | purpose | historical_safe | leakage_rule |
|---|---|---|---|---|---|
| `away_lineup` | `lineups.batting_order`, `lineups.player_id`, `lineups.captured_at` | ordered array of 9 player slots | confirmed order and identity | FALSE (M2-only) | `captured_at` must be ≥ official lock time; never box-score order |
| `home_lineup` | `lineups.batting_order`, `lineups.player_id`, `lineups.captured_at` | ordered array of 9 player slots | confirmed order and identity | FALSE (M2-only) | `captured_at` must be ≥ official lock time; never box-score order |
| `away_lineup_xwoba` | `hitter_stats_daily.xwoba`, `lineups` | slot-weighted avg by PA share | lineup-specific offensive quality | FALSE (M2-only) | `stat_date <= stats_through_date` |
| `home_lineup_xwoba` | `hitter_stats_daily.xwoba`, `lineups` | slot-weighted avg by PA share | lineup-specific offensive quality | FALSE (M2-only) | `stat_date <= stats_through_date` |
| `away_batter_hand` | `players.bat_hand` | joined via `lineups.player_id` | platoon classification | FALSE (M2-only) | static identity |
| `home_batter_hand` | `players.bat_hand` | joined via `lineups.player_id` | platoon classification | FALSE (M2-only) | static identity |
| `home_sp_hand` | `players.pitch_hand` | joined via starter `player_id` | platoon key for away lineup | FALSE (M2-only) | static identity |
| `away_sp_hand` | `players.pitch_hand` | joined via starter `player_id` | platoon key for home lineup | FALSE (M2-only) | static identity |
| `home_arsenal` | `pitch_arsenal_daily.pitch_type`, `usage_pct` | array of pitch types + usage for home starter | matchup input | FALSE (M2-only) | `stat_date <= stats_through_date` |
| `away_arsenal` | `pitch_arsenal_daily.pitch_type`, `usage_pct` | array of pitch types + usage for away starter | matchup input | FALSE (M2-only) | `stat_date <= stats_through_date` |
| `away_matchup_xwoba` | `batter_vs_pitchtype_daily.xwoba`, `batter_vs_pitchtype_daily.pitches` | arsenal-weighted avg of each batter's xwoba vs each pitch type | granular matchup quality | FALSE (M2-only) | `stat_date <= stats_through_date` |
| `home_matchup_xwoba` | `batter_vs_pitchtype_daily.xwoba`, `batter_vs_pitchtype_daily.pitches` | arsenal-weighted avg of each batter's xwoba vs each pitch type | granular matchup quality | FALSE (M2-only) | `stat_date <= stats_through_date` |

**Derived features (M2-specific):**

| feature | formula | purpose |
|---|---|---|
| `away_platoon_adj` | `1.0 + 0.04 * Σ(pa_weight_i * platoon_sign_i)` where `platoon_sign = +1` if batter has advantage vs pitcher hand, `-1` if disadvantage, `0` for same-side switch hitters | lineup-level platoon run adjustment |
| `home_platoon_adj` | analogous | lineup-level platoon run adjustment |
| `away_matchup_factor` | `1.0 + Σ(pa_weight_i * (matchup_ratio_i - 1.0))` where `matchup_ratio = arsenal_weighted(batter_xwoba_vs_pitchtype) / batter_xwoba` (minimum 20 pitches per type) | arsenal-specific over/under-performance |
| `home_matchup_factor` | analogous | arsenal-specific over/under-performance |
| `lineup_variance` | `Σ(pa_weight_i * (xwoba_i - lineup_xwoba)^2)` averaged across both teams | measures lineup volatility (stars-and-scrubs vs balanced) |

## Section 3 — Layer 2 Method + Pipeline

**Technique:** Lineup-augmented analytic simulation with matchup and platoon overlays.

**Stages:**

1. **Raw feature extraction.** Pull base environmental/defense features (same as Method 1) and the confirmed lineups with per-slot hitter data.
2. **Lineup quality computation.** Compute `away_lineup_xwoba` and `home_lineup_xwoba` as PA-share-weighted averages of the confirmed nine hitters. This replaces the team-aggregate `away_team_xwoba` used in Method 1.
3. **Platoon alignment.** For each slot, compare `bat_hand` to the opposing starter's `pitch_hand`. Sum signed advantages weighted by PA share to produce `away_platoon_adj` and `home_platoon_adj`.
4. **Arsenal matchup.** For each batter, look up their `batter_vs_pitchtype_daily.xwoba` against each pitch type in the starter's arsenal (filtering types with < 20 pitches seen). Compute an arsenal-weighted `matchup_ratio` vs the batter's overall xwoba. Aggregate across the lineup to produce `away_matchup_factor` and `home_matchup_factor`.
5. **Lineup volatility.** Compute `lineup_variance` as the PA-weighted variance of xwoba within each lineup. High variance (star-heavy lineups) increases the weight of volatile scenarios.
6. **Expected runs (uncapped).**
   `away_exp = 4.5 * (away_lineup_xwoba / 0.320) * away_platoon_adj * away_matchup_factor * home_defense * park_mult * weather_mult * dh_mult`
   `home_exp` analogous. No clamp is applied at this stage — clamping happens per-scenario, after the scenario multiplier (see stage 8).
7. **Scenario generation & weighting.** Same four causal paths as Method 1, but weights are perturbed by `lineup_variance`:
   - `variance_boost = min(0.10, lineup_variance * 5.0)`
   - Added to `w_high` and subtracted from `w_low` (unbalanced lineups increase tail probability).
8. **Run estimation per scenario.** Per-team runs are computed per path (base expectancy × scenario multiplier), then clamped to `[2.5, 6.0]` per team, then jointly capped to a scenario-specific maximum total (7.0 / 8.5 / 10.0 / 11.0 for Pitchers duel / Tight starters affair / Bullpen battle / Offensive showcase respectively). Applying the clamp after the multiplier and giving each scenario its own ceiling guarantees the four paths stay materially distinct even when both lineups' base expectancy is saturated.
9. **Tie-breaking.** After rounding, if `team_a_runs == team_b_runs`, nudge the side with the larger pre-rounding raw value up by 0.01; if the raw values were exactly equal, nudge `team_a_runs` down by 0.01.
10. **Table assembly.** Sort by weight, assign `scenario_id` 1..4.

**Bullpen / starter transition:** Identical innings-weighted defense factor as Method 1; the lineup information affects only the offensive side and the scenario weights.

**Independence from Method 1:** When the confirmed lineup differs from the season-long team average (rest days, platoon swaps, call-ups), `away_lineup_xwoba` diverges from `away_team_xwoba`, `platoon_adj` shifts the run expectancy, and `matchup_factor` adds granular signal. These are genuine causal drivers, not artificial perturbations.

## Section 4 — Weighting Logic

```
pitcher_fav = 0.5 * ((home_sp_fip - 4.0) + (away_sp_fip - 4.0)) / 4.0
            + 0.3 * ((home_pen_fip - 4.0) + (away_pen_fip - 4.0)) / 4.0

hitter_fav  = 0.5 * ((away_lineup_xwoba - 0.320) + (home_lineup_xwoba - 0.320)) / 0.320
            + 0.3 * (park_mult * weather_mult - 1.0)

variance_boost = min(0.10, lineup_variance * 5.0)

w_low  = 0.25 - 0.25 * pitcher_fav + 0.1 * hitter_fav - variance_boost
w_high = 0.25 + 0.25 * pitcher_fav - 0.1 * hitter_fav + variance_boost
w_bull = 0.25 + 0.15 * pitcher_fav
w_mid  = 1.0 - w_low - w_high - w_bull

Clamp: w_low ∈ [0.12, 0.40], w_high ∈ [0.12, 0.40], w_bull ∈ [0.12, 0.35].
If w_mid < 0.08, renormalize the other three to sum to 0.92 and set w_mid = 0.08.
Final normalization: divide all four by their sum so Σ = 1.0.
```

## Section 5 — Layer 3 Calibration

Method 2 is **not fit on history** (no historical pick-time lineup feed exists yet), so shared calibration defaults to `identity`. If a live or historical lineup-timing feed is later sourced, I would most want **win-probability calibration** applied first, because the consensus AND-gate depends on probability agreement between the two methods, and lineup-level variance can produce sharper tail probabilities than the team-aggregate baseline.

## Section 6 — Edge Gate (Layer 4 Thresholds)

```
3u: edge ≥ 0.08
1u: 0.04 ≤ edge < 0.08
LEAN: 0.02 ≤ edge < 0.04
PASS: edge < 0.02
```

**Price-ceiling rule:** No bet if implied probability > 0.72 on any side.

## Section 7 — Totals Gate

```
3u: gap ≥ 1.2
1u: 0.7 ≤ gap < 1.2
LEAN: 0.4 ≤ gap < 0.7
PASS: gap < 0.4
```

**Environmental modifiers:**
- If `weather_mult > 1.08` or `park_mult > 1.08`, tighten all thresholds by 0.2.
- If `weather_mult < 0.95` and `park_mult < 0.95`, loosen all thresholds by 0.1.

## Section 8 — Dispersion Rules

**Metric:** `total_sd` computed from the scenario table as the population standard deviation of total runs:

```
mean_total = Σ(weight_i * total_runs_i)
total_sd   = sqrt(Σ(weight_i * (total_runs_i - mean_total)^2))
```

**Verdict thresholds:**
- `PASS` if `total_sd >= 4.5`
- `CAP` if `3.5 <= total_sd < 4.5`
- `OK` if `total_sd < 3.5`

**Confidence formula:** `confidence = max(0.0, min(1.0, 1.0 - total_sd / 5.5))`

## Section 9 — Execution Declaration

**Option B — RUNNABLE CODE.**

```python
import math

def predict_method2(game_input: dict) -> dict:
    """
    Method 2: Live, lineup-rich MLB predictor.
    Uses confirmed batting order, platoon alignment, and arsenal matchups.
    Deterministic; no randomness.
    """
    # ---------- base raw extraction ----------
    away_sp_fip = float(game_input.get("away_sp_fip", 4.0))
    away_sp_xfip = float(game_input.get("away_sp_xfip", 4.0))
    away_sp_ip = float(game_input.get("away_sp_ip", 0.0))
    away_sp_gs = int(game_input.get("away_sp_gs", 0))

    home_sp_fip = float(game_input.get("home_sp_fip", 4.0))
    home_sp_xfip = float(game_input.get("home_sp_xfip", 4.0))
    home_sp_ip = float(game_input.get("home_sp_ip", 0.0))
    home_sp_gs = int(game_input.get("home_sp_gs", 0))

    away_pen_fip = float(game_input.get("away_pen_fip", 4.0))
    home_pen_fip = float(game_input.get("home_pen_fip", 4.0))

    away_bp_3d = float(game_input.get("away_bullpen_ip_last_3d", 0.0))
    home_bp_3d = float(game_input.get("home_bullpen_ip_last_3d", 0.0))
    away_bp_7d = float(game_input.get("away_bullpen_ip_last_7d", 0.0))
    home_bp_7d = float(game_input.get("home_bullpen_ip_last_7d", 0.0))

    park_factor = float(game_input.get("park_factor_runs", 100.0))
    temp_f = float(game_input.get("temp_f", 72.0))
    humidity = float(game_input.get("humidity_pct", 50.0))
    pressure = float(game_input.get("pressure_hpa", 1013.25))
    wind_effect = str(game_input.get("wind_effect", "calm"))
    elevation = float(game_input.get("elevation_ft", 0.0))
    doubleheader = int(game_input.get("doubleheader", 0))
    game_id = str(game_input.get("game_id", ""))

    # ---------- M2-only lineup extraction ----------
    away_lineup = game_input.get("away_lineup", [])
    home_lineup = game_input.get("home_lineup", [])
    home_sp_hand = str(game_input.get("home_sp_hand", "R"))
    away_sp_hand = str(game_input.get("away_sp_hand", "R"))
    home_arsenal = game_input.get("home_sp_arsenal", [])
    away_arsenal = game_input.get("away_sp_arsenal", [])

    # PA weights by batting order (1..9)
    pa_weights = [0.121, 0.118, 0.115, 0.112, 0.109, 0.106, 0.103, 0.100, 0.097]

    # ---------- derived base features (same as M1) ----------
    t_k = 273.15 + (temp_f - 32.0) * 5.0 / 9.0
    air_density = 1.225 * (pressure / 1013.25) * (288.15 / t_k) * math.exp(-elevation / 8500.0)

    wind_adj = 0.0
    if wind_effect in ("out_to_lf", "out_to_rf"):
        wind_adj = 0.04
    elif wind_effect == "in":
        wind_adj = -0.04

    density_adj = 0.3 * (1.225 - air_density) / 1.225
    weather_mult = 1.0 + 0.002 * (temp_f - 72.0) + wind_adj + density_adj + 0.001 * (humidity - 50.0)
    weather_mult = max(0.85, min(1.15, weather_mult))

    park_mult = park_factor / 100.0
    park_mult = max(0.85, min(1.15, park_mult))

    dh_mult = 1.0 + 0.03 if doubleheader > 0 else 1.0

    away_sp_inn = min(7.0, max(4.0, (away_sp_ip / max(away_sp_gs, 1)) * 0.9))
    home_sp_inn = min(7.0, max(4.0, (home_sp_ip / max(home_sp_gs, 1)) * 0.9))

    away_fatigue = min(1.15, 1.0 + 0.02 * (away_bp_3d / 3.0) + 0.01 * (away_bp_7d / 7.0))
    home_fatigue = min(1.15, 1.0 + 0.02 * (home_bp_3d / 3.0) + 0.01 * (home_bp_7d / 7.0))

    away_sp_qual = (0.6 * away_sp_xfip + 0.4 * away_sp_fip) / 4.0
    away_defense = away_sp_qual * (away_sp_inn / 9.0) + (away_pen_fip / 4.0) * away_fatigue * (1.0 - away_sp_inn / 9.0)
    away_defense = max(0.6, min(1.4, away_defense))

    home_sp_qual = (0.6 * home_sp_xfip + 0.4 * home_sp_fip) / 4.0
    home_defense = home_sp_qual * (home_sp_inn / 9.0) + (home_pen_fip / 4.0) * home_fatigue * (1.0 - home_sp_inn / 9.0)
    home_defense = max(0.6, min(1.4, home_defense))

    # ---------- M2: lineup quality ----------
    def slot_xwoba(lineup):
        return sum(pa_weights[i] * lineup[i].get("xwoba", 0.320) for i in range(min(9, len(lineup))))

    away_lineup_xwoba = slot_xwoba(away_lineup) if len(away_lineup) >= 9 else 0.320
    home_lineup_xwoba = slot_xwoba(home_lineup) if len(home_lineup) >= 9 else 0.320

    # ---------- M2: platoon adjustment ----------
    def platoon_adj(lineup, pitcher_hand):
        if len(lineup) < 9:
            return 1.0
        score = 0.0
        for i in range(9):
            hand = lineup[i].get("bat_hand", "R")
            if hand == "S":
                score += pa_weights[i]
            elif (hand == "L" and pitcher_hand == "R") or (hand == "R" and pitcher_hand == "L"):
                score += pa_weights[i]
            else:
                score -= pa_weights[i]
        return 1.0 + 0.04 * score

    away_platoon = platoon_adj(away_lineup, home_sp_hand)
    home_platoon = platoon_adj(home_lineup, away_sp_hand)

    # ---------- M2: arsenal matchup ----------
    def matchup_factor(lineup, arsenal):
        if len(lineup) < 9 or not arsenal:
            return 1.0
        factor = 1.0
        for i in range(9):
            batter = lineup[i]
            bxwoba = max(batter.get("xwoba", 0.320), 0.200)
            batter_matchup = 0.0
            total_usage = 0.0
            for pitch in arsenal:
                pt = pitch.get("pitch_type", "")
                usage = pitch.get("usage_pct", 0.0) / 100.0
                bvpt = batter.get("vs_pitchtype", {}).get(pt, {})
                if bvpt and bvpt.get("pitches", 0) >= 20:
                    ratio = bvpt.get("xwoba", bxwoba) / bxwoba
                    batter_matchup += usage * ratio
                else:
                    batter_matchup += usage * 1.0
                total_usage += usage
            if total_usage > 0:
                factor += pa_weights[i] * (batter_matchup / total_usage - 1.0)
        return factor

    away_matchup = matchup_factor(away_lineup, home_arsenal)
    home_matchup = matchup_factor(home_lineup, away_arsenal)

    # ---------- M2: lineup variance ----------
    def lineup_var(lineup, lineup_xwoba):
        if len(lineup) < 9:
            return 0.0
        return sum(pa_weights[i] * (max(lineup[i].get("xwoba", 0.320), 0.200) - lineup_xwoba) ** 2 for i in range(9))

    away_var = lineup_var(away_lineup, away_lineup_xwoba)
    home_var = lineup_var(home_lineup, home_lineup_xwoba)
    lineup_variance = (away_var + home_var) / 2.0

    # ---------- expected runs (no pre-clamp) ----------
    away_exp = (4.5 * (away_lineup_xwoba / 0.320) *
                away_platoon * away_matchup * home_defense *
                park_mult * weather_mult * dh_mult)
    home_exp = (4.5 * (home_lineup_xwoba / 0.320) *
                home_platoon * home_matchup * away_defense *
                park_mult * weather_mult * dh_mult)

    # ---------- scenario weights (variance-adjusted) ----------
    pitcher_fav = (0.5 * ((home_sp_fip - 4.0) + (away_sp_fip - 4.0)) / 4.0 +
                   0.3 * ((home_pen_fip - 4.0) + (away_pen_fip - 4.0)) / 4.0)

    hitter_fav = (0.5 * ((away_lineup_xwoba - 0.320) + (home_lineup_xwoba - 0.320)) / 0.320 +
                  0.3 * (park_mult * weather_mult - 1.0))

    variance_boost = min(0.10, lineup_variance * 5.0)

    w_low = 0.25 - 0.25 * pitcher_fav + 0.1 * hitter_fav - variance_boost
    w_high = 0.25 + 0.25 * pitcher_fav - 0.1 * hitter_fav + variance_boost
    w_bull = 0.25 + 0.15 * pitcher_fav

    w_low = max(0.12, min(0.40, w_low))
    w_high = max(0.12, min(0.40, w_high))
    w_bull = max(0.12, min(0.35, w_bull))

    w_mid = 1.0 - w_low - w_high - w_bull
    if w_mid < 0.08:
        total_three = w_low + w_high + w_bull
        if total_three > 0:
            w_low = w_low / total_three * 0.92
            w_high = w_high / total_three * 0.92
            w_bull = w_bull / total_three * 0.92
        w_mid = 0.08

    raw_weights = [w_low, w_mid, w_bull, w_high]
    sum_w = sum(raw_weights)
    if sum_w > 0 and abs(sum_w - 1.0) > 1e-6:
        w_low, w_mid, w_bull, w_high = [w / sum_w for w in raw_weights]

    # ---------- scenario builder with per-scenario clamp & cap ----------
    def finalize(a, h, max_total):
        a = max(2.5, min(6.0, a))
        h = max(2.5, min(6.0, h))
        if a + h > max_total:
            scale = max_total / (a + h)
            a *= scale
            h *= scale
        a_r = round(a, 2)
        h_r = round(h, 2)
        if a_r == h_r:
            if a > h:
                a_r = round(a_r + 0.01, 2)
            elif h > a:
                h_r = round(h_r + 0.01, 2)
            else:
                a_r = round(a_r - 0.01, 2)
        return a_r, h_r

    scenarios = []

    a1, h1 = finalize(away_exp * 0.80, home_exp * 0.80, 7.0)
    scenarios.append({
        "title": "Pitchers duel",
        "weight": round(w_low, 4),
        "team_a_runs": a1,
        "team_b_runs": h1,
        "total_runs": round(a1 + h1, 2),
        "winner_flag_team_a": 1 if a1 > h1 else 0
    })

    a2, h2 = finalize(away_exp * 0.95, home_exp * 0.95, 8.5)
    scenarios.append({
        "title": "Tight starters affair",
        "weight": round(w_mid, 4),
        "team_a_runs": a2,
        "team_b_runs": h2,
        "total_runs": round(a2 + h2, 2),
        "winner_flag_team_a": 1 if a2 > h2 else 0
    })

    a3, h3 = finalize(away_exp * 1.10, home_exp * 1.10, 10.0)
    scenarios.append({
        "title": "Bullpen battle",
        "weight": round(w_bull, 4),
        "team_a_runs": a3,
        "team_b_runs": h3,
        "total_runs": round(a3 + h3, 2),
        "winner_flag_team_a": 1 if a3 > h3 else 0
    })

    a4, h4 = finalize(away_exp * 1.25, home_exp * 1.25, 11.0)
    scenarios.append({
        "title": "Offensive showcase",
        "weight": round(w_high, 4),
        "team_a_runs": a4,
        "team_b_runs": h4,
        "total_runs": round(a4 + h4, 2),
        "winner_flag_team_a": 1 if a4 > h4 else 0
    })

    scenarios.sort(key=lambda x: x["weight"], reverse=True)
    for idx, s in enumerate(scenarios, start=1):
        s["scenario_id"] = idx

    # ---------- dispersion ----------
    totals = [s["total_runs"] for s in scenarios]
    weights = [s["weight"] for s in scenarios]
    mean_total = sum(w * t for w, t in zip(weights, totals))
    total_sd = math.sqrt(sum(w * (t - mean_total) ** 2 for w, t in zip(weights, totals)))

    if total_sd >= 4.5:
        dispersion = "PASS"
    elif total_sd >= 3.5:
        dispersion = "CAP"
    else:
        dispersion = "OK"

    return {
        "game_id": game_id,
        "dispersion_verdict": dispersion,
        "scenarios": scenarios
    }
```

## Section 10 — Feature Importance Ranking

1. **Lineup-quality (`lineup_xwoba`)** — replaces team aggregate; primary driver of expected runs.
2. **Arsenal matchup (`matchup_factor`)** — highest-granularity M2 feature; directly measures whether the confirmed nine hitters handle the starter's pitch mix.
3. **Platoon alignment (`platoon_adj`)** — large, systematic run swing when a lineup is stacked with opposite-hand hitters vs a same-handed starter.
4. **Starter quality (`sp_fip`, `sp_xfip`)** — caps the run ceiling; same as Method 1 but now interacting with lineup specifics.
5. **Bullpen fatigue (`bullpen_ip_last_3d`, `bullpen_ip_last_7d`)** — determines late-inning volatility.
6. **Park/weather (`park_mult`, `weather_mult`)** — context adjustment; moves the baseline.
7. **Lineup variance (`lineup_variance`)** — modulates scenario weights; secondary but genuine independence source from Method 1.
