#!/usr/bin/env python
"""
scripts/grade_shadow_run.py -- three-track grader for the JIT shadow-run layout.

grade_picks.py (build step 6) reads the pre-pivot v3 flat picks/{sport}/{date}/
picks.json -- one row per model. The current JIT pipeline (run_lineup_watcher.py
-> run_method1_local.py / run_picks.py -> consensus.py) instead writes one file
per game x model x track under daily/{sport}/{date}/{game_id}/:
    {model}_m1_pick.json, {model}_m2_pick.json, {model}_consensus.json
grade_picks.py never reads this layout (confirmed: picks/mlb/ has no picks.json
for 2026-07-05 -- nothing to grade there). This script reads the JIT layout
directly and grades all three tracks per pipeline.md:
    1. Method 1 pick (per model) vs result
    2. Method 2 pick (per model) vs result
    3. Consensus final_unit (per model pair) vs result
It reuses grade_picks.py's leg-grading math unchanged (grade_ml_leg,
grade_totals_leg, fetch_finals) -- money-path grading logic is not duplicated
or reimplemented, only re-driven against a different file layout.

Consensus has no price of its own (it compares model_p/mean_total only, never
market data -- see consensus.py). Per owner decision, consensus legs are graded
using METHOD 1's fire-time price (ml_price / totals_over_price /
totals_under_price), since M1 fires first (T-60).

CLV: closing_odds.json does not exist for this slate (all games were already
Final and off the live odds board by the time this script was written -- see
docs/OPEN_ITEMS.md 2026-07-06 entry). CLV is reported as explicitly unavailable,
never fabricated or approximated.

Read-only: writes nothing under daily/, picks/, or results/. Prints only.

Usage:
    py -3.12 scripts/grade_shadow_run.py --sport mlb --date 2026-07-05
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from grade_picks import fetch_finals, grade_ml_leg, grade_totals_leg, fmt_units, fmt_pct  # noqa: E402

ROSTER = ["kimi", "chatgpt", "opus", "gemini", "deepseek", "qwen", "glm"]
TRACKS = ["m1", "m2", "consensus"]


def load_json(path):
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def game_dirs(root):
    return sorted(
        d for d in os.listdir(root)
        if os.path.isdir(os.path.join(root, d)) and not d.startswith("_")
    )


def consensus_leg_pick(m1_pick, cons_leg, leg_kind):
    """
    Build a synthetic pick dict for grading a consensus leg, using M1's
    fire-time price (see module docstring) but the consensus's own final_unit
    and side/direction. leg_kind is 'ml' or 'totals'.
    """
    if not m1_pick or not cons_leg:
        return None
    final_unit = cons_leg.get("final_unit")
    if final_unit == "PASS" or final_unit is None:
        return None
    if leg_kind == "ml":
        return {
            "side": cons_leg.get("side1"),
            "ml_units": final_unit,
            "ml_price": m1_pick.get("ml_price"),
        }
    else:
        return {
            "totals_side": cons_leg.get("direction1"),
            "totals_units": final_unit,
            "totals_line": m1_pick.get("totals_line"),
            "totals_over_price": m1_pick.get("totals_over_price"),
            "totals_under_price": m1_pick.get("totals_under_price"),
        }


def new_bucket(track, model):
    return {
        "track": track, "model": model,
        "wins": 0, "losses": 0, "pushes": 0,
        "units_risked": 0.0, "units_net": 0.0,
    }


def apply_leg(bucket, result, units, profit):
    bucket["units_risked"] += units
    bucket["units_net"] += profit
    if result == "win":
        bucket["wins"] += 1
    elif result == "loss":
        bucket["losses"] += 1
    elif result == "push":
        bucket["pushes"] += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sport", default="mlb")
    ap.add_argument("--date", required=True)
    args = ap.parse_args()

    root = Path(__file__).parent.parent
    daily_root = root / "daily" / args.sport / args.date
    if not daily_root.exists():
        print(f"ERROR: {daily_root} not found")
        return

    games = game_dirs(str(daily_root))
    print(f"\n{'='*70}")
    print(f"  GRADE SHADOW RUN (3-track)  {args.sport.upper()}  {args.date}")
    print(f"{'='*70}\n")

    print("Step 1: Fetching final scores from MLB Stats API...")
    finals_by_pk = fetch_finals(args.date)
    print(f"  {sum(1 for v in finals_by_pk.values() if v['final'])} final game(s) reported\n")

    games_json_path = root / "data" / args.sport / args.date / "games.json"
    games_by_id = {}
    if games_json_path.exists():
        for g in json.loads(games_json_path.read_text(encoding="utf-8")):
            games_by_id[g["game_id"]] = g

    buckets = {}  # (track, model) -> bucket
    pick_rows = []
    skipped = []
    clv_note_shown = False

    for gid in games:
        gdir = daily_root / gid
        game_meta = games_by_id.get(gid, {})
        mlb_pk = game_meta.get("mlb_game_pk")
        fin = finals_by_pk.get(mlb_pk) if mlb_pk else None
        if not fin or not fin["final"]:
            skipped.append(gid)
            continue
        away_score, home_score = fin["away_score"], fin["home_score"]
        winner = "away" if away_score > home_score else "home"
        total_runs = away_score + home_score

        for model in ROSTER:
            m1 = load_json(gdir / f"{model}_m1_pick.json")
            m2 = load_json(gdir / f"{model}_m2_pick.json")
            cons = load_json(gdir / f"{model}_consensus.json")

            for track, pick in (("m1", m1), ("m2", m2)):
                if pick is None:
                    continue
                bucket = buckets.setdefault((track, model), new_bucket(track, model))
                ml = grade_ml_leg(pick, winner)
                if ml:
                    apply_leg(bucket, *ml)
                tot = grade_totals_leg(pick, {}, total_runs)
                if tot:
                    apply_leg(bucket, *tot)
                pick_rows.append({
                    "gid": gid, "model": model, "track": track,
                    "final": f"{away_score}-{home_score}",
                    "ml": ml, "tot": tot, "clv": "unavailable",
                })

            if cons and m1:
                bucket = buckets.setdefault(("consensus", model), new_bucket("consensus", model))
                degenerate = (model == "qwen")
                ml_pick = consensus_leg_pick(m1, cons.get("ml", {}), "ml")
                ml = grade_ml_leg(ml_pick, winner) if ml_pick else None
                if ml:
                    apply_leg(bucket, *ml)
                tot_pick = consensus_leg_pick(m1, cons.get("totals", {}), "totals")
                tot = grade_totals_leg(tot_pick, {}, total_runs) if tot_pick else None
                if tot:
                    apply_leg(bucket, *tot)
                pick_rows.append({
                    "gid": gid, "model": model, "track": "consensus",
                    "final": f"{away_score}-{home_score}",
                    "ml": ml, "tot": tot, "clv": "unavailable",
                    "degenerate": degenerate,
                })

    if skipped:
        print(f"Step 2: Skipped {len(skipped)} game(s) -- no final score available:")
        for gid in skipped:
            print(f"  [SKIP] {gid}")
        print()

    if not clv_note_shown:
        print("NOTE: CLV unavailable for every row on this slate -- all games were already")
        print("      Final and off TheOddsAPI's live board before closing_odds.json existed")
        print("      for any of them. No line was fabricated or approximated. See")
        print("      docs/OPEN_ITEMS.md (2026-07-06 entry) for the closing-capture gap.\n")

    print("Step 3: Per-pick table\n")
    header = (
        "game_id".ljust(10) + " " + "model".ljust(9) + " " + "track".ljust(10)
        + " final".ljust(8) + " ml_result".ljust(11) + " ml_u".ljust(6)
        + " tot_result".ljust(11) + " tot_u".ljust(6) + " clv"
    )
    print(header)
    print("-" * len(header))
    for r in pick_rows:
        ml_result = r["ml"][0] if r["ml"] else "-"
        ml_u = r["ml"][1] if r["ml"] else "-"
        tot_result = r["tot"][0] if r["tot"] else "-"
        tot_u = r["tot"][1] if r["tot"] else "-"
        tag = " [qwen-degenerate]" if r.get("degenerate") else ""
        print(
            r["gid"][:8].ljust(10) + " " + r["model"].ljust(9) + " " + r["track"].ljust(10)
            + " " + r["final"].ljust(7) + " " + str(ml_result).ljust(10) + " " + str(ml_u).ljust(5)
            + " " + str(tot_result).ljust(10) + " " + str(tot_u).ljust(5) + " " + r["clv"] + tag
        )

    print("\nStep 4: Per-track summary\n")
    for track in TRACKS:
        print(f"--- {track.upper()} ---")
        track_buckets = [b for (t, m), b in buckets.items() if t == track]
        for (t, m), b in sorted(buckets.items()):
            if t != track:
                continue
            record = b["wins"] + b["losses"] + b["pushes"]
            if record == 0:
                continue
            roi = (b["units_net"] / b["units_risked"] * 100) if b["units_risked"] > 0 else None
            tag = " [DEGENERATE: M1==M2, not independent signal]" if (m == "qwen" and t == "consensus") else ""
            print(
                f"  {m:<9} W={b['wins']:>2} L={b['losses']:>2} P={b['pushes']:>2}  "
                f"units_net={fmt_units(b['units_net']):>7}  roi={fmt_pct(roi):>7}{tag}"
            )
        if not any(t == track for t, m in buckets):
            print("  (no graded picks)")
        print()

    # consensus, excluding qwen, aggregate
    cons_ex_qwen = [b for (t, m), b in buckets.items() if t == "consensus" and m != "qwen"]
    if cons_ex_qwen:
        w = sum(b["wins"] for b in cons_ex_qwen)
        l = sum(b["losses"] for b in cons_ex_qwen)
        p = sum(b["pushes"] for b in cons_ex_qwen)
        net = sum(b["units_net"] for b in cons_ex_qwen)
        risked = sum(b["units_risked"] for b in cons_ex_qwen)
        roi = (net / risked * 100) if risked > 0 else None
        print(f"CONSENSUS excl. qwen (independent signal only): W={w} L={l} P={p} "
              f"units_net={fmt_units(net)} roi={fmt_pct(roi)}")

    print(f"\n{'='*70}\n")


if __name__ == "__main__":
    main()
