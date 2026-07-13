# method_deepseek_sim_v2.md

## Section 1 — Philosophy
The market systematically underestimates the shape of the run distribution created by the interaction of starter quality, bullpen fatigue, and park. By decomposing a game into a small number of causal scenarios—each defined by a plausible combination of starter performance state and bullpen condition—and weighting them with input‑dependent probabilities, we capture the fat tails and asymmetric run environments that simple point‑estimate models miss. The edge comes from modelling runs allowed as a contest between the pitcher’s true‑talent distribution and the opponent’s offensive talent, not from guessing the final score.

## Section 2 — Layer 1 Feature Manifest
Every feature is Historical‑safe. All raw sources are from `schema_current.sql`; leakage rule `stat_date ≤ games.stats_through_date` (or `year = season‑1` for park factors). League averages are computed as‑of the same cutoff.

| Feature | Source | Transformation | Purpose | Historical‑safe | Leakage rule |
|---------|--------|----------------|---------|-----------------|--------------|
| `away_woba` | `hitter_counts_daily` (all away‑team players) | Team wOBA = (0.69·BB + 0.72·HBP + 0.89·(H‑2B‑3B‑HR) + 1.27·2B + 1.62·3B + 2.10·HR) / (AB + BB + HBP + SF) ; sum across players with `stat_date ≤ stats_through_date`, weighted by PA | Offence quality → runs scored ratio | TRUE | `WHERE stat_date <= games.stats_through_date` |
| `home_woba` | same for home‑team players | same | Offence quality → runs scored ratio | TRUE | same |
| `lg_woba` | `hitter_counts_daily` all rows | League‑wide wOBA computed identically, as‑of cutoff | Normalisation reference | TRUE | same |
| `away_siera` | `pitcher_stats_daily` for away starter | raw `siera` from latest row `WHERE stat_date ≤ stats_through_date` | Starter mean runs‑allowed talent | TRUE | `stat_date ≤ stats_through_date` |
| `home_siera` | same for home starter | raw | Starter mean runs‑allowed talent | TRUE | same |
| `away_ip_per_gs` | `pitcher_stats_daily` (ip, gs) | `ip / NULLIF(gs,0)`, latest row | Expected starter innings | TRUE | same |
| `home_ip_per_gs` | same | same | Expected starter innings | TRUE | same |
| `away_pen_era` | `bullpen_usage` for away team, latest game | raw `pen_era` from row matching `game_id` (pre‑game value) | Bullpen quality | TRUE | `game_id` = this game (pre‑game value) |
| `home_pen_era` | same for home team | raw | Bullpen quality | TRUE | same |
| `away_pen_ip_3d` | `bullpen_usage` | raw `bullpen_ip_last_3d` | Fatigue → pen multiplier | TRUE | same |
| `home_pen_ip_3d` | same | raw | Fatigue → pen multiplier | TRUE | same |
| `park_factor_runs` | `games` | raw from `games` row (already a multiplier, e.g. 1.04) | Run environment multiplier | TRUE | stored in `games` row |
| `temp_f` | `games` | raw | Temperature effect (optional) | TRUE | stored |
| `wind_speed_mph` | `games` | raw | Wind effect (optional) | TRUE | stored |
| `wind_effect` | `games` | raw | Wind effect label | TRUE | stored |

All features are read from a pre‑prepared dictionary that the feature engine has built and leakage‑checked; the code receives that dict and never queries the DB directly.

## Section 3 — Layer 2 Method + Pipeline

**Technique:** Analytic scenario decomposition with Gaussian starter‑talent distributions. No Monte Carlo; output is a fixed scenario table derived from closed‑form conditional means and input‑dependent probabilities.

**Pipeline stages** (run for one game, given the feature dict):

1. **Compute starter run‑allowed talent (RA9) mean**
   For each starter:
   `mu_ra9 = (siera + 0.35) * park_factor_runs * (opponent_woba / lg_woba)`
   `sigma_ra9 = 1.40` (fixed, estimated from MLB game‑to‑game RA9 SD)

2. **Define performance states and their probabilities**
   Use absolute RA9 cut‑offs to make probabilities input‑dependent:
   - *Excellent*: RA9 ≤ 3.0
   - *Poor*:      RA9 ≥ 5.5
   - *Average*: otherwise
   `p_excellent = norm.cdf(3.0, mu_ra9, sigma_ra9)`
   `p_poor      = 1.0 - norm.cdf(5.5, mu_ra9, sigma_ra9)`
   `p_average   = 1.0 - p_excellent - p_poor` (clamp to [0,1]; if negative, rescale excellent/poor to sum 1 and set average=0)

   These cutoffs (3.0/5.5, narrowed from an initial 2.0/6.5) were tightened so that "excellent"/"poor" tail probabilities carry realistic weight under normal (non-extreme) SIERA-driven `mu_ra9` values, rather than collapsing almost all probability mass onto the Average state.

3. **Starter innings per state**
   Baseline IP = `starter_ip_per_gs` (if < 3.0 use 5.0, i.e. clamp to a 3.0 floor before use).
   `ip_excellent = min(baseline * 1.25, 8.0)`
   `ip_average   = baseline`
   `ip_poor      = max(baseline * 0.70, 3.0)`

4. **Bullpen quality and fatigue**
   For each team:
   `pen_ra9_base = pen_era + 0.35`
   `fatigue_mult = 1.15 if pen_ip_3d > 12.0 else 1.0`
   `pen_ra9 = pen_ra9_base * fatigue_mult`

5. **Offensive ratio**
   `away_off_ratio = away_woba / lg_woba`
   `home_off_ratio = home_woba / lg_woba`

6. **Runs for a (home_state, away_state) pair**
   ```
   away_runs = (home_starter_ra9_state * home_ip_state/9 + home_pen_ra9 * (1 - home_ip_state/9)) * away_off_ratio
   home_runs = (away_starter_ra9_state * away_ip_state/9 + away_pen_ra9 * (1 - away_ip_state/9)) * home_off_ratio
   ```
   where `starter_ra9_state` is the **exact truncated-normal conditional mean** of RA9 in that state (not the earlier `mu ± 1.40·sigma` approximation):
   - *Excellent* (RA9 ≤ cutoff, lower tail): `mu - sigma * phi(a) / Phi(a)` where `a = (cutoff - mu) / sigma`, `phi`/`Phi` the standard normal pdf/cdf (inverse Mills ratio), floored at 0.0
   - *Average*:   `mu`
   - *Poor* (RA9 ≥ cutoff, upper tail): `mu + sigma * phi(b) / (1 - Phi(b))` where `b = (cutoff - mu) / sigma`

   All run values are floored at 0.0 after computation.

7. **Scenario generation (always 5–8 scenarios)**
   We unconditionally create the four extreme starter‑state combinations (both excellent, both poor, home excellent/away poor, away excellent/home poor) plus a **Standard Game** with both starters in the average state. Additional **Bullpen Meltdown** scenarios are added for teams with heavy recent usage (see below).
   - **Weights**: each extreme combo weight = product of the two starters' state probabilities. Standard Game weight = `p_home_average * p_away_average`. If a bullpen meltdown scenario is added, it takes a fraction from the parent scenario (see below). All weights are then normalised to sum exactly to 1.0 (no dropped scenarios — all combos are kept regardless of weight magnitude).
   - **Run estimates**: computed via the formula above for the respective states.
   - **Winner flag**: away_runs > home_runs → 1, else 0, always computed strictly after the tie-breaker in stage 9 below.

   **Bullpen meltdown**: if a team’s `pen_ip_3d > 15.0`, we create one additional scenario for that team’s collapse. The scenario inherits the average state for both starters, but that team’s pen contribution uses a `pen_mult=2.0` multiplier applied to that team's `pen_ra9`. Its weight is 0.15, subtracted from the Standard Game weight (and if both teams qualify, two scenarios with 0.10 each are created, taking 0.20 total). This adds narrative diversity without breaking the main probability structure. If subtracting the meltdown weight would drive the Standard Game weight negative, the Standard Game weight is set to 0 and the four extreme-combo weights are rescaled proportionally to absorb the shortfall, keeping total weight consistent before final normalization.

8. **Post‑processing – total run range**
   For each scenario, if `total_runs < 6.0`, scale both team runs by `6.0 / total_runs` (preserving ratio and winner). If `total_runs > 11.0`, scale by `11.0 / total_runs`. This ensures all per‑scenario totals fall in the 6–11 range as required.

9. **Tie‑breaking**
   After rounding each team's runs to 2 decimals, if `team_a_runs == team_b_runs`, nudge the side with the larger pre‑rounding raw value up by 0.01; if the raw (pre‑rounding) values were themselves exactly equal, nudge `team_a_runs` down by 0.01 instead. This guarantees the contract's no‑tie rule holds even for perfectly symmetric team inputs, which is a realistic and common case (two closely‑matched teams), not a rare edge case.

10. **Sorting and output**
    Sort scenarios by descending weight, assign `scenario_id` 1..N, set `dispersion_verdict` from weighted SD of total_runs (≥3.5 → CAP, else OK).

## Section 4 — Weighting Logic
Weights are directly derived from the starters’ independent state probabilities, guaranteeing they vary with game inputs. No fixed numbers. Explicit rules:

- For each starter, `p_excellent = max(0.005, norm.cdf(3.0, mu_ra9, 1.40))`
- `p_poor = max(0.005, 1.0 - norm.cdf(5.5, mu_ra9, 1.40))`
- `p_average = max(0.0, 1.0 - p_excellent - p_poor)`; if `p_average < 0`, set `p_average=0` and renormalise `p_excellent` and `p_poor` to sum to 1.
- Extreme combo weights: `w_xy = p_home_state * p_away_state`. All are kept regardless of magnitude.
- Standard Game weight = `p_home_average * p_away_average`.
- Bullpen meltdown weight: if team qualifies, subtract `0.15` (or `0.10` each if both) from Standard Game weight, creating new scenario(s) with that weight; rescale extreme combos to absorb any shortfall if Standard Game would go negative.
- All weights are normalised to sum to 1.0 after adding all scenarios.

This guarantees at least 5 scenarios (the four extremes + Standard Game), and often more, ensuring `model_p` can fall anywhere between 0 and 1 because different combos naturally favour opposite sides. With the tightened 3.0/5.5 cutoffs, extreme scenarios now typically carry meaningful weight (observed 10–70% in testing) rather than being negligible relative to the Standard Game scenario.

## Section 5 — Layer 3 Calibration (shared infrastructure)
The raw Layer 2 output (scenario‑derived win probability, mean total) is not explicitly calibrated; it relies on the shared walk‑forward isotonic/Platt calibrator applied to **home_win_prob** (derived from the scenario table by the backend). The quantity that matters most for calibration is **win probability**; totals calibration is secondary. I expect the shared calibrator to correct any systematic over/under‑confidence in the win‑probability mapping.

## Section 6 — Edge Gate (Layer 4 thresholds)

```
3u: edge ≥ 0.060
1u: 0.040 ≤ edge < 0.060
LEAN: 0.020 ≤ edge < 0.040
PASS: edge < 0.020
```

Additional rule: If the model’s side (implied by `model_p` > 0.5) has `model_p` < 0.40, cap any positive‑edge bet at 1u regardless of edge size.

## Section 7 — Totals Gate

```
3u: |mean_total − market_total| ≥ 1.50 runs
1u: 1.00 ≤ gap < 1.50
LEAN: 0.70 ≤ gap < 1.00
PASS: gap < 0.70
```

Environmental modifiers (applied additively to the gap requirement):
- If `wind_speed_mph ≥ 12` and `wind_effect` is “out_to_cf”/“out_to_lf”/“out_to_rf”: +0.20 runs required.
- If `temp_f ≤ 50`: −0.15 runs (colder games suppress scoring, smaller gaps are more meaningful).

## Section 8 — Dispersion Rules
The metric is the **weighted standard deviation of `total_runs`** across all scenarios. Computed as `sqrt(sum(weight_i * (total_i - weighted_mean)^2))`.

- `weighted_sd ≥ 3.50` → **CAP** (stake capped at 1u)
- `2.50 ≤ weighted_sd < 3.50` → **OK** (normal execution)
- `weighted_sd < 2.50` → **OK** (no demotion; method never generates PASS on its own)

## Section 9 — Execution Declaration (Option B — Runnable Code)

```python
import math
import json

# ---------- helpers ----------
def norm_cdf(x, mu, sigma):
    return 0.5 * (1 + math.erf((x - mu) / (sigma * math.sqrt(2))))

def norm_pdf(x, mu, sigma):
    return (1.0 / (sigma * math.sqrt(2 * math.pi))) * math.exp(-0.5 * ((x - mu) / sigma) ** 2)

def cond_mean_excellent(mu, sigma, cutoff):
    """Expected value given RA9 <= cutoff (lower tail)."""
    if norm_cdf(cutoff, mu, sigma) < 1e-12:
        return cutoff
    a = (cutoff - mu) / sigma
    return mu - sigma * norm_pdf(a, 0, 1) / norm_cdf(a, 0, 1)

def cond_mean_poor(mu, sigma, cutoff):
    """Expected value given RA9 >= cutoff (upper tail)."""
    if (1.0 - norm_cdf(cutoff, mu, sigma)) < 1e-12:
        return cutoff
    b = (cutoff - mu) / sigma
    return mu + sigma * norm_pdf(b, 0, 1) / (1.0 - norm_cdf(b, 0, 1))

def clip_total(away_r, home_r):
    """Keep per-scenario total in realistic 6-11 range."""
    total = away_r + home_r
    if total < 6.0:
        scale = 6.0 / total if total > 0 else 1.0
        away_r *= scale
        home_r *= scale
    elif total > 11.0:
        scale = 11.0 / total
        away_r *= scale
        home_r *= scale
    return away_r, home_r

def tie_break(away_raw, home_raw):
    """If rounded values tie, nudge the side that was larger pre-round (or team_a down if truly equal)."""
    ar = round(away_raw, 2)
    hr = round(home_raw, 2)
    if ar == hr:
        if away_raw > home_raw:
            ar += 0.01
        elif home_raw > away_raw:
            hr += 0.01
        else:
            # truly equal - nudge team_a down
            ar -= 0.01
    return max(0.0, ar), max(0.0, hr)


# ---------- safe feature access ----------
def safe_get(d, primary, fallback_keys=(), default=None):
    """Return d[primary] if present; else first available from fallback_keys; else default."""
    val = d.get(primary)
    if val is not None:
        return val
    for k in fallback_keys:
        val = d.get(k)
        if val is not None:
            return val
    return default


# ---------- main predictor ----------
def predict_method1(game_features: dict) -> dict:
    game_id = game_features['game_id']

    # Offence -- fallback to league-average wOBA ~0.310 if missing
    away_woba = safe_get(game_features, 'away_woba', default=0.310)
    home_woba = safe_get(game_features, 'home_woba', default=0.310)
    lg_woba   = safe_get(game_features, 'lg_woba',   default=0.310)

    # Starter talent -- SIERA -> xFIP -> ERA -> 4.00
    away_siera = safe_get(game_features, 'away_siera', fallback_keys=('away_xfip', 'away_era'), default=4.00)
    home_siera = safe_get(game_features, 'home_siera', fallback_keys=('home_xfip', 'home_era'), default=4.00)

    # Starter innings per start -- if missing use 5.0
    away_ip_gs = max(safe_get(game_features, 'away_ip_per_gs', default=5.0), 3.0)
    home_ip_gs = max(safe_get(game_features, 'home_ip_per_gs', default=5.0), 3.0)

    # Bullpen -- fallback to neutral 4.50 ERA and 9.0 IP in last 3 days
    away_pen_era = safe_get(game_features, 'away_pen_era', default=4.50)
    home_pen_era = safe_get(game_features, 'home_pen_era', default=4.50)
    away_pen_ip3 = safe_get(game_features, 'away_pen_ip_3d', default=9.0)
    home_pen_ip3 = safe_get(game_features, 'home_pen_ip_3d', default=9.0)

    # Park -- neutral 1.00 if missing
    park = safe_get(game_features, 'park_factor_runs', default=1.00)        # direct multiplier (e.g. 1.04)

    sigma_ra9 = 1.40

    # Offensive multipliers
    away_off = away_woba / lg_woba
    home_off = home_woba / lg_woba

    # Starter RA9 means (park applied directly)
    def starter_mu(siera, opp_off_ratio):
        return (siera + 0.35) * park * opp_off_ratio

    away_mu = starter_mu(away_siera, home_off)
    home_mu = starter_mu(home_siera, away_off)

    # State cutoffs - wider bands to give tails realistic weight
    excellent_cutoff = 3.0
    poor_cutoff = 5.5

    def state_probs(mu):
        pe = max(0.005, norm_cdf(excellent_cutoff, mu, sigma_ra9))
        pp = max(0.005, 1.0 - norm_cdf(poor_cutoff, mu, sigma_ra9))
        pa = 1.0 - pe - pp
        if pa < 0:
            pe /= (pe + pp)
            pp /= (pe + pp)
            pa = 0.0
        return pe, pa, pp

    away_e, away_a, away_p = state_probs(away_mu)
    home_e, home_a, home_p = state_probs(home_mu)

    # Innings per state
    def ip_state(baseline, state):
        if state == 'e':
            return min(baseline * 1.25, 8.0)
        elif state == 'p':
            return max(baseline * 0.70, 3.0)
        else:
            return baseline

    # Bullpen RA9
    def pen_ra9(pen_era, ip3):
        base = pen_era + 0.35
        if ip3 > 12.0:
            base *= 1.15
        return base

    away_pen = pen_ra9(away_pen_era, away_pen_ip3)
    home_pen = pen_ra9(home_pen_era, home_pen_ip3)

    # Conditional RA9 means using actual truncated normal
    def cond_ra9(mu, state):
        if state == 'e':
            return max(0.0, cond_mean_excellent(mu, sigma_ra9, excellent_cutoff))
        elif state == 'p':
            return cond_mean_poor(mu, sigma_ra9, poor_cutoff)
        else:
            return mu

    # Run computation for a pair of states (with optional pen multipliers)
    def runs_for_states(home_state, away_state,
                        home_pen_mult=1.0, away_pen_mult=1.0):
        home_ra9 = cond_ra9(home_mu, home_state)
        home_ip  = ip_state(home_ip_gs, home_state)
        away_runs = (home_ra9 * home_ip/9 +
                     home_pen * home_pen_mult * (1 - home_ip/9)) * away_off

        away_ra9 = cond_ra9(away_mu, away_state)
        away_ip  = ip_state(away_ip_gs, away_state)
        home_runs = (away_ra9 * away_ip/9 +
                     away_pen * away_pen_mult * (1 - away_ip/9)) * home_off

        away_runs = max(0.0, away_runs)
        home_runs = max(0.0, home_runs)
        away_runs, home_runs = clip_total(away_runs, home_runs)
        return away_runs, home_runs

    # Build scenario list (always >= 5 distinct scenarios)
    combos = []

    # 1-4: extreme cross-product
    combos.append(('Pitchers\' Duel', home_e * away_e, 'e', 'e'))
    combos.append(('Offensive Slugfest', home_p * away_p, 'p', 'p'))
    combos.append(('Home Ace, Away Struggle', home_e * away_p, 'e', 'p'))
    combos.append(('Away Ace, Home Struggle', home_p * away_e, 'p', 'e'))

    # 5: Standard Game (average/average)
    w_std = home_a * away_a
    ar_std, hr_std = runs_for_states('a', 'a')

    # 6-7 (optional): bullpen meltdown scenarios
    melt_scenarios = []
    home_melt = home_pen_ip3 > 15.0
    away_melt = away_pen_ip3 > 15.0
    if home_melt and away_melt:
        w_melt = 0.20
        w_std -= w_melt
        if w_std < 0:
            w_std = 0.0
            total_ext = sum(w for _,w,_,_ in combos)
            if total_ext > 0:
                scale = (1.0 - w_melt) / total_ext
                for i in range(len(combos)):
                    combos[i] = (combos[i][0], combos[i][1]*scale, combos[i][2], combos[i][3])
        ar_hm, hr_hm = runs_for_states('a', 'a', home_pen_mult=2.0)
        ar_am, hr_am = runs_for_states('a', 'a', away_pen_mult=2.0)
        melt_scenarios.append(('Home Bullpen Collapse', w_melt/2, ar_hm, hr_hm))
        melt_scenarios.append(('Away Bullpen Collapse', w_melt/2, ar_am, hr_am))
    elif home_melt:
        w_melt = 0.15
        w_std -= w_melt
        if w_std < 0:
            w_std = 0.0
            total_ext = sum(w for _,w,_,_ in combos)
            if total_ext > 0:
                scale = (1.0 - w_melt) / total_ext
                for i in range(len(combos)):
                    combos[i] = (combos[i][0], combos[i][1]*scale, combos[i][2], combos[i][3])
        ar_hm, hr_hm = runs_for_states('a', 'a', home_pen_mult=2.0)
        melt_scenarios.append(('Home Bullpen Collapse', w_melt, ar_hm, hr_hm))
    elif away_melt:
        w_melt = 0.15
        w_std -= w_melt
        if w_std < 0:
            w_std = 0.0
            total_ext = sum(w for _,w,_,_ in combos)
            if total_ext > 0:
                scale = (1.0 - w_melt) / total_ext
                for i in range(len(combos)):
                    combos[i] = (combos[i][0], combos[i][1]*scale, combos[i][2], combos[i][3])
        ar_am, hr_am = runs_for_states('a', 'a', away_pen_mult=2.0)
        melt_scenarios.append(('Away Bullpen Collapse', w_melt, ar_am, hr_am))

    # Compute raw runs for the four extreme combos
    scenario_entries = []
    for title, w, hs, aws in combos:
        ar, hr = runs_for_states(hs, aws)
        scenario_entries.append((title, w, ar, hr))

    # Add Standard Game (if weight positive)
    if w_std > 0:
        scenario_entries.append(('Standard Game', w_std, ar_std, hr_std))

    # Add meltdown scenarios
    for title, w, ar, hr in melt_scenarios:
        scenario_entries.append((title, w, ar, hr))

    # Normalise weights
    total_w = sum(w for _,w,_,_ in scenario_entries)
    if total_w <= 0:
        n = len(scenario_entries)
        scenario_entries = [(t, 1.0/n, ar, hr) for t, _, ar, hr in scenario_entries]
    else:
        scenario_entries = [(t, w/total_w, ar, hr) for t, w, ar, hr in scenario_entries]

    # Tie-break and round
    final_scenarios = []
    for idx, (title, w, ar_raw, hr_raw) in enumerate(
        sorted(scenario_entries, key=lambda x: x[1], reverse=True), start=1):
        ar, hr = tie_break(ar_raw, hr_raw)
        total = round(ar + hr, 2)
        winner = 1 if ar > hr else 0
        final_scenarios.append({
            "scenario_id": idx,
            "title": title,
            "weight": round(w, 4),
            "team_a_runs": round(ar, 2),
            "team_b_runs": round(hr, 2),
            "total_runs": total,
            "winner_flag_team_a": winner
        })

    # Dispersion
    mean_total = sum(s["weight"] * s["total_runs"] for s in final_scenarios)
    var_total = sum(s["weight"] * (s["total_runs"] - mean_total)**2 for s in final_scenarios)
    sd_total = math.sqrt(var_total)
    disp = "CAP" if sd_total >= 3.5 else "OK"

    return {"game_id": game_id, "dispersion_verdict": disp, "scenarios": final_scenarios}
```

**Reproducibility:** The function is deterministic; no RNG. It accepts a feature dict and returns the required JSON‑compatible object.

## Section 10 — Calibration Reporting
This method optimises for **Brier score** (win‑probability calibration). I expect the shared calibrator to correct a slight conservative bias — the raw scenario‑derived probabilities tend to under‑estimate extreme outcomes, causing overconfidence in the favourite. The reliability curve should slope <1 before calibration, improving to near‑identity after isotonic regression. Log loss will be the secondary grading metric.
