#!/usr/bin/env python
"""
scripts/consensus.py  --  Layer 3: Method 1 x Method 2 consensus (AND-gate).

Two independent predictors each run through their own Layer B path (Method 1:
run_method1_v2.py, flipped 2026-07-13 -- see docs/OPEN_ITEMS.md; Method 2: its
own live/local dispatch, still v1 pending its own cut-over) and each produce a
pick dict with the SAME shape (see run_picks.build_pick): model_p, mean_total,
total_sd, dispersion_verdict, side, totals_side, ml_units, totals_units, etc.

NOTE (2026-07-13): Method 1's model_p/mean_total are now the frozen Layer 3
CALIBRATED values (run_method1_v2.apply_calibration), not raw Layer 2 output
-- this module reads whatever the pick dict's model_p/mean_total keys hold and
was never coupled to how they were produced, so no code change was needed
here. Comparing calibrated-M1 against still-raw M2 is mechanically fine and
preserves independence (M2 never sees M1's output or calibrator); ML_BAND/
TOTAL_BAND re-tuning for the calibrated scale is deferred, not done in this
pass -- until M2 also flips, one side of every comparison is calibrated and
the other isn't, which is a known asymmetry, not a bug.

This module takes two such pick dicts for the SAME game and decides, per leg
(ML and totals SEPARATELY), whether the two predictors agree closely enough to
bet, and if so what the final unit is. It is a standalone layer that runs
AFTER both predictors have already produced their own Layer B output --
independence is preserved because this module never feeds one predictor's
output back into the other; it only compares two already-finished pick dicts.

Comparison is on PREDICTIONS (model_p, mean_total), never on the post-edge
tier (ml_units/totals_units) or on the market line directly. Method 1 fires at
T-60 and Method 2 fires at lineup-confirm -- the market line can move between
those two firings, so comparing tiers (which are edge-vs-that-moment's-line)
could manufacture a fake disagreement. Comparing the two model_p/mean_total
predictions is immune to that line movement.

dispersion_verdict is read from both pick dicts (already guaranteed present --
run_picks.validate_contract HARD FAILs any output missing it) and used ONLY as
a boolean PASS-exclusion check on its own leg, exactly mirroring how Layer B
already treats it ("PASS kills the bet") -- it is never scaled, never used as
a numeric threshold, and confidence is not read at all (scale differs per
model). This is the same "obey the verdict, don't interpret it" discipline
CLAUDE.md already applies to Layer B.

Config (scripts/config.py, never hardcoded here): ML_BAND, TOTAL_BAND,
TOTAL_SD_CEILING.

Verification: the RULE is deterministic and unit-tested here (see __main__).
The consensus SYSTEM's live performance is NOT backtestable -- Method 2 has no
historical confirmed-lineup feed and never will (see CLAUDE.md). Only shadow-
mode post-mortem on real slates validates the system; this file only proves
the rule does what it says on constructed cases.
"""

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

from config import ML_BAND, TOTAL_BAND, TOTAL_SD_CEILING  # noqa: E402

# Unit conviction ladder, weakest to strongest. final_unit = the WEAKER of the
# two agreeing predictors' units (min by this ranking) -- an agreement can
# never manufacture more conviction than the shakier of the two legs had.
UNIT_RANK = {"PASS": 0, "LEAN": 1, "1u": 2, "3u": 3}


def _weaker_unit(unit1: str, unit2: str) -> str:
    """Return the lower-conviction of two unit labels (min by UNIT_RANK)."""
    r1 = UNIT_RANK.get(unit1, 0)
    r2 = UNIT_RANK.get(unit2, 0)
    return unit1 if r1 <= r2 else unit2


def consensus_ml(pick1: dict, pick2: dict) -> dict:
    """
    ML leg agreement:
      same side (both 'away' or both 'home', neither None) AND
      |model_p1 - model_p2| <= ML_BAND AND
      neither leg's dispersion_verdict == 'PASS'.
    On agreement: final_unit = weaker of the two predictors' own ml_units.
    Any failure -> PASS (logged skip, not a bet). Reason always recorded.
    """
    side1, side2 = pick1.get("side"), pick2.get("side")
    p1, p2       = pick1.get("model_p"), pick2.get("model_p")
    v1, v2       = pick1.get("dispersion_verdict"), pick2.get("dispersion_verdict")
    delta        = abs(p1 - p2) if (p1 is not None and p2 is not None) else None

    reasons = []
    if side1 is None or side2 is None:
        reasons.append("one or both predictors have no ML side")
    elif side1 != side2:
        reasons.append(f"side disagreement ({side1} vs {side2})")
    if delta is None:
        reasons.append("model_p missing on one or both picks")
    elif delta > ML_BAND:
        reasons.append(f"|delta_model_p|={delta:.4f} > ML_BAND={ML_BAND}")
    if v1 == "PASS" or v2 == "PASS":
        reasons.append(f"dispersion_verdict PASS (v1={v1}, v2={v2})")

    agree = not reasons
    final_unit = _weaker_unit(pick1.get("ml_units", "PASS"),
                              pick2.get("ml_units", "PASS")) if agree else "PASS"

    return {
        "agree":           agree,
        "side1":           side1,
        "side2":           side2,
        "model_p1":        p1,
        "model_p2":        p2,
        "delta_model_p":   round(delta, 4) if delta is not None else None,
        "verdict1":        v1,
        "verdict2":        v2,
        "unit1":           pick1.get("ml_units"),
        "unit2":           pick2.get("ml_units"),
        "final_unit":      final_unit,
        "reason":          "; ".join(reasons) if reasons else "agree within band",
    }


def consensus_totals(pick1: dict, pick2: dict) -> dict:
    """
    Totals leg agreement:
      same direction (both 'over' or both 'under', neither None) AND
      |mean_total1 - mean_total2| <= TOTAL_BAND AND
      neither leg's dispersion_verdict == 'PASS' AND
      neither predictor's total_sd exceeds TOTAL_SD_CEILING (ceiling applies
      to the totals leg only -- never to ML, per owner instruction; an ML-side
      model_p-decisiveness floor is a possible LATER addition, not built here).
    On agreement: final_unit = weaker of the two predictors' own totals_units.
    """
    dir1, dir2 = pick1.get("totals_side"), pick2.get("totals_side")
    t1, t2     = pick1.get("mean_total"), pick2.get("mean_total")
    sd1, sd2   = pick1.get("total_sd"), pick2.get("total_sd")
    v1, v2     = pick1.get("dispersion_verdict"), pick2.get("dispersion_verdict")
    delta      = abs(t1 - t2) if (t1 is not None and t2 is not None) else None

    reasons = []
    if dir1 is None or dir2 is None:
        reasons.append("one or both predictors have no totals direction")
    elif dir1 != dir2:
        reasons.append(f"direction disagreement ({dir1} vs {dir2})")
    if delta is None:
        reasons.append("mean_total missing on one or both picks")
    elif delta > TOTAL_BAND:
        reasons.append(f"|delta_mean_total|={delta:.3f} > TOTAL_BAND={TOTAL_BAND}")
    if v1 == "PASS" or v2 == "PASS":
        reasons.append(f"dispersion_verdict PASS (v1={v1}, v2={v2})")
    if (sd1 is not None and sd1 > TOTAL_SD_CEILING) or \
       (sd2 is not None and sd2 > TOTAL_SD_CEILING):
        reasons.append(f"total_sd over ceiling {TOTAL_SD_CEILING} "
                        f"(sd1={sd1}, sd2={sd2})")

    agree = not reasons
    final_unit = _weaker_unit(pick1.get("totals_units", "PASS"),
                              pick2.get("totals_units", "PASS")) if agree else "PASS"

    return {
        "agree":            agree,
        "direction1":       dir1,
        "direction2":       dir2,
        "mean_total1":      t1,
        "mean_total2":      t2,
        "delta_mean_total": round(delta, 3) if delta is not None else None,
        "total_sd1":        sd1,
        "total_sd2":        sd2,
        "verdict1":         v1,
        "verdict2":         v2,
        "unit1":            pick1.get("totals_units"),
        "unit2":            pick2.get("totals_units"),
        "final_unit":       final_unit,
        "reason":           "; ".join(reasons) if reasons else "agree within band",
    }


def build_consensus_record(game_id: str, pick1: dict, pick2: dict) -> dict:
    """
    Assemble the full per-game consensus record: both legs, both models'
    identities, for logging. Never mutates pick1/pick2 (neither predictor is
    touched -- this is read-only comparison of two already-finished outputs).
    """
    return {
        "game_id": game_id,
        "model1":  pick1.get("model"),
        "model2":  pick2.get("model"),
        "ml":      consensus_ml(pick1, pick2),
        "totals":  consensus_totals(pick1, pick2),
    }


# ---------------------------------------------------------------------------
# Self-test: constructed cases for the RULE only (not the system -- see the
# module docstring's boundary note). Run directly: py -3.12 scripts/consensus.py
# ---------------------------------------------------------------------------

def _mk_pick(side=None, model_p=None, ml_units="PASS", totals_side=None,
            mean_total=None, total_sd=1.0, totals_units="PASS",
            verdict="OK", model="x"):
    """Minimal pick-dict builder for constructed test cases (not a real Layer B run)."""
    return {
        "model": model, "side": side, "model_p": model_p, "ml_units": ml_units,
        "totals_side": totals_side, "mean_total": mean_total, "total_sd": total_sd,
        "totals_units": totals_units, "dispersion_verdict": verdict,
    }


def _run_self_test():
    cases = []

    # 1. agree/agree -- both legs should agree, final_unit = weaker of the two
    p1 = _mk_pick(side="away", model_p=0.60, ml_units="3u",
                  totals_side="over", mean_total=8.0, total_sd=1.0, totals_units="1u",
                  verdict="OK", model="m1")
    p2 = _mk_pick(side="away", model_p=0.62, ml_units="1u",
                  totals_side="over", mean_total=8.5, total_sd=1.2, totals_units="1u",
                  verdict="OK", model="m2")
    cases.append(("agree/agree", p1, p2))

    # 2. agree-ML / disagree-totals
    p1 = _mk_pick(side="home", model_p=0.55, ml_units="1u",
                  totals_side="over", mean_total=7.0, total_sd=1.0, totals_units="LEAN",
                  verdict="OK", model="m1")
    p2 = _mk_pick(side="home", model_p=0.57, ml_units="1u",
                  totals_side="under", mean_total=6.9, total_sd=1.0, totals_units="LEAN",
                  verdict="OK", model="m2")
    cases.append(("agree-ML / disagree-totals (direction flip)", p1, p2))

    # 3. PASS on one side (one predictor has no ML side at all)
    p1 = _mk_pick(side=None, model_p=0.50, ml_units="PASS",
                  totals_side="over", mean_total=8.0, total_sd=1.0, totals_units="1u",
                  verdict="OK", model="m1")
    p2 = _mk_pick(side="away", model_p=0.58, ml_units="1u",
                  totals_side="over", mean_total=8.2, total_sd=1.0, totals_units="1u",
                  verdict="OK", model="m2")
    cases.append(("PASS on one side (no ML side from predictor 1)", p1, p2))

    # 4. line-move-between-firings faking a tier flip -- same model_p/mean_total
    #    (predictions), but DIFFERENT units because each predictor's own edge
    #    was computed against its own fire-time line. Must NOT fake disagreement.
    p1 = _mk_pick(side="away", model_p=0.60, ml_units="3u",       # fired T-60, fat edge vs stale line
                  totals_side="over", mean_total=9.0, total_sd=1.0, totals_units="3u",
                  verdict="OK", model="m1")
    p2 = _mk_pick(side="away", model_p=0.615, ml_units="LEAN",    # fired at confirm, line moved onto it
                  totals_side="over", mean_total=9.3, total_sd=1.0, totals_units="LEAN",
                  verdict="OK", model="m2")
    cases.append(("line-move-between-firings (units differ, predictions agree)", p1, p2))

    # 5. total_sd over ceiling on totals -- direction + delta both fine, but
    #    one predictor's total_sd breaches TOTAL_SD_CEILING -> totals leg PASS
    p1 = _mk_pick(side="away", model_p=0.60, ml_units="1u",
                  totals_side="over", mean_total=8.0, total_sd=3.1, totals_units="3u",
                  verdict="OK", model="m1")
    p2 = _mk_pick(side="away", model_p=0.61, ml_units="1u",
                  totals_side="over", mean_total=8.3, total_sd=1.1, totals_units="1u",
                  verdict="OK", model="m2")
    cases.append(("total_sd over ceiling (totals leg only)", p1, p2))

    # 6. both verdicts CAP -- CAP is not PASS, so agreement should still hold
    p1 = _mk_pick(side="home", model_p=0.58, ml_units="1u",
                  totals_side="under", mean_total=7.0, total_sd=1.0, totals_units="1u",
                  verdict="CAP", model="m1")
    p2 = _mk_pick(side="home", model_p=0.60, ml_units="1u",
                  totals_side="under", mean_total=7.4, total_sd=1.2, totals_units="LEAN",
                  verdict="CAP", model="m2")
    cases.append(("both verdicts CAP (should still agree)", p1, p2))

    print(f"ML_BAND={ML_BAND}  TOTAL_BAND={TOTAL_BAND}  TOTAL_SD_CEILING={TOTAL_SD_CEILING}")
    print("=" * 78)
    for name, p1, p2 in cases:
        rec = build_consensus_record("TEST-GAME", p1, p2)
        print(f"CASE: {name}")
        print(f"  ML     agree={rec['ml']['agree']:<5}  final_unit={rec['ml']['final_unit']:<5}  "
              f"reason={rec['ml']['reason']}")
        print(f"  TOTALS agree={rec['totals']['agree']:<5}  final_unit={rec['totals']['final_unit']:<5}  "
              f"reason={rec['totals']['reason']}")
        print("-" * 78)


if __name__ == "__main__":
    _run_self_test()
