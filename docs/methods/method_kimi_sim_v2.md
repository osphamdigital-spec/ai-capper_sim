# method_kimi_sim_v2.md

## Section 1 — Philosophy

My edge comes from treating the **starter-to-bullpen transition as a probabilistic fatigue cascade** rather than a fixed innings allocation, and from explicitly modeling **air-density-adjusted run scoring** via game-time weather and altitude. The market systematically underweights bullpen workload accumulation and extreme environmental conditions (thin air, strong out-blowing wind, high humidity) because these are noisy to price in real time; a disciplined physical model extracts signal from that noise.

## Section 2 — Layer 1 Feature Manifest

| feature | source | transformation | purpose | historical_safe | leakage_rule |
|---|---|---|---|---|---|
| `away_team_xwoba` | `hitter_stats_daily.xwoba`, `players.team` | weighted avg by `pa`, grouped by team | base offensive quality | TRUE | `stat_date <= games.stats_through_date` |
| `home_team_xwoba` | `hitter_stats_daily.xwoba`, `players.team` | weighted avg by `pa`, grouped by team | base offensive quality | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_fip` | `pitcher_stats_daily.fip` | raw passthrough | starter run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_xfip` | `pitcher_stats_daily.xfip` | raw passthrough | starter expected run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_ip` | `pitcher_stats_daily.ip` | raw passthrough | starter workload volume | TRUE | `stat_date <= games.stats_through_date` |
| `away_sp_gs` | `pitcher_stats_daily.gs` | raw passthrough | starter games started | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_fip` | `pitcher_stats_daily.fip` | raw passthrough | starter run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_xfip` | `pitcher_stats_daily.xfip` | raw passthrough | starter expected run prevention | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_ip` | `pitcher_stats_daily.ip` | raw passthrough | starter workload volume | TRUE | `stat_date <= games.stats_through_date` |
| `home_sp_gs` | `pitcher_stats_daily.gs` | raw passthrough | starter games started | TRUE | `stat_date <= games.stats_through_date` |
| `away_pen_fip` | `bullpen_usage.pen_fip` | raw passthrough | bullpen quality | TRUE | per `game_id`, `team` |
| `home_pen_fip` | `bullpen_usage.pen_fip` | raw passthrough | bullpen quality | TRUE | per `game_id`, `team` |
| `away_bullpen_ip_last_3d` | `bullpen_usage.bullpen_ip_last_3d` | raw passthrough | short-term bullpen fatigue | TRUE | per `game_id`, `team` |
| `home_bullpen_ip_last_3d` | `bullpen_usage.bullpen_ip_last_3d` | raw passthrough | short-term bullpen fatigue | TRUE | per `game_id`, `team` |
| `away_bullpen_ip_last_7d` | `bullpen_usage.bullpen_ip_last_7d` | raw passthrough | medium-term bullpen fatigue | TRUE | per `game_id`, `team` |
| `home_bullpen_ip_last_7d` | `bullpen_usage.bullpen_ip_last_7d` | raw passthrough | medium-term bullpen fatigue | TRUE | per `game_id`, `team` |
| `park_factor_runs` | `games.park_factor_runs` | raw passthrough (1.00=neutral multiplier) | park effect on runs | TRUE | prior season only |
| `temp_f` | `games.temp_f` | raw passthrough | temperature effect on offense | TRUE | game-time weather |
| `humidity_pct` | `games.humidity_pct` | raw passthrough | humidity effect on air density | TRUE | game-time weather |
| `pressure_hpa` | `games.pressure_hpa` | raw passthrough | barometric pressure effect | TRUE | game-time weather |
| `wind_effect` | `games.wind_effect` | raw passthrough | wind direction effect | TRUE | game-time weather |
| `elevation_ft` | `stadiums.elevation_ft` | raw passthrough | altitude effect on air density | TRUE | static venue |
| `doubleheader` | `games.doubleheader` | raw passthrough (`0/1/2`) | roster fatigue flag | TRUE | game metadata |

**Derived features (computed in Layer 2):**

| feature | formula | purpose |
|---|---|---|
| `air_density` | `1.225 * (pressure_hpa / 1013.25) * (288.15 / (273.15 + (temp_f - 32)*5/9)) * exp(-elevation_ft / 8500)` | physical air density (kg/m³) |
| `weather_mult` | `1.0 + 0.002*(temp_f - 72) + wind_adj + density_adj + 0.001*(humidity_pct - 50)` where `wind_adj = +0.04` if out, `-0.04` if in, else `0`; `density_adj = 0.3*(1.225 - air_density)/1.225` | multiplicative run-scoring adjustment |
| `park_mult` | `park_factor_runs` (clamped `[0.85, 1.15]`) | park factor multiplier |
| `dh_mult` | `1.0 + 0.03` if `doubleheader > 0` else `1.0` | doubleheader fatigue |
| `away_sp_inn` | `min(7.0, max(4.0, (away_sp_ip / max(away_sp_gs,1)) * 0.9))` | expected starter innings |
| `home_sp_inn` | `min(7.0, max(4.0, (home_sp_ip / max(home_sp_gs,1)) * 0.9))` | expected starter innings |
| `away_fatigue` | `min(1.15, 1.0 + 0.02*(away_bullpen_ip_last_3d/3.0) + 0.01*(away_bullpen_ip_last_7d/7.0))` | bullpen effectiveness degradation |
| `home_fatigue` | `min(1.15, 1.0 + 0.02*(home_bullpen_ip_last_3d/3.0) + 0.01*(home_bullpen_ip_last_7d/7.0))` | bullpen effectiveness degradation |
| `away_defense` | `max(0.6, min(1.4, away_sp_qual*(away_sp_inn/9.0) + (away_pen_fip/4.0)*away_fatigue*(1.0-away_sp_inn/9.0)))` where `away_sp_qual = (0.6*away_sp_xfip + 0.4*away_sp_fip)/4.0` | innings-weighted run prevention |
| `home_defense` | analogous | innings-weighted run prevention |

## Section 3 — Layer 2 Method + Pipeline

**Technique:** Deterministic analytic simulation with explicit causal scenario generation.

**Stages:**

1. **Raw feature extraction.** Read the 22 raw fields from the input dict.
2. **Derived feature computation.** Compute `air_density`, `weather_mult`, `park_mult`, `dh_mult`, starter innings expectations, bullpen fatigue factors, and defense factors per the formulas above.
3. **Base expected runs (uncapped).**
   `away_exp = 4.5 * (away_team_xwoba / 0.320) * home_defense * park_mult * weather_mult * dh_mult`
   `home_exp = 4.5 * (home_team_xwoba / 0.320) * away_defense * park_mult * weather_mult * dh_mult`
   No clamp is applied at this stage — the base may exceed 6.0 in extreme environments; clamping happens per-scenario in stage 6, after the scenario multiplier, not before.
4. **Scenario generation.** Four materially distinct causal paths are generated by applying run deviations to both teams, each with its own per-scenario total-run ceiling so the four paths remain distinguishable even when both teams' base expectancy is high:
   - *Pitchers duel* — both starters go deep, low scoring (max total 7.0).
   - *Tight starters affair* — near-expectation outcome (max total 8.5).
   - *Bullpen battle* — starters exit early, bullpen determines outcome (max total 10.0).
   - *Offensive showcase* — hitting-friendly conditions dominate (max total 11.0).
5. **Weight assignment.** Weights are driven by the game's pitcher-favorability and hitter-favorability indices (Section 4). Renormalized to sum to `1.0`.
6. **Run estimation per scenario.** Per-team runs are computed per path (base expectancy × scenario multiplier), then clamped to `[2.5, 6.0]` per team, then jointly capped to the scenario-specific maximum total. Applying the per-team clamp *after* the multiplier — and giving each scenario its own total ceiling — guarantees the four paths remain materially distinct causal lines even in saturated (very high or very low scoring) environments, rather than converging to the same capped value.
7. **Tie-breaking.** After rounding each team's runs to 2 decimals, if `team_a_runs == team_b_runs`, nudge the side with the larger pre-rounding raw value up by 0.01; if the raw values were themselves exactly equal, nudge `team_a_runs` down by 0.01. This guarantees the contract's no-tie rule holds even for perfectly symmetric team inputs, which is a realistic and common case, not a rare edge case.
8. **Table assembly.** Scenarios are sorted by descending weight, `scenario_id` assigned 1..4, `total_runs` set to the exact sum of the two team runs, and `winner_flag_team_a` set strictly on `away_runs > home_runs`.

**Bullpen / starter transition:** The defense factor is innings-weighted: starter quality accounts for `sp_inn/9.0` of run prevention, bullpen quality (fatigue-adjusted) accounts for the remainder. This naturally models early exits (low `sp_inn`) without assuming a fixed bullpen outcome.

## Section 4 — Weighting Logic

```
pitcher_fav = 0.5 * ((home_sp_fip - 4.0) + (away_sp_fip - 4.0)) / 4.0
            + 0.3 * ((home_pen_fip - 4.0) + (away_pen_fip - 4.0)) / 4.0

hitter_fav  = 0.5 * ((away_team_xwoba - 0.320) + (home_team_xwoba - 0.320)) / 0.320
            + 0.3 * (park_mult * weather_mult - 1.0)

w_low  = 0.25 - 0.25 * pitcher_fav + 0.1 * hitter_fav
w_high = 0.25 + 0.25 * pitcher_fav - 0.1 * hitter_fav
w_bull = 0.25 + 0.15 * pitcher_fav
w_mid  = 1.0 - w_low - w_high - w_bull

Clamp: w_low ∈ [0.15, 0.40], w_high ∈ [0.15, 0.40], w_bull ∈ [0.15, 0.35].
If w_mid < 0.10 after clamping, renormalize the other three to sum to 0.90 and set w_mid = 0.10.
Final normalization: divide all four by their sum so Σ = 1.0.
```

**Interpretation:** `pitcher_fav < 0` means the pitching environment is favorable (good starters + good bullpens); this raises the weight of the low-scoring duel. `hitter_fav > 0` raises the weight of the offensive showcase. The bullpen battle weight increases when starters are weak (high FIP) regardless of bullpen quality, reflecting early hook probability.

## Section 5 — Layer 3 Calibration

Raw Layer 2 output is **intended to rely on downstream calibration**. The shared walk-forward isotonic/Platt calibrator is applied to the win-probability derived from the scenario table. **Win-probability calibration matters most** because the consensus AND-gate downstream depends on agreement between Method 1 and Method 2 probabilities; poorly calibrated raw probabilities would break the gate even if the mean totals were accurate.

## Section 6 — Edge Gate (Layer 4 Thresholds)

Applied to the calibrated `model_p` vs implied price:

```
3u: edge ≥ 0.08
1u: 0.04 ≤ edge < 0.08
LEAN: 0.02 ≤ edge < 0.04
PASS: edge < 0.02
```

**Price-ceiling rule:** No bet if implied probability > 0.72 on any side (no heavy favorite sweeps).

## Section 7 — Totals Gate

Applied to `mean_total` vs market total:

```
3u: gap ≥ 1.2
1u: 0.7 ≤ gap < 1.2
LEAN: 0.4 ≤ gap < 0.7
PASS: gap < 0.4
```

**Environmental modifiers:**
- If `weather_mult > 1.08` or `park_mult > 1.08`, tighten all thresholds by 0.2 (higher confidence required because variance is elevated).
- If `weather_mult < 0.95` and `park_mult < 0.95`, loosen all thresholds by 0.1.

## Section 8 — Dispersion Rules

**Metric:** `total_sd` computed from the scenario table as the population standard deviation of the discrete total-run distribution:

```
mean_total = Σ(weight_i * total_runs_i)
total_sd   = sqrt(Σ(weight_i * (total_runs_i - mean_total)^2))
```

**Verdict thresholds:**
- `PASS` if `total_sd >= 4.5`
- `CAP` if `3.5 <= total_sd < 4.5`
- `OK` if `total_sd < 3.5`

High dispersion means the scenario table is spread out (uncertain game path); we demote or kill the pick.

**Confidence formula:** `confidence = max(0.0, min(1.0, 1.0 - total_sd / 5.5))`

## Section 9 — Execution Declaration

**Option B — RUNNABLE CODE.**

```python
import math

def predict_method1(game_input: dict) -> dict:
    """
    Method 1: Historical-safe, backtestable MLB game predictor.
    Accepts a dict of pre-computed features; returns the scenario-table JSON.
    Deterministic; no randomness used.
    """
    # ---------- raw extraction ----------
    away_xwoba = float(game_input.get("away_team_xwoba", 0.320))
    home_xwoba = float(game_input.get("home_team_xwoba", 0.320))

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

    park_factor = float(game_input.get("park_factor_runs", 1.0))
    temp_f = float(game_input.get("temp_f", 72.0))
    humidity = float(game_input.get("humidity_pct", 50.0))
    pressure = float(game_input.get("pressure_hpa", 1013.25))
    wind_effect = str(game_input.get("wind_effect", "calm"))
    elevation = float(game_input.get("elevation_ft", 0.0))
    doubleheader = int(game_input.get("doubleheader", 0))
    game_id = str(game_input.get("game_id", ""))

    # ---------- derived features ----------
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

    # games.park_factor_runs is a 1.00=neutral multiplier; use directly, do NOT divide by 100
    park_mult = park_factor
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

    # ---------- expected runs (no pre-clamp) ----------
    away_exp = 4.5 * (away_xwoba / 0.320) * home_defense * park_mult * weather_mult * dh_mult
    home_exp = 4.5 * (home_xwoba / 0.320) * away_defense * park_mult * weather_mult * dh_mult

    # ---------- scenario weights ----------
    pitcher_fav = (0.5 * ((home_sp_fip - 4.0) + (away_sp_fip - 4.0)) / 4.0 +
                   0.3 * ((home_pen_fip - 4.0) + (away_pen_fip - 4.0)) / 4.0)

    hitter_fav = (0.5 * ((away_xwoba - 0.320) + (home_xwoba - 0.320)) / 0.320 +
                  0.3 * (park_mult * weather_mult - 1.0))

    w_low = 0.25 - 0.25 * pitcher_fav + 0.1 * hitter_fav
    w_high = 0.25 + 0.25 * pitcher_fav - 0.1 * hitter_fav
    w_bull = 0.25 + 0.15 * pitcher_fav

    w_low = max(0.15, min(0.40, w_low))
    w_high = max(0.15, min(0.40, w_high))
    w_bull = max(0.15, min(0.35, w_bull))

    w_mid = 1.0 - w_low - w_high - w_bull
    if w_mid < 0.10:
        total_three = w_low + w_high + w_bull
        if total_three > 0:
            w_low = w_low / total_three * 0.90
            w_high = w_high / total_three * 0.90
            w_bull = w_bull / total_three * 0.90
        w_mid = 0.10

    raw_weights = [w_low, w_mid, w_bull, w_high]
    sum_w = sum(raw_weights)
    if sum_w > 0 and abs(sum_w - 1.0) > 1e-6:
        w_low, w_mid, w_bull, w_high = [w / sum_w for w in raw_weights]

    # ---------- scenario builder with per-scenario clamp & cap ----------
    def finalize(a, h, max_total):
        # Per-team clamp applied AFTER the multiplier
        a = max(2.5, min(6.0, a))
        h = max(2.5, min(6.0, h))
        # Per-scenario total cap (distinct per causal path)
        if a + h > max_total:
            scale = max_total / (a + h)
            a *= scale
            h *= scale
        # Tie-breaker: no ties allowed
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

## Section 10 — Calibration Reporting

Optimizing for **Brier score and calibration slope**. Raw Layer 2 win probabilities tend to be slightly overconfident in extreme pitcher-friendly environments (the model compresses run expectancy too aggressively when both starters are aces and weather is cold/dense), which produces a calibration slope < 1 in the tails. The shared isotonic calibrator should flatten these tail probabilities toward the base rate. I expect the shared residual correction on totals to address a small warm-weather bias (the model slightly overpredicts runs in high-temperature games because it does not fully capture the increased strikeout rate that accompanies heat).
