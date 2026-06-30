#!/usr/bin/env python
"""
scripts/check_v2_parity.py  --  Prove verdict parity v1==v2 for all six Method 2 gates.

For each model, imports lineup_gate() from both its v1 and v2 file, runs the v2 file's
own self-test fixtures through BOTH functions, and asserts that lineup_verdict and
lineup_lean match on every fixture.  data_coverage is ignored (it's new in v2).

Exit 0 if all models 6/6 pass.  Exit 1 if any mismatch — prints a diff and the raw
comparison, treating it as a fix-prompt candidate.

Usage:
    python scripts/check_v2_parity.py
    python scripts/check_v2_parity.py --model opus
"""
import argparse
import ast
import importlib.util
import sys
import textwrap
from pathlib import Path
from types import ModuleType

ROOT       = Path(__file__).parent.parent
METHOD2    = ROOT / "docs" / "methods" / "method2"

MODELS = ["kimi", "chatgpt", "opus", "gemini", "deepseek", "qwen"]


# ---------------------------------------------------------------------------
# Dynamic module loader (avoids collision between v1 and v2 of the same model)
# ---------------------------------------------------------------------------
def load_gate(path: Path, module_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    mod  = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Extract fixtures from a gate file's __main__ block.
# We do this by running the v2 file in a subprocess that captures JSON output
# per fixture, then comparing against v1 called directly.
# Simpler approach: call both lineup_gate functions with the same synthetic inputs
# derived by inspecting the v2 self-test block.
#
# Simplest reliable approach: exec the v2 self-test, capture its printed dicts,
# then re-run each input through v1's lineup_gate().
#
# Strategy:
#   1. Load v2 module; call its __main__ block via a shim that intercepts the
#      lineup_gate calls and records (args, v2_result) pairs.
#   2. Load v1 module; call lineup_gate with the same args; compare verdicts.
# ---------------------------------------------------------------------------

class _CallCapture:
    """Wraps a lineup_gate function and records every call."""
    def __init__(self, fn):
        self._fn  = fn
        self.calls = []    # list of (args_tuple, result_dict)

    def __call__(self, game, lineups, stats, method1_pick):
        result = self._fn(game, lineups, stats, method1_pick)
        self.calls.append(((game, lineups, stats, method1_pick), result))
        return result


def run_parity(model: str) -> tuple[bool, str]:
    """Returns (ok: bool, message: str)."""
    v1_path = METHOD2 / f"lineup_gate_{model}_v1.py"
    v2_path = METHOD2 / f"lineup_gate_{model}_v2.py"

    if not v1_path.exists():
        return False, f"v1 file missing: {v1_path.name}"
    if not v2_path.exists():
        return False, f"v2 file missing: {v2_path.name}"

    # Load both modules
    try:
        v1_mod = load_gate(v1_path, f"gate_v1_{model}")
        v2_mod = load_gate(v2_path, f"gate_v2_{model}")
    except Exception as e:
        return False, f"import error: {e}"

    if not hasattr(v1_mod, "lineup_gate"):
        return False, "v1 missing lineup_gate function"
    if not hasattr(v2_mod, "lineup_gate"):
        return False, "v2 missing lineup_gate function"

    # Wrap v2's lineup_gate with a call recorder, then execute the v2 __main__ block
    capture = _CallCapture(v2_mod.lineup_gate)
    v2_mod.lineup_gate = capture

    # Run the v2 self-test block in the module's own namespace
    v2_src = v2_path.read_text(encoding="utf-8")
    # Extract the __main__ block
    main_lines = []
    in_main = False
    for line in v2_src.splitlines():
        if line.strip().startswith('if __name__') and '__main__' in line:
            in_main = True
            continue
        if in_main:
            main_lines.append(line)
    main_code = "\n".join(main_lines)
    if not main_code.strip():
        return False, "v2 has no __main__ block to extract fixtures from"

    # Dedent and execute inside v2_mod's namespace so it uses the (captured) lineup_gate
    main_code = textwrap.dedent(main_code)
    try:
        exec(compile(main_code, str(v2_path), "exec"), vars(v2_mod))
    except SystemExit:
        pass
    except Exception as e:
        return False, f"v2 self-test exec error: {e}"

    if not capture.calls:
        return False, "v2 self-test made 0 lineup_gate calls — cannot verify parity"

    # Now compare: for each recorded call, run v1's lineup_gate with the same args
    mismatches = []
    for idx, (args, v2_result) in enumerate(capture.calls):
        game, lineups, stats, pick = args
        try:
            v1_result = v1_mod.lineup_gate(game, lineups, stats, pick)
        except Exception as e:
            mismatches.append(f"fixture {idx+1}: v1 raised {e}")
            continue

        v1_verdict = v1_result.get("lineup_verdict")
        v2_verdict = v2_result.get("lineup_verdict")
        v1_lean    = v1_result.get("lineup_lean")
        v2_lean    = v2_result.get("lineup_lean")

        if v1_verdict != v2_verdict or v1_lean != v2_lean:
            mismatches.append(
                f"fixture {idx+1}: "
                f"verdict v1={v1_verdict!r} v2={v2_verdict!r}  "
                f"lean v1={v1_lean!r} v2={v2_lean!r}\n"
                f"  v1 reason: {v1_result.get('reason')}\n"
                f"  v2 reason: {v2_result.get('reason')}"
            )

    n = len(capture.calls)
    if mismatches:
        detail = "\n  ".join(mismatches)
        return False, f"MISMATCH on {len(mismatches)}/{n} fixtures:\n  {detail}"

    return True, f"v1==v2 on {n}/{n} fixtures"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=None)
    args = parser.parse_args()

    models = [args.model] if args.model else MODELS
    ok, fail = [], []

    for model in models:
        passed, msg = run_parity(model)
        status = "PASS" if passed else "FAIL"
        print(f"[{model}] {status}: {msg}")
        if passed:
            ok.append(model)
        else:
            fail.append(model)

    print()
    print(f"Parity result: {len(ok)}/{len(models)} pass")
    if fail:
        print(f"Failed: {', '.join(fail)}")
        print("Treat each failure as a fix-prompt candidate — do NOT auto-accept.")
        sys.exit(1)


if __name__ == "__main__":
    main()
