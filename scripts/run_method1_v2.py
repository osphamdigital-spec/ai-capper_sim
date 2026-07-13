#!/usr/bin/env python
"""
scripts/run_method1_v2.py  --  Method 1 v2 LOCAL runner (feature-engine-backed).

Four-layer v2 re-authoring, Phase C. Wires the re-authored Section 9 functions
(docs/methods/method_{model}_sim_v2.md) into the pipeline:

    scripts/feature_engine.build_features(game_id, "m1_baseline")
        -> per-model ADAPTER (pure rename/passthrough, see MODEL_ADAPTERS below)
            -> model's Section 9 function(adapted_dict)
                -> run_picks.validate_contract + layer_b_math   (UNCHANGED)

Deliberately stops at layer_b_math, not build_pick -- Layer 4 (odds) is out of
scope for this phase (blocked on the odds feed, see FOUR_LAYER_REAUTHORING_PLAN.md
Step 4) and consensus re-tuning is separately out of scope.

WHY PER-MODEL ADAPTERS, NOT DOC EDITS:
Phase A (docs/FEATURE_CONTRACT_v2.md) reconciled 7 different naming conventions
down to one canonical feature-engine output. Translating canonical keys -> each
model's own Section 9 key names is pure renaming (no value changes) and belongs
in the runner, not in the frozen method docs -- same principle as the existing
Method 2 adapters (docs/OPEN_ITEMS.md item 2). Two specific adapters were
explicitly called out during Phase C wiring:
  - qwen: away_/home_ <-> team_a/team_b/sp_a/sp_b/pen_a/pen_b naming. (qwen
    also had a separate pen_fatigue SCALE bug -- a doc fix, not an adapter --
    fixed directly in docs/methods/method_qwen_sim_v2.md 2026-07-12, verified
    by execution against the canonical raw ~4-20 fatigue-index range before
    wiring. See temp/qwen_fix_prompt_pen_fatigue.md for the original defect.)
  - glm: starter innings alias (_starter_ip <- sp_ip_per_gs, the "expected
    innings this start" semantic glm's Section 9 actually uses, confirmed by
    reading its code -- not the raw cumulative season ip)
Every other per-model mapping here is a plain rename surfaced by reading each
model's actual Section 9 code (not guessed) -- e.g. chatgpt's `{side}_starter_fip`
vs the engine's canonical `{side}_sp_fip`.

deepseek and qwen both initially crashed on real data gaps (deepseek: bare
`game_features['home_siera']` with no `.get` default, ~1/3 of historical
pitcher_stats_daily rows lack siera; qwen: same class of bare indexing on
xwoba_allowed/temp_f). Both were fixed directly in their method docs
(safe_get()-style defensive defaults) 2026-07-12, verified by execution
against the full sample before wiring -- not papered over with a runner-side
default.

A rescale (changing a VALUE, not just its key name) is never done here -- that
is always a doc-level fix (see kimi's corrected park_factor_runs handling,
docs/methods/method_kimi_sim_v2.md, and qwen's pending fatigue-scale fix).

Usage:
    python scripts/run_method1_v2.py --game-id 2024-06-15-STL-CHC
    python scripts/run_method1_v2.py --game-id 2024-06-15-STL-CHC --model kimi
    python scripts/run_method1_v2.py --season 2024 --sample 20
"""

import argparse
import importlib.util
import pickle
import random
import re
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

from author_method2 import FENCE_RE                 # noqa: E402  (reused, not rebuilt)
from run_picks import validate_contract, layer_b_math  # noqa: E402  (UNCHANGED Layer B)
from feature_engine import build_features, _connect  # noqa: E402

METHODS_DIR = PROJECT_ROOT / "docs" / "methods"
CALIBRATION_DIR = PROJECT_ROOT / "data" / "calibration"

# Full 7-model live roster, all now robust and wired.
V2_MODEL_ROSTER = ["kimi", "chatgpt", "opus", "gemini", "qwen", "deepseek", "glm"]

ENTRY_FN_V2 = {
    "kimi":     "predict_method1",
    "chatgpt":  "predict",
    "opus":     "predict",
    "gemini":   "predict_game",
    "qwen":     "predict_game_m1",
    "deepseek": "predict_method1",
    "glm":      "predict_m1",
}

# League-average wOBA constant deepseek's Section 9 expects as an explicit
# input (`lg_woba`) rather than deriving it -- not a feature-engine output,
# a fixed league constant every other model bakes in as its own literal
# default (e.g. kimi's `away_team_xwoba / 0.320`, qwen's `- 0.315`).
LEAGUE_AVG_WOBA = 0.315


def _passthrough(vec: dict, keys: list) -> dict:
    return {k: vec[k] for k in keys if k in vec}


def adapt_kimi(vec: dict) -> dict:
    out = _passthrough(vec, [
        "game_id", "away_team_xwoba", "home_team_xwoba",
        "away_sp_fip", "away_sp_xfip", "away_sp_ip", "away_sp_gs",
        "home_sp_fip", "home_sp_xfip", "home_sp_ip", "home_sp_gs",
        "away_pen_fip", "home_pen_fip",
        "away_bullpen_ip_last_3d", "home_bullpen_ip_last_3d",
        "away_bullpen_ip_last_7d", "home_bullpen_ip_last_7d",
        "park_factor_runs", "temp_f", "humidity_pct", "pressure_hpa",
        "wind_effect", "doubleheader",
    ])
    out["elevation_ft"] = vec.get("stadium_elevation")  # canonical name differs
    return out


def adapt_chatgpt(vec: dict) -> dict:
    out = _passthrough(vec, [
        "game_id",
        "away_team_woba", "away_team_xwoba", "away_team_iso", "away_team_bb_pct",
        "away_team_k_pct", "away_team_barrel_pct", "away_team_hardhit_pct",
        "away_team_bat_barrel", "away_team_bat_hardhit",
        "home_team_woba", "home_team_xwoba", "home_team_iso", "home_team_bb_pct",
        "home_team_k_pct", "home_team_barrel_pct", "home_team_hardhit_pct",
        "home_team_bat_barrel", "home_team_bat_hardhit",
        "park_factor_runs", "park_factor_hr", "wind_speed_mph", "wind_effect",
        "precip_pct", "roof_type", "roof", "humidity_pct", "pressure_hpa",
        "stadium_elevation", "temp_f",
    ])
    for side in ("away", "home"):
        # {side}_starter_* <- canonical {side}_sp_* (pure rename)
        for suffix in ("fip", "xfip", "siera", "ip", "gs", "velocity"):
            out[f"{side}_starter_{suffix}"] = vec.get(f"{side}_sp_{suffix}")
        out[f"{side}_starter_k_bb_pct"] = vec.get(f"{side}_sp_k_bb_pct")
        out[f"{side}_starter_gb_pct"] = vec.get(f"{side}_sp_gb_pct")
        out[f"{side}_starter_xwoba_allowed"] = vec.get(f"{side}_sp_xwoba_allowed")
        out[f"{side}_starter_barrel_allowed"] = vec.get(f"{side}_sp_barrel_allowed")
        # {side}_bullpen_ip3/ip7/fip/available <- canonical bullpen_ip_last_3d/_7d/pen_fip/bullpen_available
        out[f"{side}_bullpen_ip3"] = vec.get(f"{side}_bullpen_ip_last_3d")
        out[f"{side}_bullpen_ip7"] = vec.get(f"{side}_bullpen_ip_last_7d")
        out[f"{side}_bullpen_fip"] = vec.get(f"{side}_pen_fip")
        out[f"{side}_bullpen_available"] = vec.get(f"{side}_bullpen_available")
    return out


def adapt_opus(vec: dict) -> dict:
    out = _passthrough(vec, [
        "game_id", "roof", "temp_f", "humidity_pct", "pressure_hpa", "wind_effect",
        "wind_speed_mph", "park_factor_runs", "park_factor_hr",
        "away_team_wrc_plus", "home_team_wrc_plus",
        "away_sp_siera", "home_sp_siera", "away_sp_xfip", "home_sp_xfip",
        "away_sp_ip", "home_sp_ip", "away_sp_gs", "home_sp_gs",
        "away_pen_fip", "home_pen_fip",
    ])
    out["elevation_ft"] = vec.get("stadium_elevation")
    out["away_pen_ip_last_3d"] = vec.get("away_bullpen_ip_last_3d")
    out["home_pen_ip_last_3d"] = vec.get("home_bullpen_ip_last_3d")
    return out


def adapt_gemini(vec: dict) -> dict:
    return {
        "game_id": vec.get("game_id"),
        "temp_f": vec.get("temp_f"),
        "humidity_pct": vec.get("humidity_pct"),
        "pressure_hpa": vec.get("pressure_hpa"),
        "away_team_bat_barrel_floor": vec.get("away_team_bat_barrel"),
        "home_team_bat_barrel_floor": vec.get("home_team_bat_barrel"),
        "away_starter_pitcher_siera_pure": vec.get("away_sp_siera"),
        "home_starter_pitcher_siera_pure": vec.get("home_sp_siera"),
        "away_bullpen_fatigue_index": vec.get("away_bullpen_fatigue_index"),
        "home_bullpen_fatigue_index": vec.get("home_bullpen_fatigue_index"),
        # gemini's doc: "effective_park_runs" = pf_runs/100 already applied
        # upstream. games.park_factor_runs is already the decimal multiplier
        # (see docs/FEATURE_CONTRACT_v2.md canonical scale note), so no
        # further division is needed here -- pure rename, not a rescale.
        "effective_park_runs": vec.get("park_factor_runs"),
    }


def adapt_deepseek(vec: dict) -> dict:
    return {
        "game_id": vec.get("game_id"),
        "away_woba": vec.get("away_team_woba"),
        "home_woba": vec.get("home_team_woba"),
        "lg_woba": LEAGUE_AVG_WOBA,
        "away_siera": vec.get("away_sp_siera"),
        "home_siera": vec.get("home_sp_siera"),
        "away_ip_per_gs": vec.get("away_sp_ip_per_gs"),
        "home_ip_per_gs": vec.get("home_sp_ip_per_gs"),
        "away_pen_era": vec.get("away_pen_era"),
        "home_pen_era": vec.get("home_pen_era"),
        "away_pen_ip_3d": vec.get("away_bullpen_ip_last_3d"),
        "home_pen_ip_3d": vec.get("home_bullpen_ip_last_3d"),
        "park_factor_runs": vec.get("park_factor_runs"),
    }


def adapt_qwen(vec: dict) -> dict:
    # a = away, b = home (qwen's own naming convention, Phase A conflict #2).
    out = {
        "game_id": vec.get("game_id"),
        "temp_f": vec.get("temp_f"),
        "elevation_ft": vec.get("stadium_elevation"),
        "pressure_hpa": vec.get("pressure_hpa"),
        "wind_effect": vec.get("wind_effect"),
        "wind_speed_mph": vec.get("wind_speed_mph"),
        "park_factor_hr": vec.get("park_factor_hr"),
        "team_a_xwoba": vec.get("away_team_xwoba"),
        "team_b_xwoba": vec.get("home_team_xwoba"),
        "sp_a_xwoba_allowed": vec.get("away_sp_xwoba_allowed"),
        "sp_b_xwoba_allowed": vec.get("home_sp_xwoba_allowed"),
        "pen_a_fip": vec.get("away_pen_fip"),
        "pen_b_fip": vec.get("home_pen_fip"),
        "pen_a_fatigue": vec.get("away_bullpen_fatigue_index"),
        "pen_b_fatigue": vec.get("home_bullpen_fatigue_index"),
    }
    # sp_a_k_pct/sp_b_k_pct: qwen's own doc compares this against a 0.22
    # (22%) baseline, i.e. expects a 0-1 fraction -- pitcher_stats_daily.k_pct
    # is stored as a 0-100 percentage (see schema_current.sql), so convert
    # here (a pure unit conversion of the SAME stat, not a rescale of a
    # different concept like the pen_fatigue doc fix was).
    for side, prefix in (("away", "sp_a"), ("home", "sp_b")):
        k_pct = vec.get(f"{side}_sp_k_pct")
        out[f"{prefix}_k_pct"] = (k_pct / 100.0) if k_pct is not None else None
    return out


def adapt_glm(vec: dict) -> dict:
    return {
        "game_id": vec.get("game_id"),
        "away_starter_fip": vec.get("away_sp_fip"),
        "home_starter_fip": vec.get("home_sp_fip"),
        # glm's own Section 9 uses away_starter_ip/home_starter_ip as EXPECTED
        # innings this start (bounded [0.1, 9.0], starter-vs-bullpen blend
        # fraction) -- confirmed by reading its code, not the raw cumulative
        # season `ip`. sp_ip_per_gs is the correct semantic match (Phase A
        # conflict #4 resolution).
        "away_starter_ip": vec.get("away_sp_ip_per_gs"),
        "home_starter_ip": vec.get("home_sp_ip_per_gs"),
        "away_team_wrc": vec.get("away_team_wrc_plus"),
        "home_team_wrc": vec.get("home_team_wrc_plus"),
        "away_pen_fip": vec.get("away_pen_fip"),
        "home_pen_fip": vec.get("home_pen_fip"),
        "park_factor_runs": vec.get("park_factor_runs"),
        "wind_effect": vec.get("wind_effect"),
        "temp_f": vec.get("temp_f"),
        "away_team_barrel_pct": vec.get("away_team_barrel_pct"),
        "home_team_barrel_pct": vec.get("home_team_barrel_pct"),
    }


MODEL_ADAPTERS = {
    "kimi": adapt_kimi,
    "chatgpt": adapt_chatgpt,
    "opus": adapt_opus,
    "gemini": adapt_gemini,
    "qwen": adapt_qwen,
    "deepseek": adapt_deepseek,
    "glm": adapt_glm,
}


# ---------------------------------------------------------------------------
# Section-9 fence extraction (v2 docs use "Section 9", mixed case/suffix)
# ---------------------------------------------------------------------------

def extract_section9_python(doc_text: str) -> str:
    marker = re.search(r"#+\s*Section\s*9", doc_text, re.IGNORECASE)
    if not marker:
        raise ValueError("no 'Section 9' heading found in method doc")
    tail = doc_text[marker.start():]
    for lang, body in FENCE_RE.findall(tail):
        if lang.lower() == "python":
            return body.strip()
    raise ValueError("no ```python fence found after Section 9 heading")


def load_method1_v2_fn(model: str, scratch_dir: Path):
    doc_path = METHODS_DIR / f"method_{model}_sim_v2.md"
    if not doc_path.exists():
        print(f"[M1v2 SKIP] {model} -- no method doc at {doc_path.name}")
        return None
    entry_name = ENTRY_FN_V2.get(model)
    if not entry_name:
        print(f"[M1v2 SKIP] {model} -- no ENTRY_FN_V2 mapping")
        return None
    try:
        code = extract_section9_python(doc_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[M1v2 WARN] {model} -- fence extraction failed: {exc}")
        return None

    tmp_path = scratch_dir / f"_m1v2_{model}_{uuid.uuid4().hex[:8]}.py"
    try:
        tmp_path.write_text(code, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(f"_m1v2_{model}", str(tmp_path))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = getattr(mod, entry_name, None)
        if fn is None:
            print(f"[M1v2 WARN] {model} -- '{entry_name}' not found after exec")
            return None
        return fn
    except Exception as exc:
        print(f"[M1v2 WARN] {model} -- exec failed: {exc}")
        return None
    finally:
        tmp_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Layer 3 — frozen calibrator (scripts/calibrate.py output), applied AFTER
# Layer 2 (layer_b_math's raw model_p/mean_total) and BEFORE any Layer 4 edge
# math. Pure function: (raw model_p, raw mean_total) -> (calibrated model_p,
# calibrated mean_total). Versioned via calibrator_version, which is recorded
# on every result so a historical pick stays reproducible.
#
# M2 = identity (no historical pick-time feed to fit on, per
# FOUR_LAYER_REAUTHORING_PLAN.md Step 3) -- not applicable in this module
# (M1-only); a model with no frozen artifact on disk also falls back to
# identity here, so an ungated model never silently loses its edge math.
# ---------------------------------------------------------------------------

_calibrator_cache: dict = {}


def load_calibrator(model: str):
    if model in _calibrator_cache:
        return _calibrator_cache[model]
    paths = sorted(CALIBRATION_DIR.glob(f"{model}_calibrator_*.pkl"))
    artifact = None
    if paths:
        with open(paths[-1], "rb") as f:
            artifact = pickle.load(f)
    _calibrator_cache[model] = artifact
    return artifact


def apply_calibration(model: str, model_p_raw: float, mean_total_raw: float) -> dict:
    artifact = load_calibrator(model)
    if artifact is None:
        return {
            "model_p_calibrated": model_p_raw,
            "mean_total_calibrated": mean_total_raw,
            "calibrator_version": "identity",
        }
    p_cal = float(artifact["win_prob_isotonic"].predict([model_p_raw])[0])
    lin = artifact["total_runs_linear"]
    t_cal = lin["a"] + lin["b"] * mean_total_raw
    return {
        "model_p_calibrated": p_cal,
        "mean_total_calibrated": t_cal,
        "calibrator_version": artifact["calibrator_version"],
    }


def process_one_v2(game_id: str, model: str, fn, scratch_dir: Path, verbose: bool) -> dict:
    """Run one game x model through: build_features -> adapter -> fn ->
    validate_contract -> layer_b_math. Returns a result dict; never raises
    (caller tallies pass/fail)."""
    result = {"game_id": game_id, "model": model, "ok": False}
    try:
        vec = build_features(game_id, "m1_baseline")
    except Exception as exc:
        result["error"] = f"feature_engine: {exc}"
        return result

    adapter = MODEL_ADAPTERS[model]
    try:
        adapted = adapter(vec)
        # Drop None values so a model's own `.get(key, default)` fallback
        # actually fires -- dict.get() only applies its default when the key
        # is ABSENT, not when it's present with value None (a real data gap,
        # e.g. sparse pitcher_stats_daily coverage for some dates/players).
        adapted = {k: v for k, v in adapted.items() if v is not None}
    except Exception as exc:
        result["error"] = f"adapter: {exc}"
        return result

    try:
        obj = fn(adapted)
    except Exception as exc:
        result["error"] = f"fn raised: {exc}"
        return result

    try:
        scenarios, warnings = validate_contract(obj, game_id)
        verdict = obj["dispersion_verdict"]
    except Exception as exc:
        result["error"] = f"contract: {exc}"
        return result

    try:
        math_out = layer_b_math(scenarios)
    except Exception as exc:
        result["error"] = f"math: {exc}"
        return result

    calibrated = apply_calibration(model, math_out["model_p"], math_out["mean_total"])

    result.update(ok=True, dispersion=verdict, warnings=warnings, **math_out, **calibrated)
    if verbose:
        print(f"[M1v2 OK]  {model:9s} {game_id} -- "
              f"model_p={math_out['model_p']:.4f}->{calibrated['model_p_calibrated']:.4f} "
              f"mean_total={math_out['mean_total']:.3f}->{calibrated['mean_total_calibrated']:.3f} "
              f"sd={math_out['total_sd']:.3f} dispersion={verdict} "
              f"calibrator={calibrated['calibrator_version']}")
    return result


def main():
    ap = argparse.ArgumentParser(description="Method 1 v2 local runner (feature_engine-backed).")
    ap.add_argument("--game-id", default=None, help="single game_id")
    ap.add_argument("--season", type=int, default=None, help="sample games from this season")
    ap.add_argument("--sample", type=int, default=10, help="how many games to sample from --season")
    ap.add_argument("--model", default=None, help="single model, else the v2 roster (no qwen)")
    ap.add_argument("--seed", type=int, default=20260712)
    args = ap.parse_args()

    models = [args.model] if args.model else list(V2_MODEL_ROSTER)

    scratch_dir = PROJECT_ROOT / "scripts" / "_m1_scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    fns = {}
    for m in models:
        fn = load_method1_v2_fn(m, scratch_dir)
        if fn is not None:
            fns[m] = fn

    if args.game_id:
        game_ids = [args.game_id]
    elif args.season:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT game_id FROM games WHERE extract(year from slate_date) = %s "
                    "AND is_final ORDER BY game_id",
                    (args.season,),
                )
                all_ids = [r[0] for r in cur.fetchall()]
        finally:
            conn.close()
        rnd = random.Random(args.seed)
        game_ids = rnd.sample(all_ids, min(args.sample, len(all_ids)))
    else:
        print("[FATAL] give --game-id or --season/--sample")
        sys.exit(1)

    results = []
    for gid in game_ids:
        for m in models:
            fn = fns.get(m)
            if fn is None:
                continue
            results.append(process_one_v2(gid, m, fn, scratch_dir, verbose=True))

    n_ok = sum(1 for r in results if r["ok"])
    n_fail = len(results) - n_ok
    print(f"\n{'='*70}\n  METHOD 1 v2 RUN COMPLETE -- ok={n_ok} fail={n_fail}\n{'='*70}")
    if n_fail:
        for r in results:
            if not r["ok"]:
                print(f"  [FAIL] {r['model']:9s} {r['game_id']} -- {r['error']}")


if __name__ == "__main__":
    main()
