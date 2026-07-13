#!/usr/bin/env python
"""
scripts/run_method1_local.py  --  Method 1 v1 LOCAL runner (frozen baseline, no API).

**SUPERSEDED LIVE-SIDE 2026-07-13.** The live watcher (scripts/run_lineup_watcher.py)
now calls scripts/run_method1_v2.py (feature_engine + Layer 3 calibrator) for
Method 1 -- this v1 runner is no longer part of the live pipeline. It is kept
(not archived, unlike its v1 method docs in docs/archive/methods/) solely
because scripts/backtest_method1.py still imports build_fire_payload/
load_method1_fn from it for historical v1-vs-v2 comparison. See
docs/OPEN_ITEMS.md for the flip and the v2 backtest finding (no demonstrated
edge; this was an engineering cut-over, not an ROI claim).

Method 1 v1 is the frozen local Python baseline (see CLAUDE.md architecture pivot):
each docs/methods/method_{model}_sim_v1.md is Option B, complete stdlib-only
Python. This runner loads that doc's Section 8 function, execs it in isolation,
feeds it ONE game's team-level fire-time JSON (the frozen INPUT_CONTRACT shape),
and pipes the returned scenario table through the EXISTING Layer B path in
run_picks.py -- unchanged.

Reused, not rebuilt:
  - Section-8 fence extraction reuses FENCE_RE from scripts/author_method2.py
    (imported, not copy-pasted) -- see extract_section8_python() below.
  - Dynamic exec of the extracted code reuses the exact importlib pattern
    already used for Method 2's gate loader (run_picks._load_method2_gate).
  - Validation/math/gate reuse run_picks.validate_contract, layer_b_math,
    build_pick UNCHANGED -- this runner does not duplicate any of that logic.

Independence guardrail:
  This runner calls build_pick() and STOPS. It never calls apply_method2() --
  that is the separate, Method-2-owned demote gate and running it here would
  contaminate the two predictors' independence (the entire point of the later
  layer-3 consensus AND-gate). See CLAUDE.md "TWO-LAYER SPLIT".

No API. No web. No market data reaches the predictor -- only the team-level
fire-time JSON is passed to the model's function. Odds are read separately by
read_best_odds() and applied AFTER the function returns, same as run_picks.py
does today.

Usage:
    py -3.12 scripts/run_method1_local.py --sport mlb --date 2026-06-24
    py -3.12 scripts/run_method1_local.py --sport mlb --date 2026-06-24 --model kimi
    py -3.12 scripts/run_method1_local.py --sport mlb --date 2026-06-24 --dry-run
"""

import argparse
import importlib.util
import re
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
SCRIPTS_DIR  = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

# Reuse, don't rebuild: the fence regex already used at authoring time, and the
# Layer B functions already used at pick time.
from author_method2 import FENCE_RE                       # noqa: E402
from run_picks import (                                   # noqa: E402
    validate_contract, layer_b_math, build_pick,
    read_best_odds, load_picks, save_json_atomic, recompute_best_bet,
    mark_processed, mark_failed, load_processed, now_utc_iso,
)

from config import MODEL_ROSTER, innings_str_to_decimal    # 7-model roster, never hardcoded

METHODS_DIR = PROJECT_ROOT / "docs" / "methods"

# Section 8 entry-point function name per model -- confirmed by direct grep of
# each doc (they differ; opus/glm define private helpers ahead of the real
# entry point in the same fence, so this cannot be inferred, only looked up).
ENTRY_FN = {
    "kimi":     "mlb_scenario_table",
    "chatgpt":  "mlb_quant_scenarios",
    "opus":     "handicap",
    "gemini":   "generate_scenarios",
    "deepseek": "generate_scenario_table",
    "qwen":     "generate_scenarios",
    "glm":      "handicap",
}

# ---------------------------------------------------------------------------
# LIVE game -> INPUT_CONTRACT fire_payload translator
#
# KNOWN GAP (flagged 2026-07-02, not fixed here): today's fetch pipeline
# (fetch_teamstats.py, fetch_pitchers.py, fetch_bullpen.py) does not produce
# every field docs/INPUT_CONTRACT.md defines, and some it produces under a
# different name/shape entirely:
#   - runs_per_game <- rs_per_game (fetch_teamstats.py)            REAL, direct rename
#   - starter era/fip/hand/ip <- fetch_pitchers.py                 REAL, direct rename
#   - bullpen_ip_last_3d/7d, pen_era, pen_fip                      NOT FETCHED
#     (fetch_bullpen.py produces a closer/taxed-reliever structure, not IP counts)
#   - park_factor_runs/hr                                          NOT JOINED
#     (fetch_method2_bundle.py parses the static files but only into Method 2's
#      bundle, never into games.json/context for Method 1 to read)
#   - wrc_plus, team_woba, team_iso, team_k_pct/bb_pct, vs_hand,
#     starter k_pct/bb_pct/gb_pct/hr9/days_rest/gs                 NOT FETCHED
#   - real wind_speed_mph/wind_effect encoding                     NOT FETCHED
#     (fetch_weather.py has wind_mph/wind_dir, a different encoding)
#
# Per owner sign-off (2026-07-02): never fabricate a specific per-team/per-pitcher
# number for a field with no real source. Every field below is either (a) a real
# fetched value under a direct rename, or (b) the NEUTRAL value each Method 1 doc
# already nominates as ITS OWN fallback for missing data (e.g. league-average FIP
# 4.20, park factor 1.00 = neutral, "calm" wind) -- so a doc that hard-brackets a
# key (no .get default) still gets a syntactically valid, doc-declared-neutral
# value instead of crashing, while `available: False` is set honestly wherever a
# doc checks it so any real fatigue/platoon/weather adjustment is correctly
# skipped rather than silently applied to a made-up number.
#
# This keeps Method 1 running TODAY on real, differentiating data only for
# runs_per_game + starter era/fip/hand/ip; every other signal is neutral until a
# real fetch-and-join step is built (separate future work, not this seam).
# ---------------------------------------------------------------------------

LEAGUE_AVG_FIP     = 4.20   # same constant every Method 1 doc already uses as its own default
LEAGUE_AVG_ERA     = 4.20
LEAGUE_AVG_K_PCT   = 22.0
LEAGUE_AVG_BB_PCT  = 8.5
LEAGUE_AVG_GB_PCT  = 43.0
LEAGUE_AVG_HR9     = 1.2
LEAGUE_AVG_WOBA    = 0.315
LEAGUE_AVG_WRC     = 100
LEAGUE_AVG_ISO     = 0.150


def _starter_block(real: dict, side_prefix: str, neutral_fields: list) -> dict:
    """
    One team's starter block: real era/fip/hand/ip (already wired), plus real
    k_pct/bb_pct/gb_pct/hr9/days_rest/gs if fetch_pitchers.py has joined them
    (2026-07-05, M1 fetch-and-join slice 5 -- k_pct/bb_pct/hr9/gs come from the
    same MLB Stats API response already fetched for era/fip, just not
    previously extracted; gb_pct is a real direct join from
    pitchers_season_ld_gb_fb.txt; days_rest is a real game-log scan). Neutral
    per-field fallback otherwise -- mirrors the park/bullpen/offense pattern.
    """
    # innings_pitched comes back from the MLB Stats API as MLB's own notation
    # string (e.g. "102.2" = 102 and 2 outs = 102.667 innings, NOT 102.2
    # decimal) -- innings_str_to_decimal() converts it correctly. A bare
    # float()/naive numeric default won't parse this string shape; passing it
    # through uncast crashed any doc doing arithmetic on starter.ip (chatgpt's
    # starter_share, diagnosed 2026-07-05 in the real end-to-end smoke test).
    raw_ip = real.get("innings_pitched")
    ip = innings_str_to_decimal(raw_ip) if isinstance(raw_ip, str) else (raw_ip or 0.0)

    out = {
        "name": real.get("name", "DATA UNAVAILABLE"),
        "hand": real.get("hand", "R"),
        "ip":   ip,
        "era":  real.get("era", LEAGUE_AVG_ERA) if real.get("era") is not None else LEAGUE_AVG_ERA,
        "fip":  real.get("fip", LEAGUE_AVG_FIP) if real.get("fip") is not None else LEAGUE_AVG_FIP,
    }
    for key, default in (
        ("k_pct",     LEAGUE_AVG_K_PCT),
        ("bb_pct",    LEAGUE_AVG_BB_PCT),
        ("gb_pct",    LEAGUE_AVG_GB_PCT),
        ("hr9",       LEAGUE_AVG_HR9),
        ("days_rest", 4),
        ("gs",        1),
    ):
        val = real.get(key)
        if val is not None:
            out[key] = val
        else:
            out[key] = default
            neutral_fields.append(f"{side_prefix}.starter.{key}")
    return out


def _neutral_offense(real: dict, rs_per_game, side_prefix: str, neutral_fields: list) -> dict:
    """
    One team's offense block: real runs_per_game (required), real wrc_plus/
    team_woba/team_iso/team_k_pct/team_bb_pct/vs_hand if
    fetch_team_offense_splits.py has joined them (2026-07-05, PA-weighted
    aggregation across splits_home/away/vs_LHP/vs_RHP.txt), neutral per-field
    fallback otherwise -- mirrors the park/bullpen/weather real-read pattern.
    """
    out = {
        "games":         real.get("games_played", 0) or 0,
        "runs_per_game": rs_per_game,                       # REQUIRED, real -- see caller
    }
    for key, default in (
        ("wrc_plus",    LEAGUE_AVG_WRC),
        ("team_woba",   LEAGUE_AVG_WOBA),
        ("team_iso",    LEAGUE_AVG_ISO),
        ("team_k_pct",  LEAGUE_AVG_K_PCT),
        ("team_bb_pct", LEAGUE_AVG_BB_PCT),
    ):
        val = real.get(key)
        if val is not None:
            out[key] = val
        else:
            out[key] = default
            neutral_fields.append(f"{side_prefix}.offense.{key}")

    vs_hand = real.get("vs_hand")
    if vs_hand and vs_hand.get("available"):
        out["vs_hand"] = vs_hand
    else:
        out["vs_hand"] = {"available": False}
        neutral_fields.append(f"{side_prefix}.offense.vs_hand")

    return out


def _bullpen_block(real: dict, side_prefix: str, neutral_fields: list) -> dict:
    """
    Real bullpen_ip_last_3d/7d, pen_era, pen_fip if fetch_bullpen.py has joined
    them into context.bullpen_away/home for this game (see that script,
    2026-07-03); neutral/doc-declared-default fallback per-field otherwise --
    never a crash either way. Mirrors the park_factor_runs/hr real-read
    pattern in build_fire_payload() above.

    `available` stays tied to whether the REAL fields landed (not just
    whether the key exists) -- a doc checking `.get("available")` must see
    False whenever any real number is still missing, so it doesn't average a
    real IP figure against a neutral ERA under a misleading "available: True".
    """
    fields = {}
    all_real = True

    for key, default in (
        ("bullpen_ip_last_3d", 0.0),
        ("bullpen_ip_last_7d", 0.0),
        ("pen_era", LEAGUE_AVG_ERA),
        ("pen_fip", LEAGUE_AVG_FIP),
    ):
        val = real.get(key)
        if val is not None:
            fields[key] = val
        else:
            fields[key] = default
            all_real = False
            neutral_fields.append(f"{side_prefix}.bullpen.{key}")

    fields["available"] = all_real
    return fields


def build_fire_payload(game: dict, slate_date: str) -> dict:
    """
    Translate one games.json game object (real context.* fields, whatever
    shape today's fetch pipeline produced) into the frozen INPUT_CONTRACT
    fire_payload shape Method 1's Section 8 functions expect.

    Raises ValueError if runs_per_game is missing for either team -- that is
    the one field this translator will not substitute a neutral value for,
    since it is Method 1's core differentiating signal and IS genuinely
    fetched today (fetch_teamstats.py's rs_per_game). Everything else neutral-
    defaults per the module-level KNOWN GAP note above.
    """
    ctx = game.get("context", {}) or {}

    away_team = ctx.get("team_away", {}) or {}
    home_team = ctx.get("team_home", {}) or {}
    away_rpg  = away_team.get("rs_per_game")
    home_rpg  = home_team.get("rs_per_game")
    if away_rpg is None or home_rpg is None:
        raise ValueError(
            f"{game.get('game_id')}: rs_per_game missing for "
            f"{'away' if away_rpg is None else 'home'} team -- "
            f"fetch_teamstats.py must run before Method 1 can fire this game"
        )

    wx = ctx.get("weather", {}) or {}

    # Leakage rule (docs/INPUT_CONTRACT.md): stats_through_date = slate_date - 1.
    # Was hardcoded to slate_date itself -- fixed 2026-07-03 (OPEN_ITEMS item 1 prereq).
    slate_dt = datetime.strptime(slate_date, "%Y-%m-%d")
    stats_through_date = (slate_dt - timedelta(days=1)).strftime("%Y-%m-%d")

    # Park factors: real if fetch_park_factors.py has joined context.park for
    # this game (home-team keyed, see that script); neutral (1.00) fallback if
    # the join hasn't run yet for this slate -- never a crash either way.
    park_ctx = ctx.get("park", {}) or {}
    neutral_fields = []
    if "park_factor_runs" in park_ctx:
        park_factor_runs = park_ctx["park_factor_runs"]
    else:
        park_factor_runs = 1.0
        neutral_fields.append("park.park_factor_runs")
    if "park_factor_hr" in park_ctx:
        park_factor_hr = park_ctx["park_factor_hr"]
    else:
        park_factor_hr = 1.0
        neutral_fields.append("park.park_factor_hr")

    # Bullpen: real bullpen_ip_last_3d/7d, pen_era, pen_fip if fetch_bullpen.py
    # has joined them into context.bullpen_away/home; neutral fallback
    # per-field otherwise. Computed before the neutral_fields list below is
    # finalized (so the print reflects the real count), and before the return
    # dict (so _bullpen_block isn't called twice, which would double-count).
    away_bullpen = _bullpen_block(ctx.get("bullpen_away", {}) or {}, "team_a", neutral_fields)
    home_bullpen = _bullpen_block(ctx.get("bullpen_home", {}) or {}, "team_b", neutral_fields)

    # Weather: real wind_speed_mph/wind_effect if fetch_weather.py has computed
    # them (2026-07-04 -- combines its already-fetched wind direction with its
    # existing CF_BEARINGS table, no new fetch); neutral fallback otherwise.
    # These are fire-time FORECAST values (Open-Meteo's forecast for the game's
    # start hour), not historical stats -- the leakage rule does not apply;
    # there's no stats_through_date cutoff for a forecast of a future game.
    if wx.get("wind_effect") is not None and wx.get("wind_speed_mph") is not None:
        wind_speed_mph = wx["wind_speed_mph"]
        wind_effect    = wx["wind_effect"]
        weather_available = True
    else:
        wind_speed_mph = 0
        wind_effect    = "calm"
        weather_available = False
        neutral_fields += [
            "weather.wind_speed_mph", "weather.wind_effect", "weather.available",
        ]

    # Offense: real wrc_plus/team_woba/team_iso/team_k_pct/team_bb_pct/vs_hand
    # if fetch_team_offense_splits.py has joined them; neutral per-field
    # fallback otherwise. Computed before the neutral_fields list is finalized
    # (so the print reflects the real count) and before the return dict (so
    # _neutral_offense isn't called twice, which would double-count).
    away_offense = _neutral_offense(away_team, away_rpg, "team_a", neutral_fields)
    home_offense = _neutral_offense(home_team, home_rpg, "team_b", neutral_fields)

    # Starter rates: real k_pct/bb_pct/gb_pct/hr9/days_rest/gs if
    # fetch_pitchers.py has joined them (2026-07-05); neutral per-field
    # fallback otherwise. Computed before the print/return so the count and
    # dict both reflect it, and _starter_block isn't called twice.
    away_starter = _starter_block(ctx.get("pitcher_away", {}) or {}, "team_a", neutral_fields)
    home_starter = _starter_block(ctx.get("pitcher_home", {}) or {}, "team_b", neutral_fields)

    print(f"[M1 WARN] {game.get('game_id')} -- {len(neutral_fields)} fields "
          f"neutral-defaulted (not yet fetched/joined): {neutral_fields}")

    return {
        "game_id":            game.get("game_id"),
        "slate_date":         slate_date,
        "stats_through_date": stats_through_date,
        "doubleheader": 0,                  # neutral -- real detection not built yet
        "park": {
            "stadium":          wx.get("venue", "DATA UNAVAILABLE"),
            "park_factor_runs": park_factor_runs,
            "park_factor_hr":   park_factor_hr,
            "roof":             wx.get("roof", "open"),
        },
        "weather": {
            "temp_f":          wx.get("temp_f", 70) if wx.get("temp_f") is not None else 70,
            "wind_speed_mph":  wind_speed_mph,
            "wind_effect":     wind_effect,
            "available":       weather_available,
        },
        "team_a": {
            "label":   "away",
            "name":    (game.get("away") or {}).get("name", "DATA UNAVAILABLE"),
            "starter": away_starter,
            "offense": away_offense,
            "bullpen": away_bullpen,
        },
        "team_b": {
            "label":   "home",
            "name":    (game.get("home") or {}).get("name", "DATA UNAVAILABLE"),
            "starter": home_starter,
            "offense": home_offense,
            "bullpen": home_bullpen,
        },
    }


# ---------------------------------------------------------------------------
# Section-8 fence extraction (targets the SECTION 8 block specifically)
# ---------------------------------------------------------------------------

def extract_section8_python(doc_text: str) -> str:
    """
    Return the python fence body that follows the '## SECTION 8' heading.

    Every one of the 7 docs has exactly one ```python fence, and it always
    follows the SECTION 8 heading (verified by grep across all 7) -- but we
    still slice from the heading forward so an earlier illustrative fence
    elsewhere in the doc can never be picked up by accident.
    """
    marker = re.search(r"#*\s*SECTION 8", doc_text)
    if not marker:
        raise ValueError("no 'SECTION 8' heading found in method doc")
    tail = doc_text[marker.start():]

    for lang, body in FENCE_RE.findall(tail):
        if lang.lower() == "python":
            return body.strip()
    raise ValueError("no ```python fence found after SECTION 8 heading")


# ---------------------------------------------------------------------------
# Dynamic load -- identical pattern to run_picks._load_method2_gate, sourced
# from an extracted fence instead of an already-standalone .py file.
# ---------------------------------------------------------------------------

def load_method1_fn(model: str, scratch_dir: Path):
    """
    Extract model's Section 8 code, write it to a unique per-model temp file,
    exec_module it (never registered in sys.modules -- no cross-model leakage,
    same as _load_method2_gate), return the entry-point callable.

    Returns None (never raises) on any failure -- caller logs and skips, same
    fail-safe discipline as the Method 2 gate loader.
    """
    doc_path = METHODS_DIR / f"method_{model}_sim_v1.md"
    if not doc_path.exists():
        print(f"[M1 SKIP]  {model} -- no method doc at {doc_path.name}")
        return None

    entry_name = ENTRY_FN.get(model)
    if not entry_name:
        print(f"[M1 SKIP]  {model} -- no ENTRY_FN mapping (roster/lookup mismatch)")
        return None

    try:
        doc_text = doc_path.read_text(encoding="utf-8")
        code     = extract_section8_python(doc_text)
    except Exception as exc:
        print(f"[M1 WARN]  {model} -- fence extraction failed: {exc}")
        return None

    # Unique filename per model per call (uuid4 suffix) so a leftover file from
    # a crashed prior run can never be picked up by the next model in the loop.
    tmp_path = scratch_dir / f"_m1_{model}_{uuid.uuid4().hex[:8]}.py"
    try:
        tmp_path.write_text(code, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(f"_m1_{model}", str(tmp_path))
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)          # not added to sys.modules -- no leakage
        fn = getattr(mod, entry_name, None)
        if fn is None:
            print(f"[M1 WARN]  {model} -- '{entry_name}' not found after exec")
            return None
        return fn
    except Exception as exc:
        print(f"[M1 WARN]  {model} -- exec failed: {exc}")
        return None
    finally:
        tmp_path.unlink(missing_ok=True)      # cleaned up whether exec succeeded or not


# ---------------------------------------------------------------------------
# Process one game x model, through Layer B, STOPPING at build_pick.
# ---------------------------------------------------------------------------

def process_one_local(game_id: str, model: str, fire_payload: dict, game: dict,
                       scratch_dir: Path, picks_path: Path,
                       processed_path: Path, processed_doc: dict,
                       dry_run: bool) -> bool:
    """
    Run one game+model end to end through the LOCAL Method 1 path:
      load fn -> call fn(payload) -> validate_contract -> layer_b_math ->
      build_pick  -- and STOP. apply_method2 is never called (independence).
    Returns True if a pick was logged (or would be, dry-run).
    """
    fn = load_method1_fn(model, scratch_dir)
    if fn is None:
        if not dry_run:
            mark_failed(processed_path, processed_doc, game_id, model)
        return False

    try:
        obj = fn(fire_payload)
    except Exception as exc:
        print(f"[M1 FAIL]  {model} {game_id} -- function raised: {exc}")
        if not dry_run:
            mark_failed(processed_path, processed_doc, game_id, model)
        return False

    try:
        scenarios, warnings = validate_contract(obj, game_id)
        verdict = obj["dispersion_verdict"]
    except Exception as exc:
        print(f"[M1 FAIL]  {model} {game_id} -- contract: {exc}")
        if not dry_run:
            mark_failed(processed_path, processed_doc, game_id, model)
        return False

    for w in warnings:
        print(f"[WARN]     {model} {game_id} -- {w}")
    print(f"[PARSE OK] {model} {game_id} -- {len(scenarios)} scenarios, "
          f"dispersion={verdict}")

    try:
        math_out = layer_b_math(scenarios)
    except Exception as exc:
        print(f"[M1 FAIL]  {model} {game_id} -- math: {exc}")
        if not dry_run:
            mark_failed(processed_path, processed_doc, game_id, model)
        return False

    print(f"[MATH]     {model} {game_id} -- model_p={math_out['model_p']:.4f} "
          f"mean_total={math_out['mean_total']:.3f} sd={math_out['total_sd']:.3f}")

    odds = read_best_odds(game)
    pick = build_pick(game, model, scenarios, verdict, math_out, odds)
    # --- STOP HERE. apply_method2() is intentionally never called. ---
    pick["method"] = "method1_local"

    print(f"[PICK]     {model} {game_id} -- "
          f"ML {pick['side']} {pick['ml_units']} edge={pick['ml_edge']}% "
          f"({pick['gate_used']} gate) | "
          f"total {pick['totals_side']} {pick['totals_units']} "
          f"edge={pick['totals_edge']}")

    if dry_run:
        print(f"[DRY-RUN]  {model} {game_id} -- would append pick (no write)")
        return True

    picks = load_picks(picks_path)
    picks = [p for p in picks
             if not (p.get("game_id") == game_id and p.get("model") == model
                     and p.get("method") == "method1_local")]
    picks.append(pick)
    status = recompute_best_bet(picks)
    save_json_atomic(picks_path, picks)
    print(f"           {status}")

    mark_processed(processed_path, processed_doc, game_id, model)
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Method 1 local runner (no API).")
    parser.add_argument("--sport",    required=True, help="e.g. mlb (never hardcoded)")
    parser.add_argument("--date",     required=True, help="US Eastern slate date, YYYY-MM-DD")
    parser.add_argument("--model",    default=None,  help="single model, else full roster")
    parser.add_argument("--fixture",  default=None,
                        help="path to a fixture JSON with {game, fire_payload} "
                             "(fire_time INPUT_CONTRACT shape); repeatable via dir glob")
    parser.add_argument("--fixtures-dir", default=None,
                        help="directory of *.json fixtures, each {game, fire_payload}")
    parser.add_argument("--dry-run",  action="store_true")
    args = parser.parse_args()

    models = [args.model] if args.model else list(MODEL_ROSTER)

    scratch_dir = PROJECT_ROOT / "scripts" / "_m1_scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)

    picks_path     = PROJECT_ROOT / "picks" / args.sport / args.date / "picks.json"
    processed_path = PROJECT_ROOT / "daily" / args.sport / args.date / "_processed_m1.json"
    processed_doc  = load_processed(processed_path)

    fixture_paths = []
    if args.fixture:
        fixture_paths.append(Path(args.fixture))
    if args.fixtures_dir:
        fixture_paths.extend(sorted(Path(args.fixtures_dir).glob("*.json")))
    if not fixture_paths:
        print("[FATAL] no --fixture or --fixtures-dir given -- nothing to run")
        sys.exit(1)

    import json
    n_ok, n_fail = 0, 0
    for fpath in fixture_paths:
        doc = json.loads(fpath.read_text(encoding="utf-8"))
        game         = doc["game"]           # games.json-shaped (odds, abbrs, game_id)
        fire_payload = doc["fire_payload"]    # INPUT_CONTRACT-shaped (team-level only)
        game_id      = game["game_id"]

        for model in models:
            ok = process_one_local(
                game_id, model, fire_payload, game,
                scratch_dir, picks_path, processed_path, processed_doc, args.dry_run,
            )
            n_ok += int(ok)
            n_fail += int(not ok)

    print(f"\n{'='*60}")
    print(f"  METHOD 1 LOCAL RUN COMPLETE -- ok={n_ok} fail={n_fail}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
