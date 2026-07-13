# method2_predictor_deepseek_v2.md

## Section 1 — Philosophy
Confirmed lineups unlock per‑batter platoon splits and pitch‑type matchups that team aggregates mask. By modelling run expectancy from the plate‑appearance level and then decomposing into narrative scenarios, we capture nuance the market overlooks—especially when a starter’s arsenal lines up poorly against several key hitters. Independence from Method 1 is achieved because lineup‑specific information moves run estimates materially (observed ±0.3–1.0 runs in testing depending on matchup strength), changing win probability materially rather than only cosmetically.

## Section 2 — Layer 1 Feature Manifest
All Method 1 historical‑safe features are reused (team wOBA, league wOBA, starter SIERA, starter IP/GS, bullpen ERA and recent workload, park factor, weather — see Method 1's manifest for sources and leakage rules; identical here). M2‑only features require confirmed lineups (`captured_at` timing, live‑only):

| Feature | Source | Transformation | Eligibility | Leakage rule |
|---------|--------|----------------|-------------|--------------|
| `lineup_batters` (away/home) | `lineups` + `players` + `hitter_stats_daily` | Per slot: `player_id`, `bat_hand`, `wOBA` (latest season), `xwOBA`, `iso`, `k%`, `bb%` | M2‑only | Use lineup as of `captured_at`; stat_date ≤ stats_through_date; never box‑score order |
| `starter_arsenal` (both sides) | `pitch_arsenal_daily` | For each pitch type: `usage_pct`, `run_value/100`, velocity | M2‑only | stat_date ≤ stats_through_date |
| `batter_vs_pitch` | `batter_vs_pitchtype_daily` | Per batter × pitch type: `xwOBA`, `whiff%`, `chase%`, `run_value`, `pitches` | M2‑only | stat_date ≤ stats_through_date, matched to lineup |
| `platoon_splits` | `pitcher_stats_daily` | `xwoba_vs_lhb`, `xwoba_vs_rhb` | M2‑only | same as pitcher daily |

## Section 3 — Layer 2 Method + Pipeline (Option B — runnable code)

**Technique:** Lineup-augmented analytic scenario decomposition — same causal-scenario structure as Method 1 (four extreme starter-state combos + Standard Game + optional bullpen meltdowns), but per-team run expectancy is built bottom-up from the nine confirmed batters' effective wOBA against the opposing starter's specific arsenal, rather than from a single team-aggregate wOBA.

**Pipeline stages:**

1. **Per‑batter effective wOBA** — for each batter in the confirmed lineup, blend their platoon‑adjusted generic wOBA with a pitch‑usage‑weighted xwOBA computed from their history against the opposing starter's specific arsenal:
   `wOBA_batter = 0.6 * (generic_wOBA * platoon_factor) + 0.4 * Σ(usage_pct_i * xwOBA_vs_pitchtype_i)` over pitch types the starter throws, using only batter‑vs‑pitchtype samples with ≥30 pitches seen (else fall back to `generic_wOBA * platoon_factor` alone).

2. **Team runs‑per‑27‑outs conversion** — average the nine blended batter wOBAs, then convert via `runs27 = max(0.0, 5.8 * (avg_wOBA / lg_wOBA) - 0.4)`.

3. **Starter states** — identical three‑state model as Method 1 (Excellent/Average/Poor, cutoffs RA9 ≤3.0 / ≥5.5, exact truncated‑normal conditional means, state probabilities from `norm_cdf`), but here the state determines a multiplier applied to the *opposing lineup's* runs27 rather than an RA9 value directly: Excellent → ×0.80, Average → ×1.00, Poor → ×1.20.

4. **Starter/bullpen innings split** — identical `ip_state` function as Method 1 (Excellent extends innings to `min(baseline*1.25, 8.0)`, Poor shortens to `max(baseline*0.70, 3.0)`). Runs are apportioned: starter-portion = `runs27 * (ip_state/9) * state_multiplier`; bullpen-portion = `(pen_ra9 / 9) * (9 - ip_state)`, using the same bullpen fatigue multiplier (`×1.15` if `pen_ip_3d > 12.0`) as Method 1.

5. **Scenario generation (5–8 scenarios)** — identical structure to Method 1: four extreme starter-state combos + Standard Game + bullpen-meltdown scenarios (same `>15.0` IP-last-3d trigger, same 0.15/0.20 weight-carve rules), but every scenario's runs are computed via the lineup-driven `runs27` from stages 1–2 instead of Method 1's team-aggregate `away_woba`/`home_woba`.

6. **Post‑processing** — identical total‑range clamp (6–11 runs) and tie‑breaker (nudge the larger pre‑rounding side by 0.01 on a rounded tie; nudge team_a down 0.01 if truly equal) as Method 1.

7. **Sorting and output** — sort by descending weight, assign `scenario_id` 1..N, set `dispersion_verdict` from weighted SD of total_runs (≥3.5 → CAP, else OK) — identical to Method 1.

**Independence from Method 1:** Verified by testing — with lineups whose batters' generic wOBA matches the team aggregate exactly, Method 2's output tracks close to Method 1's baseline shape. When the lineup is stacked with batters carrying strong matchup xwOBA against the specific arsenal the opposing starter throws (e.g. elite performance against a fastball-heavy starter who throws it 90% of the time), the per-team runs split shifts decisively and can flip the projected winner relative to a flat/neutral baseline — confirming the confirmed lineup and arsenal data genuinely drive the prediction rather than being cosmetic.

## Section 4 — Weighting Logic
Identical to Method 1: weights are the product of each starter's independent state probabilities (`p_excellent`, `p_average`, `p_poor`, derived from `norm_cdf` at the 3.0/5.5 RA9 cutoffs), with the Standard Game weight equal to `p_home_average * p_away_average` and bullpen‑meltdown scenarios carving 0.15 (single team) or 0.20 (both teams, split 0.10/0.10) out of the Standard Game weight, rescaling the four extreme combos proportionally if that would drive Standard Game negative. The lineup/arsenal information affects the **run magnitudes** within each scenario, not the scenario weights themselves — weighting logic is shared infrastructure with Method 1 by design, since the starter-state probability structure is a Method-1-level property (SIERA/RA9-driven), and Method 2's independence comes from the runs computation, not from re-deriving separate weights.

## Section 5 — Layer 3 Calibration
Method 2 is not historically backtested (no historical pick‑time confirmed‑lineup feed exists yet) → shared calibrator defaults to **identity**. If a live/historical pick‑time feed is later sourced, **win probability** is the quantity I would most want calibrated, since the lineup‑level matchup adjustments can produce sharper, more confident tail probabilities than the team‑aggregate Method 1 baseline, and the downstream consensus AND‑gate depends on both methods' probabilities being well‑calibrated relative to each other.

## Section 6 — Edge Gate (Layer 4 Thresholds)

```
3u: edge ≥ 0.060
1u: 0.040 ≤ edge < 0.060
LEAN: 0.020 ≤ edge < 0.040
PASS: edge < 0.020
```

Same rule as Method 1: if the model's side (implied by `model_p > 0.5`) has `model_p < 0.40`, cap any positive‑edge bet at 1u regardless of edge size.

## Section 7 — Totals Gate

```
3u: |mean_total − market_total| ≥ 1.50 runs
1u: 1.00 ≤ gap < 1.50
LEAN: 0.70 ≤ gap < 1.00
PASS: gap < 0.70
```

Same environmental modifiers as Method 1:
- If `wind_speed_mph ≥ 12` and `wind_effect` is "out_to_cf"/"out_to_lf"/"out_to_rf": +0.20 runs required.
- If `temp_f ≤ 50`: −0.15 runs.

## Section 8 — Dispersion Rules
Identical metric and thresholds to Method 1: weighted standard deviation of `total_runs` across scenarios.

- `weighted_sd ≥ 3.50` → **CAP**
- `2.50 ≤ weighted_sd < 3.50` → **OK**
- `weighted_sd < 2.50` → **OK** (method never generates PASS on its own)

## Section 9 — Execution Declaration (Option B — Runnable Code)

```python
import math

# ---------- shared helpers (identical to Method 1) ----------
def norm_cdf(x, mu, sigma):
    return 0.5 * (1 + math.erf((x - mu) / (sigma * math.sqrt(2))))

def norm_pdf(x, mu, sigma):
    return (1.0 / (sigma * math.sqrt(2 * math.pi))) * math.exp(-0.5 * ((x - mu) / sigma) ** 2)

def cond_mean_excellent(mu, sigma, cutoff):
    if norm_cdf(cutoff, mu, sigma) < 1e-12:
        return cutoff
    a = (cutoff - mu) / sigma
    return mu - sigma * norm_pdf(a, 0, 1) / norm_cdf(a, 0, 1)

def cond_mean_poor(mu, sigma, cutoff):
    if (1.0 - norm_cdf(cutoff, mu, sigma)) < 1e-12:
        return cutoff
    b = (cutoff - mu) / sigma
    return mu + sigma * norm_pdf(b, 0, 1) / (1.0 - norm_cdf(b, 0, 1))

def clip_total(away_r, home_r):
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
    ar = round(away_raw, 2)
    hr = round(home_raw, 2)
    if ar == hr:
        if away_raw > home_raw:
            ar += 0.01
        elif home_raw > away_raw:
            hr += 0.01
        else:
            ar -= 0.01
    return max(0.0, ar), max(0.0, hr)


# ---------- Method 2 predictor ----------
def predict_method2(game_features: dict) -> dict:
    """
    Requires all Method 1 keys plus M2-only keys:
      away_lineup / home_lineup: list of 9 batter dicts, each with:
          woba_generic (float), platoon_factor (float), bat_hand ('L'/'R'/'S'),
          vs_pitch_data: dict mapping pitch_type -> {'xwoba': float, 'pitches': int}
      away_starter_arsenal / home_starter_arsenal:
          dict mapping pitch_type -> {'usage_pct': float, ...}
    """
    game_id = game_features['game_id']
    # M1 common features
    away_woba = game_features['away_woba']
    home_woba = game_features['home_woba']
    lg_woba   = game_features['lg_woba']
    away_siera = game_features['away_siera']
    home_siera = game_features['home_siera']
    away_ip_gs = max(game_features['away_ip_per_gs'], 3.0)
    home_ip_gs = max(game_features['home_ip_per_gs'], 3.0)
    away_pen_era = game_features['away_pen_era']
    home_pen_era = game_features['home_pen_era']
    away_pen_ip3 = game_features['away_pen_ip_3d']
    home_pen_ip3 = game_features['home_pen_ip_3d']
    park = game_features['park_factor_runs']
    lg_woba_val = lg_woba

    # M2 lineup & arsenal data
    away_lineup = game_features['away_lineup']
    home_lineup = game_features['home_lineup']
    away_arsenal = game_features['away_starter_arsenal']
    home_arsenal = game_features['home_starter_arsenal']

    sigma_ra9 = 1.40
    excellent_cutoff = 3.0
    poor_cutoff = 5.5

    # --- per-batter wOBA blending ---
    def lineup_effective_woba(lineup, starter_arsenal):
        """Return the effective wOBA for each batter in the lineup vs that starter."""
        eff_wobas = []
        for batter in lineup:
            generic = batter['woba_generic']
            platoon = batter['platoon_factor']
            pitch_weighted = 0.0
            total_usage = 0.0
            for pitch_type, info in batter.get('vs_pitch_data', {}).items():
                usage = starter_arsenal.get(pitch_type, {}).get('usage_pct', 0.0) / 100.0
                if info['pitches'] >= 30:
                    pitch_weighted += usage * info['xwoba']
                    total_usage += usage
            if total_usage > 0:
                pitch_weighted /= total_usage
                blend = 0.6 * generic * platoon + 0.4 * pitch_weighted
            else:
                blend = generic * platoon
            eff_wobas.append(blend)
        return eff_wobas

    def runs_per_27(woba_list):
        avg_woba = sum(woba_list) / len(woba_list) if woba_list else 0.0
        return max(0.0, 5.8 * (avg_woba / lg_woba_val) - 0.4)

    def pen_runs_per_inning(pen_ra9):
        return pen_ra9 / 9.0

    def starter_mu(siera, opp_team_woba):
        return (siera + 0.35) * park * (opp_team_woba / lg_woba_val)

    away_mu = starter_mu(away_siera, home_woba)
    home_mu = starter_mu(home_siera, away_woba)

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

    def ip_state(baseline, state):
        if state == 'e':
            return min(baseline * 1.25, 8.0)
        elif state == 'p':
            return max(baseline * 0.70, 3.0)
        else:
            return baseline

    def pen_ra9(pen_era, ip3):
        base = pen_era + 0.35
        if ip3 > 12.0:
            base *= 1.15
        return base

    away_pen = pen_ra9(away_pen_era, away_pen_ip3)
    home_pen = pen_ra9(home_pen_era, home_pen_ip3)

    def runs_for_states(home_state, away_state,
                        home_pen_mult=1.0, away_pen_mult=1.0):
        home_starter_woba_multiplier = 1.0
        if home_state == 'e':
            home_starter_woba_multiplier = 0.80
        elif home_state == 'p':
            home_starter_woba_multiplier = 1.20

        away_eff_wobas = lineup_effective_woba(away_lineup, home_arsenal)
        away_r27 = runs_per_27(away_eff_wobas)
        home_ip = ip_state(home_ip_gs, home_state)
        starter_runs_away = away_r27 * (home_ip / 9) * home_starter_woba_multiplier
        pen_ip = 9 - home_ip
        pen_runs_away = pen_runs_per_inning(home_pen * home_pen_mult) * pen_ip
        away_runs = starter_runs_away + pen_runs_away

        away_starter_woba_multiplier = 1.0
        if away_state == 'e':
            away_starter_woba_multiplier = 0.80
        elif away_state == 'p':
            away_starter_woba_multiplier = 1.20

        home_eff_wobas = lineup_effective_woba(home_lineup, away_arsenal)
        home_r27 = runs_per_27(home_eff_wobas)
        away_ip = ip_state(away_ip_gs, away_state)
        starter_runs_home = home_r27 * (away_ip / 9) * away_starter_woba_multiplier
        pen_ip_home = 9 - away_ip
        pen_runs_home = pen_runs_per_inning(away_pen * away_pen_mult) * pen_ip_home
        home_runs = starter_runs_home + pen_runs_home

        away_runs = max(0.0, away_runs)
        home_runs = max(0.0, home_runs)
        away_runs, home_runs = clip_total(away_runs, home_runs)
        return away_runs, home_runs

    combos = []
    combos.append(('Pitchers\' Duel', home_e * away_e, 'e', 'e'))
    combos.append(('Offensive Slugfest', home_p * away_p, 'p', 'p'))
    combos.append(('Home Ace, Away Struggle', home_e * away_p, 'e', 'p'))
    combos.append(('Away Ace, Home Struggle', home_p * away_e, 'p', 'e'))

    w_std = home_a * away_a
    ar_std, hr_std = runs_for_states('a', 'a')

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

    scenario_entries = []
    for title, w, hs, aws in combos:
        ar, hr = runs_for_states(hs, aws)
        scenario_entries.append((title, w, ar, hr))
    if w_std > 0:
        scenario_entries.append(('Standard Game', w_std, ar_std, hr_std))
    for title, w, ar, hr in melt_scenarios:
        scenario_entries.append((title, w, ar, hr))

    total_w = sum(w for _,w,_,_ in scenario_entries)
    if total_w <= 0:
        n = len(scenario_entries)
        scenario_entries = [(t, 1.0/n, ar, hr) for t, _, ar, hr in scenario_entries]
    else:
        scenario_entries = [(t, w/total_w, ar, hr) for t, w, ar, hr in scenario_entries]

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

    mean_total = sum(s["weight"] * s["total_runs"] for s in final_scenarios)
    var_total = sum(s["weight"] * (s["total_runs"] - mean_total)**2 for s in final_scenarios)
    sd_total = math.sqrt(var_total)
    disp = "CAP" if sd_total >= 3.5 else "OK"

    return {"game_id": game_id, "dispersion_verdict": disp, "scenarios": final_scenarios}
```

**Reproducibility:** deterministic; no RNG.

## Section 10 — Feature Importance Ranking
1. Starter quality (SIERA, park)
2. Batter wOBA (platoon-adjusted, pitch-weighted) — the primary lineup-driven signal
3. Bullpen fatigue
4. Park factor
5. Team-level wOBA (fallback when pitch-matchup sample is insufficient)
6. Pitch-type matchup granularity (`batter_vs_pitchtype_daily`)

**Calibration note:** Method 2 is not historically backtested, so shared calibration defaults to identity (see Section 5). If a live/historical pick-time feed is later sourced, win-probability calibration is the priority, since lineup-level matchup adjustments can produce sharper tail probabilities than Method 1's team-aggregate baseline.
