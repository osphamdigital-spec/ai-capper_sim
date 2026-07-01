#!/usr/bin/env python
"""
scripts/run_method1_local.py  --  Method 1 LOCAL runner (frozen baseline, no API).

Method 1 is the frozen local Python baseline (see CLAUDE.md architecture pivot):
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

from config import MODEL_ROSTER                            # 7-model roster, never hardcoded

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
