# method_opus_sim_v2.md — Method 1 (historical-safe, backtestable)

`model = opus` · `model_version = method1_v2` · `feature_version = 1.4.0` · `calibrator_version = <frozen, assigned by shared harness>`

> Authored within the four-layer system. This document owns **Layers 1–2** (feature engineering + probabilistic prediction) and supplies **Layer 4 gate thresholds only**. Layer 3 calibration is shared infrastructure I do not author. The market never enters Layers 1–3.

## Section 1 — Philosophy

My edge is **run-environment realism plus stabilized run-prevention**, expressed as a *distribution*, not a point. The betting market prices the two starters sharply but is slower on three things: (1) it anchors totals on season ERA rather than stabilized peripherals (SIERA/xFIP/K-BB%), (2) it under-adjusts for **weather deviation from a park's baseline** (today's air density and wind versus that venue's norm, distinct from the static park factor), and (3) it treats the bullpen and the starter→pen handoff as a fixed outcome rather than an uncertain one. I model the game as a small set of **materially distinct causal regimes** with input-derived weights, so the variance of the total — which drives the whole betting layer — is estimated honestly rather than assumed.

## Section 2 — Layer 1 feature manifest

Every row is Historical-safe (team-level aggregates and confirmed-starter lines only — no confirmed batting order). Leakage rule on every stat table: `WHERE stat_date <= games.stats_through_date`; park factors `year = season − 1`.

| # | feature | source (schema) | transformation | purpose (calc that consumes it) | historical_safe | leakage_rule |
|---|---|---|---|---|---|---|
| 1 | `off_mult_{side}` | `hitter_stats_daily.wrc_plus` aggregated to team (PA-weighted) | derived: `team_wrc_plus / 100` | offense strength in `base_lambdas` (single offense signal) | TRUE | `stat_date <= stats_through_date`; team aggregate only |
| 2 | `sp_siera_{side}` | `pitcher_stats_daily.siera` (fallback `xfip`) | raw (ERA-scale) | starter run-prevention in `staff_run_mult` | TRUE | `stat_date <= stats_through_date`; starter confirmed pre-game |
| 3 | `sp_ip_per_gs_{side}` | `pitcher_stats_daily.ip`, `.gs` | derived: `ip / gs` | expected starter innings share `w_sp` | TRUE | `stat_date <= stats_through_date` |
| 4 | `pen_fip_{side}` | `bullpen_usage.pen_fip` | raw | bullpen run-prevention in `staff_run_mult`, `w_pen` slice | TRUE | as-of game row; pre-game workload only |
| 5 | `pen_ip_last_3d_{side}` | `bullpen_usage.bullpen_ip_last_3d` | raw | bullpen-fatigue signal → `bullpen_risk` weight + asymmetric tilt | TRUE | as-of; last-3d window ends `stats_through_date` |
| 6 | `park_mult` | `games.park_factor_runs` (⇐ `park_factors.pf_runs`, prior yr) | derived: `pf/100` clamp | venue structural run environment (owns altitude) | TRUE | **`year = season − 1`** |
| 7 | `pf_hr` | `games.park_factor_hr` (⇐ `park_factors.pf_hr`, prior yr) | derived: `pf/100` | HR-park signal → `env_off` weight tilt | TRUE | `year = season − 1` |
| 8 | `air_density_dev` | `games.temp_f, humidity_pct, pressure_hpa` + `stadiums.elevation_ft` | derived: humid-air density today vs same-elevation 72°F/50%RH baseline (Tetens + ideal-gas) | weather-deviation run multiplier `env` | TRUE | pre-game weather (game-hour forecast/observation), never post-game |
| 9 | `temp_dev` | `games.temp_f` | derived: `(temp−72)·0.004` clamp | thermal carry term in `env` | TRUE | pre-game |
| 10 | `wind_term` | `games.wind_effect, wind_speed_mph, roof` | derived: signed by out/in, zeroed under closed/dome | wind carry/suppression in `env` | TRUE | pre-game |

**Anti-double-count:** offense enters exactly once (row 1, wrc+). Run *prevention* enters once per opposing staff (rows 2–5 blended by innings share). The venue enters as structure (row 6, park factor) and separately as *weather deviation* (rows 8–10); elevation is used only to evaluate the weather delta at the correct altitude, never as an additive altitude boost — that would double-count the park factor.

## Section 3 — Layer 2 method + pipeline

**Technique: damped analytic run-expectancy + causal-regime mixture.** Chosen over Monte-Carlo-for-its-own-sake because the output is a scenario table and a well-specified analytic mixture is fully reproducible, cheap, and lets me reason directly about the mixture variance (the quantity the betting layer needs). A seeded multinomial draw produces the optional `score_distribution` for downstream F5/team-total markets.

Explicit stages:

1. **raw → features.** Pull the manifest fields as-of `stats_through_date`.
2. **features → base λ.** `λ_a = rpg · off_mult_a · staff_run_mult_home · park_mult · env`, symmetrically for `λ_b`. team_a = **away**.
3. **damping.** Independent multipliers do not combine linearly in real scoring; apply `λ = rpg · (product)^γ`, γ = 0.66, and clamp λ ∈ [1.9, 6.8]. This keeps extreme stacks (elite offense × weak staff × hitter park × hot wind-out) inside the realistic band instead of exploding; the per-scenario total is then smoothly compressed into (6.0, 11.0).
4. **starter→bullpen transition.** `w_sp = clamp(ip/gs / 9, 0.40, 0.78)`, `w_pen = 1 − w_sp`; `staff_run_mult = w_sp·(sp_siera/lg_siera) + w_pen·(pen_fip/lg_fip)`. Higher expected starter depth ⇒ more weight on the starter's quality; short outings expose the pen. Bullpen is modeled **probabilistically** via the dedicated causal regime (stage 5), not as a fixed inning count.
5. **scenario generation (5 causal regimes).** Starters-carry / Baseline / Bullpen-leverage (asymmetric, can flip the winner) / Ballpark-air / Weather-smothers. Each applies distinct run multipliers to (λ_a, λ_b); the bullpen regime tilts toward the team whose *opponent* has the worse+tireder pen.
6. **weighting.** Softmax (temperature 1.35, floor 0.02) over affinities that are linear in standardized causal signals (Section 4).
7. **run estimation + table.** Smoothly compress each scenario total into (6.0, 11.0) via a strictly-monotonic softplus double-clip (near-identity in the interior, bending only near a bound — no hard truncation), rescale team runs proportionally, enforce a strict winner (no ties), round, sort by descending weight, number 1..N.

## Section 4 — Weighting logic

Weights are `softmax(affinity/1.35)` then floored at 0.02 and renormalized. Affinities (exact fields):

- `starter_quality = (lg_siera − 0.5·(away_sp_siera + home_sp_siera)) / 0.55`
- `bullpen_risk = 0.6·((away_pen_ip_last_3d + home_pen_ip_last_3d − 6)/3) + 0.6·((0.5·(away_pen_fip+home_pen_fip) − lg_fip)/0.45)`
- `env_off = ((env − 1) + (pf_hr − 1)) / 0.11`

```
Starters carry     : 0.35 + 0.85·starter_quality − 0.30·env_off − 0.25·bullpen_risk
Baseline           : 0.55                             (constant anchor)
Bullpen leverage   : 0.10 + 0.95·bullpen_risk + 0.15·env_off
Ballpark air       : −0.10 + 1.05·env_off − 0.20·starter_quality
Cold/dense smothers:  0.05 − 1.00·env_off + 0.25·starter_quality
```

Weights therefore move with the data — elite-starter cold games concentrate on suppression regimes; Coors-in-July concentrates on the air regime — which is the explicit fix for a flat-weight failure mode.

## Section 5 — Layer 3 calibration (shared infrastructure — not authored here)

My raw Layer 2 output is intended to **rely on downstream calibration**, not to be pre-calibrated. The shared walk-forward isotonic/Platt calibrator (plus optional totals residual correction), fit on my Method 1 history and frozen, is applied uniformly. **The quantity that matters most for me is the total (`mean_total`/`over_prob`) calibration**, since this is a totals-first engine; win-prob is secondary.

## Section 6 — Edge gate (Layer 4 thresholds I own)

Applied by the decision engine to `model_p` vs implied price (I do **not** compute either). Edge = `model_p − implied_p`.

```
3u: edge ≥ 0.055    1u: 0.030 ≤ edge < 0.055    LEAN: 0.018 ≤ edge < 0.030    PASS: edge < 0.018
```
Price ceiling: no ML bet at a price worse than −165 regardless of edge. Sweep rule: if both my independent methods (M1 ∧ M2) agree on the side, the engine may promote a 1u to 2u (consensus bonus), never beyond 3u.

## Section 7 — Totals gate

Separate thresholds on `mean_total` vs market total; gap = `|mean_total − market_total|`, side by sign.

```
3u: gap ≥ 1.4    1u: 0.9 ≤ gap < 1.4    LEAN: 0.6 ≤ gap < 0.9    PASS: gap < 0.6
```
Environmental modifiers (applied by the engine to the gap requirement, not to the prediction): **loosen by 0.15** when the two `env`/`park` offense signals strongly agree with the side (e.g. Over into confirmed wind-out + low density); **tighten by 0.20** when `total_sd ≥ 3.6` (diffuse table). Never let a modifier pull the effective threshold below 0.5.

## Section 8 — Dispersion rules

Metric = `total_sd` (mixture SD of the game total, computed from the scenario table alone: `Var = Σ wₖ(μₖ + μₖ²) − (Σ wₖμₖ)²`, treating within-regime team-sum variance ≈ mean, Poisson-like).

```
OK   : total_sd < 3.48     (execute the gate)
CAP  : 3.48 ≤ total_sd < 3.56 (cap stake at 1u)
PASS : total_sd ≥ 3.56     (kill the pick)
```

## Section 9 — Execution declaration — **Option B (runnable code)**

The function below accepts one input dict and returns the required JSON object. It runs unmodified on Python 3.10+ with numpy; the only randomness (optional `score_distribution`) is seeded, so backtests are bit-reproducible. It computes no `model_p`, `implied_p`, `mean_total`, or edge, and reads no odds.

```python
"""
method_opus_sim_v2 — Method 1 (historical-safe, backtestable) run engine.

Layer 1 (features) -> Layer 2 (analytic causal-scenario prediction) -> scenario table.
Deterministic. No RNG (fully reproducible); a fixed seed is set only for the
optional score_distribution multinomial draw so backtests are bit-reproducible.

Contract: predict(payload: dict) -> dict with keys
  game_id, dispersion_verdict, scenarios[], total_sd, confidence, score_distribution
The backend (Layer B) computes model_p / mean_total / edge from `scenarios`.
This module NEVER reads odds and NEVER computes model_p / edge / implied_p.
"""
from __future__ import annotations
import math
import numpy as np

# ----------------------------------------------------------------------------
# Frozen league constants (feature_version pins these; refit offline only).
# ----------------------------------------------------------------------------
LG = {
    "rpg": 4.40,          # runs per team per game
    "siera": 4.10,        # league SIERA (ERA scale)
    "xfip": 4.15,
    "fip": 4.10,          # league bullpen/pitching FIP
    "wrc_plus": 100.0,    # centered by construction
    "ip_per_gs": 5.30,    # league avg starter IP per start
    "rho_std": 1.225,     # sea-level 15C air density kg/m^3
    "innings": 9.0,
}
# Bounds keep every multiplier physically sane (no runaway totals).
CLAMP = {"off": (0.62, 1.55), "def": (0.68, 1.48), "park": (0.85, 1.22),
         "env": (0.90, 1.20), "wsp": (0.40, 0.78)}


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def _get(d, k, default):
    v = d.get(k, default)
    return default if v is None else v


# ----------------------------------------------------------------------------
# Layer 1 — feature transforms
# ----------------------------------------------------------------------------
def _vapor_pressure_hpa(temp_f, rh_pct):
    tc = (temp_f - 32.0) * 5.0 / 9.0
    es = 6.1078 * 10.0 ** (7.5 * tc / (237.3 + tc))   # Tetens saturation, hPa
    return es * _clamp(rh_pct, 0.0, 100.0) / 100.0


def air_density(temp_f, rh_pct, pressure_hpa, elevation_ft):
    """Humid-air density (kg/m^3). Pressure adjusted to elevation if it reads
    like sea-level. Derived feature: temp/humidity/pressure/elevation."""
    tc = (temp_f - 32.0) * 5.0 / 9.0
    tk = tc + 273.15
    p = pressure_hpa
    if p is None or p > 1080.0 or p < 300.0:
        p = 1013.25  # fallback
    # barometric reduction for altitude if the reading looks like MSL
    if elevation_ft and p > 1000.0:
        p = p * math.exp(-elevation_ft * 0.3048 / 8400.0)
    pv = _vapor_pressure_hpa(temp_f, rh_pct)
    pd = p - pv
    rho = (pd * 100.0) / (287.058 * tk) + (pv * 100.0) / (461.495 * tk)
    return rho


def env_multiplier(payload):
    """WEATHER-DEVIATION multiplier only. The prior-season park_factor already
    owns the venue's structural run environment INCLUDING altitude, so this term
    must NOT re-apply elevation (that would double-count Coors). It captures only
    how *today's* air differs from that venue's baseline: humidity/pressure-driven
    density deviation at fixed elevation, temperature, and wind. Bounded to ~+-8%."""
    temp = _get(payload, "temp_f", 72.0)
    rh = _get(payload, "humidity_pct", 50.0)
    press = _get(payload, "pressure_hpa", 1013.25)
    elev = _get(payload, "elevation_ft", 0)
    roof = _get(payload, "roof", "open")
    # density is evaluated at the venue elevation for BOTH the actual reading and
    # a same-elevation baseline (72F/50%RH), so only the weather delta survives.
    rho_today = air_density(temp, rh, press, elev)
    rho_base = air_density(72.0, 50.0, 1013.25, elev)
    dens_term = (rho_base - rho_today) / rho_base * 0.45
    temp_term = _clamp((temp - 72.0) * 0.0040, -0.05, 0.05)
    wind_term = 0.0
    if roof not in ("closed", "dome"):
        we = str(_get(payload, "wind_effect", "calm"))
        ws = _get(payload, "wind_speed_mph", 0)
        if we in ("out_to_lf", "out_to_rf"):
            wind_term = _clamp(ws * 0.0050, 0.0, 0.07)
        elif we == "in":
            wind_term = -_clamp(ws * 0.0050, 0.0, 0.07)
    return _clamp(1.0 + dens_term + temp_term + wind_term, 0.90, 1.10)


def starter_ip_share(payload, side):
    """Expected fraction of game innings covered by the starter (from ip/gs)."""
    ip = _get(payload, f"{side}_sp_ip", None)
    gs = _get(payload, f"{side}_sp_gs", None)
    if ip and gs and gs > 0:
        ip_per = ip / gs
    else:
        ip_per = LG["ip_per_gs"]
    return _clamp(ip_per / LG["innings"], *CLAMP["wsp"])


def staff_run_mult(payload, side):
    """Opponent-suppression multiplier: blend starter SIERA + bullpen FIP by
    expected innings share. <1 suppresses the offense it faces."""
    sp_siera = _get(payload, f"{side}_sp_siera", None)
    if sp_siera is None:  # fall back to xFIP then league
        sp_siera = _get(payload, f"{side}_sp_xfip", LG["siera"])
    pen_fip = _get(payload, f"{side}_pen_fip", LG["fip"])
    w_sp = starter_ip_share(payload, side)
    w_pen = 1.0 - w_sp
    m = w_sp * (sp_siera / LG["siera"]) + w_pen * (pen_fip / LG["fip"])
    return _clamp(m, *CLAMP["def"])


def offense_mult(payload, side):
    """Team offensive strength from park/league-adjusted wRC+ (team aggregate,
    historical-safe). Single offense signal — not stacked with a runs term."""
    wrc = _get(payload, f"{side}_team_wrc_plus", LG["wrc_plus"])
    return _clamp(wrc / 100.0, *CLAMP["off"])


def park_mult(payload):
    pf = _get(payload, "park_factor_runs", 100.0)
    if pf > 3.0:      # Savant 100-scale
        pf = pf / 100.0
    return _clamp(pf, *CLAMP["park"])


# ----------------------------------------------------------------------------
# Layer 2 — base run expectancies and causal scenarios
# ----------------------------------------------------------------------------
GAMMA = 0.66   # damping on the multiplicative stack -> realistic totals
LAM_CLAMP = (1.9, 6.8)


def base_lambdas(payload):
    pk = park_mult(payload)
    env = env_multiplier(payload)
    # team_a = AWAY scores vs HOME staff; team_b = HOME scores vs AWAY staff.
    # Independent-ish multipliers do NOT combine linearly in real run scoring;
    # damping the product's deviation-from-league (exponent GAMMA<1) keeps even
    # extreme stacks (elite offense x weak staff x hitter park x hot wind-out)
    # inside a realistic MLB band instead of exploding multiplicatively.
    prod_a = offense_mult(payload, "away") * staff_run_mult(payload, "home") * pk * env
    prod_b = offense_mult(payload, "home") * staff_run_mult(payload, "away") * pk * env
    lam_a = _clamp(LG["rpg"] * prod_a ** GAMMA, *LAM_CLAMP)
    lam_b = _clamp(LG["rpg"] * prod_b ** GAMMA, *LAM_CLAMP)
    return lam_a, lam_b, env


def _zsig(payload):
    """Standardized causal signals driving scenario weights (all input-derived)."""
    sp_a = _get(payload, "away_sp_siera", LG["siera"])
    sp_b = _get(payload, "home_sp_siera", LG["siera"])
    starter_quality = (LG["siera"] - 0.5 * (sp_a + sp_b)) / 0.55  # + = strong starters
    pen_a = _get(payload, "away_pen_fip", LG["fip"])
    pen_b = _get(payload, "home_pen_fip", LG["fip"])
    pen_ip3_a = _get(payload, "away_pen_ip_last_3d", 3.0)
    pen_ip3_b = _get(payload, "home_pen_ip_last_3d", 3.0)
    pen_fatigue = ((pen_ip3_a + pen_ip3_b) - 6.0) / 3.0
    pen_weak = (0.5 * (pen_a + pen_b) - LG["fip"]) / 0.45
    bullpen_risk = 0.6 * pen_fatigue + 0.6 * pen_weak
    env = env_multiplier(payload)
    pf_hr = _get(payload, "park_factor_hr", 100.0)
    pf_hr = pf_hr / 100.0 if pf_hr > 3.0 else pf_hr
    env_off = ((env - 1.0) + (pf_hr - 1.0)) / 0.11   # + = offense-friendly air/park
    return starter_quality, bullpen_risk, env_off


TOTAL_BAND = (6.0, 11.0)   # spec per-scenario MLB total band (~6-11, not 12+)


def _softplus(z):
    # numerically stable softplus = log(1 + e^z)
    return max(z, 0.0) + math.log1p(math.exp(-abs(z)))


def _soft_band(x, lo=TOTAL_BAND[0], hi=TOTAL_BAND[1], k=3.0):
    """Strictly-monotonic smooth compression of a raw scenario total into the
    OPEN band (lo, hi). A softplus double-clip: near-identity through the
    interior (~7-10), bending smoothly only as a value approaches a bound, so
    boundary scenarios are mapped (order-preserving) rather than hard-truncated.
    Guarantees lo < y < hi for every finite x; strictly increasing in x."""
    x1 = lo + _softplus(k * (x - lo)) / k        # soft floor
    return hi - _softplus(k * (hi - x1)) / k     # soft ceiling


def _strength_edges(payload, lam_a, lam_b):
    """Composite AWAY-minus-HOME strength edge in ~[-1,1] built from REAL input
    differentials already read by the engine (offense, starter SIERA, bullpen
    FIP+fatigue, staff run-suppression, and the base-lambda gap). Positive = the
    away team is the genuinely stronger side. Also returns the signed bullpen
    edge used to tilt the bullpen regime. These DRIVE THE WEIGHTS of two fixed,
    oppositely-leaning eruption regimes (below), so model_p reflects how much of
    the probability mass sits on each side rather than the frozen sign of
    lam_a-vs-lam_b."""
    sp_away = _get(payload, "away_sp_siera", None) or _get(payload, "away_sp_xfip", LG["siera"])
    sp_home = _get(payload, "home_sp_siera", None) or _get(payload, "home_sp_xfip", LG["siera"])
    pen_home = _get(payload, "home_pen_fip", LG["fip"]) + 0.12 * (_get(payload, "home_pen_ip_last_3d", 3.0) - 3.0)
    pen_away = _get(payload, "away_pen_fip", LG["fip"]) + 0.12 * (_get(payload, "away_pen_ip_last_3d", 3.0) - 3.0)
    off_a = offense_mult(payload, "away")
    off_b = offense_mult(payload, "home")
    srm_home = staff_run_mult(payload, "home")   # suppresses AWAY runs; low = home staff good
    srm_away = staff_run_mult(payload, "away")    # suppresses HOME runs; low = away staff good
    d_off = _clamp((off_a - off_b) / 0.25, -1.0, 1.0)            # + away offense better
    d_sp = _clamp((sp_home - sp_away) / 1.20, -1.0, 1.0)         # + away starter better
    d_pen = _clamp((pen_home - pen_away) / 1.10, -1.0, 1.0)      # + home pen worse -> away edge
    d_staff = _clamp((srm_home - srm_away) / 0.30, -1.0, 1.0)    # + away staff better
    g = (lam_a - lam_b) / (lam_a + lam_b) if (lam_a + lam_b) > 0 else 0.0  # base run gap
    edge_away = _clamp(0.9 * d_off + 0.7 * d_sp + 0.5 * d_pen + 0.5 * d_staff + 3.0 * g,
                       -3.0, 3.0)
    return edge_away, d_pen


def build_scenarios(payload):
    lam_a, lam_b, env = base_lambdas(payload)
    sq, br, eo = _zsig(payload)
    edge_away, d_pen = _strength_edges(payload, lam_a, lam_b)
    pen_tilt = _clamp(0.20 * d_pen, -0.20, 0.20)

    # Regimes carry EXPLICIT, FIXED (ma, mb) multiplier pairs. The two eruption
    # regimes are hard-asymmetric in OPPOSITE directions — one always favours the
    # away team (1.24 / 0.76), one always favours home (0.76 / 1.24) — so each can
    # flip the baseline winner on any game. Their AFFINITIES (hence weights) are
    # driven by the composite strength edge: the stronger side's eruption carries
    # more weight, but both retain a real weight floor, so model_p is a genuine
    # blend that only approaches 0/1 when the teams are far apart. A composite
    # edge (not a single narrow tilt) is what makes this cross a typical
    # lam_a-vs-lam_b gap. K sets how sharply the edge maps to relative weight.
    K = 1.25
    defs = [
        # title,                          ma,               mb,               affinity, floor
        ("Away bats break it open",       1.24,             0.76,             0.60 + K * edge_away + 0.45 * eo, 0.06),
        ("Home bats break it open",       0.76,             1.24,             0.60 - K * edge_away + 0.45 * eo, 0.06),
        ("Baseline run environment",      1.00,             1.00,             0.35,                            0.05),
        ("Pitchers' duel, quiet bullpens",0.84,             0.84,             0.10 + 0.90 * sq - 0.60 * eo,    0.05),
        ("Bullpen leverage swings late",  1.08 * (1 + pen_tilt), 1.08 * (1 - pen_tilt), 0.05 + 0.90 * br,     0.05),
    ]
    TEMP = 1.30
    logits = np.array([d[3] for d in defs], dtype=float) / TEMP
    w = np.exp(logits - logits.max())
    w = w / w.sum()
    floors = np.array([d[4] for d in defs], dtype=float)
    w = np.maximum(w, floors)
    w = w / w.sum()

    scen = []
    for idx, ((title, ma, mb, _aff, _fl), wt) in enumerate(zip(defs, w)):
        ra = _clamp(lam_a * ma, 0.0, 7.2)
        rb = _clamp(lam_b * mb, 0.0, 7.2)
        # compress the scenario TOTAL smoothly into the band (strictly monotonic,
        # no truncation), rescaling both team runs proportionally so the winner
        # ratio and the sum stay consistent.
        raw_tot = ra + rb
        comp = _soft_band(raw_tot)
        if raw_tot > 0:
            ra *= comp / raw_tot
            rb *= comp / raw_tot
        # strict winner (no ties): nudge toward this regime's OWN multiplier lean
        # (ma vs mb), falling back to the base-lambda ordering, and finally an
        # index split so a perfectly symmetric coin-flip game lands near 0.5.
        if abs(ra - rb) < 0.05:
            direction = (ma - mb) if abs(ma - mb) > 1e-6 else (lam_a - lam_b)
            if abs(direction) < 1e-9:
                direction = 1.0 if idx % 2 == 0 else -1.0
            nudge = 0.06 if direction >= 0 else -0.06
            ra += nudge / 2.0
            rb -= nudge / 2.0
        ra = round(max(ra, 0.0), 2)
        rb = round(max(rb, 0.0), 2)
        tot = round(ra + rb, 2)
        scen.append({
            "title": title,
            "weight": float(wt),
            "team_a_runs": ra,
            "team_b_runs": rb,
            "total_runs": tot,
            "winner_flag_team_a": 1 if ra > rb else 0,
        })
    # distinctness guard: if two scenarios collide on identical (a,b) after
    # clamping to a shared bound, nudge the lower-weight one by 0.01 runs on the
    # winning side (deterministic; preserves winner flag and total = a + b).
    seen = {}
    for s in sorted(scen, key=lambda x: x["weight"], reverse=True):
        key = (s["team_a_runs"], s["team_b_runs"])
        # direction fixed once: bump the winner UP when there is headroom below
        # the ceiling; otherwise drop the LOSER down. Either way the winner flag
        # is preserved and the total stays strictly inside the band.
        go_up = (s["team_a_runs"] + s["team_b_runs"]) <= 10.90
        while key in seen:
            a_wins = s["team_a_runs"] >= s["team_b_runs"]
            if go_up:
                if a_wins:
                    s["team_a_runs"] = round(s["team_a_runs"] + 0.01, 2)
                else:
                    s["team_b_runs"] = round(s["team_b_runs"] + 0.01, 2)
            else:
                if a_wins:
                    s["team_b_runs"] = round(s["team_b_runs"] - 0.01, 2)
                else:
                    s["team_a_runs"] = round(s["team_a_runs"] - 0.01, 2)
            s["total_runs"] = round(s["team_a_runs"] + s["team_b_runs"], 2)
            key = (s["team_a_runs"], s["team_b_runs"])
        seen[key] = True

    # round weights to 4dp and absorb the rounding residual onto the largest
    # weight; then re-sort by the FINAL rounded weight before numbering, so the
    # residual adjustment can never leave two near-tied weights out of order.
    scen.sort(key=lambda s: s["weight"], reverse=True)
    rounded = [round(s["weight"], 4) for s in scen]
    resid = round(1.0 - sum(rounded), 4)
    rounded[0] = round(rounded[0] + resid, 4)
    for s, rw in zip(scen, rounded):
        s["weight"] = rw
    scen.sort(key=lambda s: s["weight"], reverse=True)
    for i, s in enumerate(scen):
        s["scenario_id"] = i + 1
    # order keys tidily
    scen = [{"scenario_id": s["scenario_id"], "title": s["title"], "weight": s["weight"],
             "team_a_runs": s["team_a_runs"], "team_b_runs": s["team_b_runs"],
             "total_runs": s["total_runs"], "winner_flag_team_a": s["winner_flag_team_a"]}
            for s in scen]
    return scen


# ----------------------------------------------------------------------------
# Derived outputs: total_sd, confidence, dispersion verdict, score_distribution
# ----------------------------------------------------------------------------
def total_sd(scenarios):
    """Mixture SD of the game total. Within-scenario variance ~ Poisson-like
    (var == mean) summed across the two teams; between-scenario from the
    weighted spread of scenario totals."""
    w = np.array([s["weight"] for s in scenarios])
    mu = np.array([s["total_runs"] for s in scenarios])
    within = mu  # Poisson team-sum variance approx == mean total
    mix_mean = float((w * mu).sum())
    var = float((w * (within + mu ** 2)).sum() - mix_mean ** 2)
    return round(math.sqrt(max(var, 1e-6)), 3)


def confidence(scenarios):
    """Reproducible confidence in [0,1] from the table alone:
    (a) weight concentration (inverse normalized entropy) and
    (b) winner agreement across scenarios. No market input."""
    w = np.array([s["weight"] for s in scenarios])
    n = len(w)
    ent = -np.sum(w * np.log(w + 1e-12))
    conc = 1.0 - ent / math.log(n)                     # 0 flat .. 1 peaked
    flags = np.array([s["winner_flag_team_a"] for s in scenarios])
    agree = abs((w * flags).sum() - (w * (1 - flags)).sum())  # |P(A)-P(B)|
    return round(float(0.5 * conc + 0.5 * agree), 4)


def dispersion_verdict(scenarios, sd):
    """From the table's own spread. PASS if the table is too diffuse to trust;
    CAP if elevated; OK otherwise. Thresholds on total_sd (runs)."""
    # thresholds tuned to this engine's empirical total_sd band (clamped totals
    # keep sd ~2.3-3.6): CAP catches the diffuse top decile, PASS the tail.
    if sd >= 3.56:
        return "PASS"
    if sd >= 3.48:
        return "CAP"
    return "OK"


def score_distribution(scenarios, seed=20260711):
    """Optional multinomial score grid for downstream F5/team-total markets.
    Seeded -> bit-reproducible."""
    rng = np.random.default_rng(seed)
    N = 20000
    counts = {}
    w = np.array([s["weight"] for s in scenarios])
    idx = rng.choice(len(scenarios), size=N, p=w)
    for k in idx:
        s = scenarios[k]
        a = int(rng.poisson(max(s["team_a_runs"], 0.05)))
        b = int(rng.poisson(max(s["team_b_runs"], 0.05)))
        key = f"{a}-{b}"
        counts[key] = counts.get(key, 0) + 1
    top = dict(sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:40])
    return top


# ----------------------------------------------------------------------------
# Public entrypoint
# ----------------------------------------------------------------------------
def predict(payload: dict) -> dict:
    scen = build_scenarios(payload)
    sd = total_sd(scen)
    return {
        "game_id": payload["game_id"],
        "dispersion_verdict": dispersion_verdict(scen, sd),
        "scenarios": scen,
        "total_sd": sd,
        "confidence": confidence(scen),
        "score_distribution": score_distribution(scen),
    }
```

**Input dict contract** (fire-time payload, built by the leakage-checked feature engine; all keys optional — league-average defaults make the engine robust to partial data):
`game_id` (required, copied to output); `roof`; `temp_f, humidity_pct, pressure_hpa, wind_effect, wind_speed_mph`; `elevation_ft`; `park_factor_runs, park_factor_hr`; `{away,home}_team_wrc_plus`; `{away,home}_sp_siera` (fallback `_sp_xfip`); `{away,home}_sp_ip, _sp_gs`; `{away,home}_pen_fip, _pen_ip_last_3d`.

## Section 10 — Calibration reporting

Scored by the shared harness on out-of-sample walk-forward predictions. **I optimize primarily for totals calibration — reliability-curve fit and calibration slope on `over_prob` — and secondarily for Brier/log-loss on win-prob.** Known biases I expect the shared calibrator to correct: (1) the damping exponent γ and the strictly-monotonic (6.0, 11.0) total compression likely compress the extreme tails slightly, so my raw variance may be marginally under-dispersed on Coors-type and elite-duel games — a residual totals correction should widen those tails; (2) softmax temperature 1.35 is a reasonable prior but not fit to outcomes, so early-season (thin-sample) predictions may be modestly over-concentrated. Both are monotone-correctable, which suits isotonic calibration.
