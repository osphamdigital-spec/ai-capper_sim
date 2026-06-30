#!/usr/bin/env python
"""
scripts/build_calibration.py  --  post-mortem / calibration producer (build step 7 of 7)

After grading, this produces a RAW per-bucket performance block for each model so the
model can self-detect patterns (e.g. a favorite bias) and decide -- on its own -- whether
to re-author its method doc. It is the LAST build step.

CRITICAL DESIGN RULES (from docs/CLAUDE.md -- non-negotiable):
  - RAW NUMBERS ONLY. No verdicts, no "fix your X", no named leaks, no instructions.
  - Each model sees ONLY its own numbers. No cross-model leakage.
  - Integrity gate: counts.games == 0 -> skip entirely (anti-fabrication; never
    synthesize numbers to fill a block).
  - Minimum-sample gate: require >= 20 graded bets before injecting a block (below that
    the numbers are too noisy to be real signal).
  - Reads graded history one slate behind by design; a missing grades file for a date in
    the window is skipped gracefully, never a crash.

This step PRODUCES calibration blocks. It does NOT call any model API and does NOT
re-author anything -- re-authoring is a separate, manually-triggered step
(see docs/REAUTHORING_PROMPT.md). The boundary is deliberate.

Usage:
    py -3.12 scripts/build_calibration.py --date 2026-06-24
    py -3.12 scripts/build_calibration.py --date 2026-06-24 --model deepseek
    py -3.12 scripts/build_calibration.py --date 2026-06-24 --lookback 10
    py -3.12 scripts/build_calibration.py --date 2026-06-24 --dry-run

Reads:
    results/{sport}/{date}/grades.json   (one per slate, across the lookback window)
    docs/model_roster.md                 (active roster, via build_prompt.load_model_roster)

Writes (unless --dry-run):
    docs/methods/calibration/{model}_calibration_{date}.txt   (one per model per slate)
"""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_prompt import load_model_roster   # active roster incl. glm

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
# Minimum graded bets before a calibration block is emitted (noise floor).
MIN_SAMPLE = 20

# Stake size in units per label -- mirrors grade_picks.STAKE. LEAN stakes 0 units.
STAKE = {"3u": 3.0, "1u": 1.0, "LEAN": 0.0}

# ML price-implied buckets (chosen-side implied probability, vig-inclusive).
#   heavy favorite : implied > 0.65
#   middle         : 0.45 <= implied <= 0.65
#   underdog       : implied < 0.45
HEAVY_FAV_MIN = 0.65
UNDERDOG_MAX  = 0.45


# ---------------------------------------------------------------------------
# Small formatters (ASCII-only output; never fabricate -- "na" when undefined)
# ---------------------------------------------------------------------------
def fmt_units(u: float) -> str:
    """Signed units, one decimal: +3.2u / -1.0u."""
    return f"+{u:.1f}u" if u >= 0 else f"{u:.1f}u"


def fmt_roi(units_net: float, units_risked: float) -> str:
    """ROI% over risked units; 'na' when nothing was risked (e.g. all-LEAN bucket)."""
    if units_risked <= 0:
        return "na"
    roi = units_net / units_risked * 100.0
    return f"+{roi:.1f}%" if roi >= 0 else f"{roi:.1f}%"


def fmt_winshare(wins: int, n: int) -> str:
    """W / graded as a 0-1 share; 'na' when the bucket is empty."""
    if n <= 0:
        return "na"
    return f"{wins / n:.3f}"


def fmt_clv(clv_values: list) -> str:
    """Average CLV over entries that have a CLV; 'na' when none do."""
    vals = [c for c in clv_values if c is not None]
    if not vals:
        return "na"
    avg = sum(vals) / len(vals)
    return f"+{avg:.3f}" if avg >= 0 else f"{avg:.3f}"


# ---------------------------------------------------------------------------
# Price -> chosen-side implied probability (vig-inclusive)
# ---------------------------------------------------------------------------
def chosen_side_implied(american_price) -> float:
    """
    Implied win probability of the side actually bet, from its American price.
    This is the raw (vig-inclusive) price-implied probability -- it captures exactly
    'how big a favorite/underdog was the side I took', which is what we bucket on.

    -150 -> 0.600 (favorite);  +200 -> 0.333 (underdog);  -110 -> 0.524 (pick'em-ish).
    """
    p = float(american_price)
    if p > 0:
        return 100.0 / (p + 100.0)
    return abs(p) / (abs(p) + 100.0)


def bucket_for(implied: float) -> str:
    """Map a chosen-side implied probability to its price bucket label."""
    if implied > HEAVY_FAV_MIN:
        return "heavy_fav"
    if implied < UNDERDOG_MAX:
        return "underdog"
    return "middle"


# ---------------------------------------------------------------------------
# Date window
# ---------------------------------------------------------------------------
def window_dates(end_date: str, lookback: int) -> list:
    """
    The list of slate dates to aggregate: the `lookback` calendar days ending at
    (and including) end_date, oldest first. Dates are US-Eastern slate dates -- the
    caller passes the canonical slate date, we never compute it from local time here.
    """
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    days = [end - timedelta(days=i) for i in range(lookback)]
    return [d.strftime("%Y-%m-%d") for d in sorted(days)]


def load_grades(root: Path, sport: str, date: str):
    """Load one slate's grades.json, or None if the file is absent/unreadable."""
    p = root / "results" / sport / date / "grades.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Aggregation -- per model, across the window. STRICT per-model isolation:
# a model's accumulator is fed ONLY from that same model's graded entries.
# ---------------------------------------------------------------------------
def new_leg_bucket() -> dict:
    """An empty per-bucket accumulator for one set of graded legs."""
    return {"n": 0, "wins": 0, "losses": 0, "pushes": 0,
            "units_net": 0.0, "units_risked": 0.0, "clv": []}


def add_leg(bucket: dict, result: str, units_label: str, profit, clv) -> None:
    """Fold one graded leg into a bucket accumulator (raw tallies only)."""
    bucket["n"] += 1
    if result == "win":
        bucket["wins"] += 1
    elif result == "loss":
        bucket["losses"] += 1
    elif result == "push":
        bucket["pushes"] += 1
    stake = STAKE.get(units_label, 0.0)
    bucket["units_risked"] += stake
    bucket["units_net"]    += float(profit) if profit is not None else 0.0
    bucket["clv"].append(clv)


def aggregate_model(graded_lists: list) -> dict:
    """
    Build one model's calibration tallies from a list of its `graded` arrays
    (one array per slate in the window). Returns the bucket structure + total count.

    ML legs are bucketed by chosen-side price-implied probability. Totals legs are
    split into over/under plus an overall accumulator.
    """
    ml = {"heavy_fav": new_leg_bucket(),
          "middle":    new_leg_bucket(),
          "underdog":  new_leg_bucket()}
    totals_overall = new_leg_bucket()
    totals_side    = {"over": new_leg_bucket(), "under": new_leg_bucket()}

    total_bets = 0

    for graded in graded_lists:
        for g in graded:
            # --- ML leg: only count a leg that was actually graded W/L ---
            ml_result = g.get("ml_result")
            side      = g.get("side")
            price     = g.get("ml_price")
            if ml_result in ("win", "loss") and side in ("away", "home") and price is not None:
                b = ml[bucket_for(chosen_side_implied(price))]
                add_leg(b, ml_result, g.get("ml_units"), g.get("ml_profit"), g.get("clv"))
                total_bets += 1

            # --- Totals leg: graded W/L/PUSH ---
            tot_result = g.get("totals_result")
            tside      = g.get("totals_side")
            if tot_result in ("win", "loss", "push") and tside in ("over", "under"):
                # CLV is ML-only in this system, so totals carry no clv (None -> 'na').
                add_leg(totals_overall, tot_result, g.get("totals_units"),
                        g.get("totals_profit"), None)
                add_leg(totals_side[tside], tot_result, g.get("totals_units"),
                        g.get("totals_profit"), None)
                total_bets += 1

    return {"ml": ml, "totals_overall": totals_overall,
            "totals_side": totals_side, "total_bets": total_bets}


# ---------------------------------------------------------------------------
# Block rendering -- a plain, labeled numeric table. NO prose, NO verdicts.
# ---------------------------------------------------------------------------
def _leg_line(label: str, b: dict) -> str:
    """One rendered bucket row: 'label: n=.. record=W-L winshare=.. units=.. roi=..% clv=..'."""
    return (f"  {label:<18} n={b['n']} record={b['wins']}-{b['losses']} "
            f"winshare={fmt_winshare(b['wins'], b['n'])} "
            f"units={fmt_units(b['units_net'])} "
            f"roi={fmt_roi(b['units_net'], b['units_risked'])} "
            f"clv={fmt_clv(b['clv'])}")


def render_block(model: str, agg: dict, n_slates: int, date_range: str) -> str:
    """
    Render the calibration block for one model. Numbers only -- the model decides what,
    if anything, to change. The producer states no opinion.
    """
    ml = agg["ml"]
    lines = []
    lines.append(f"CALIBRATION DATA -- {model} -- last {n_slates} slates ({date_range})")
    lines.append(f"Sample: {agg['total_bets']} graded bets")
    lines.append("ML by price bucket:")
    lines.append(_leg_line("heavy_fav (>65%):", ml["heavy_fav"]))
    lines.append(_leg_line("middle (45-65%):",  ml["middle"]))
    lines.append(_leg_line("underdog (<45%):",  ml["underdog"]))
    lines.append("Totals:")
    lines.append(_leg_line("overall:", agg["totals_overall"]))
    # over/under sub-lines only when that side actually has graded bets ("if meaningful").
    for side in ("over", "under"):
        if agg["totals_side"][side]["n"] > 0:
            lines.append(_leg_line(f"{side}:", agg["totals_side"][side]))
    lines.append("(end of data)")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Atomic write
# ---------------------------------------------------------------------------
def write_block_atomic(path: Path, text: str) -> None:
    """Write a calibration block atomically (temp -> rename). UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Method 2 calibration -- raw per-verdict-bucket numbers, shadow-mode focus.
#
# DESIGN RULES (same as Method 1 calibration):
#   - RAW NUMBERS ONLY. No verdicts, no flags, no "M2 is working / not working."
#   - Each model sees ONLY its own numbers. No cross-model leakage.
#   - n==0 or n < MIN_SAMPLE -> skip entirely (same noise-floor gate).
#   - Missing m2_lineup_verdict on a graded entry -> skip that entry silently.
#
# WHAT IS MEASURED:
#   Per m2_lineup_verdict bucket (OK / CAP / PASS):
#     n, W-L record, winshare, units_net at pre_m2 tier (actual live result), and
#     units_net the pick WOULD have scored at post_m2 tier (the shadow counterfactual).
#   data_coverage summary per bucket: mean hitters_resolved, count of picks where
#     key_sources_missing was non-empty.  Surfaces "OK from no data" vs "OK from data".
# ---------------------------------------------------------------------------

# STAKE table for the counterfactual post_m2 unit scaling.
# If pre_m2 staked X units and the result profit was P, then the post_m2
# hypothetical profit is P * (STAKE[post] / STAKE[pre]) -- works for 3u->1u,
# 3u->PASS (0 stake = killed), 1u->PASS.
M2_STAKE = {"3u": 3.0, "1u": 1.0, "LEAN": 0.0, "PASS": 0.0}


def _m2_hypothetical_profit(actual_profit, pre_label: str, post_label: str) -> float:
    """
    Scale actual ML profit from the pre-M2 stake to what it would have been
    at the post-M2 stake.  A killed pick (post=PASS) earns 0.
    """
    pre_stake  = M2_STAKE.get(pre_label,  0.0)
    post_stake = M2_STAKE.get(post_label, 0.0)
    if actual_profit is None or pre_stake <= 0:
        return 0.0
    return float(actual_profit) * post_stake / pre_stake


def new_m2_bucket() -> dict:
    """Empty accumulator for one m2_lineup_verdict bucket."""
    return {
        "n": 0, "wins": 0, "losses": 0,
        "units_pre":  0.0,   # sum of actual ML profit at pre_m2 tier
        "units_post": 0.0,   # sum of hypothetical ML profit at post_m2 tier
        "risked_pre":  0.0,
        "risked_post": 0.0,
        "hitters_resolved": [],  # list of ints for mean
        "missing_sources":  0,   # count of picks where key_sources_missing is non-empty
    }


def aggregate_model_m2(graded_lists: list) -> dict:
    """
    Build one model's M2 calibration tallies from its graded arrays.

    Reads from each graded entry:
      m2_lineup_verdict, pre_m2_ml_units, post_m2_ml_units,
      ml_result, ml_profit, m2_data_coverage.
    Entries without m2_lineup_verdict are skipped (pre-M2 picks or glm).
    """
    buckets = {v: new_m2_bucket() for v in ("OK", "CAP", "PASS")}
    total_m2 = 0

    for graded in graded_lists:
        for g in graded:
            verdict = g.get("m2_lineup_verdict")
            if verdict not in ("OK", "CAP", "PASS"):
                continue   # pre-M2 pick or missing field; skip
            ml_result = g.get("ml_result")
            if ml_result not in ("win", "loss"):
                continue   # no graded ML leg to measure

            pre  = g.get("pre_m2_ml_units",  "PASS")
            post = g.get("post_m2_ml_units", "PASS")
            profit = g.get("ml_profit")

            b = buckets[verdict]
            b["n"] += 1
            if ml_result == "win":
                b["wins"]   += 1
            else:
                b["losses"] += 1

            # Pre-M2 (actual live result — shadow mode didn't change the stake)
            b["units_pre"]  += float(profit) if profit is not None else 0.0
            b["risked_pre"] += M2_STAKE.get(pre, 0.0)

            # Post-M2 (hypothetical counterfactual)
            hyp = _m2_hypothetical_profit(profit, pre, post)
            b["units_post"]  += hyp
            b["risked_post"] += M2_STAKE.get(post, 0.0)

            # data_coverage summary
            cov = g.get("m2_data_coverage") or {}
            hr  = cov.get("hitters_resolved")
            if hr is not None:
                b["hitters_resolved"].append(int(hr))
            if cov.get("key_sources_missing"):
                b["missing_sources"] += 1

            total_m2 += 1

    return {"buckets": buckets, "total_m2": total_m2}


def render_m2_block(model: str, agg: dict, n_slates: int, date_range: str) -> str:
    """
    Render the Method 2 shadow-mode calibration block for one model.
    Numbers only -- model decides what, if anything, to change.
    """
    lines = []
    lines.append(f"METHOD 2 SHADOW DATA -- {model} -- last {n_slates} slates ({date_range})")
    lines.append(f"Sample: {agg['total_m2']} ML legs with m2_lineup_verdict")
    lines.append("By m2_lineup_verdict bucket:")

    for label in ("OK", "CAP", "PASS"):
        b = agg["buckets"][label]
        n = b["n"]
        if n == 0:
            lines.append(f"  {label:<6}  n=0")
            continue

        # Win-loss record and winshare (same formatters as M1)
        record = f"{b['wins']}-{b['losses']}"
        ws     = fmt_winshare(b["wins"], n)

        # Pre-M2: actual live units (shadow = pre is what was really bet)
        u_pre  = fmt_units(b["units_pre"])
        roi_pre = fmt_roi(b["units_pre"], b["risked_pre"])

        # Post-M2: counterfactual -- what would units have been if M2 demote had applied
        u_post   = fmt_units(b["units_post"])
        roi_post = fmt_roi(b["units_post"], b["risked_post"])

        # data_coverage summary
        hr_vals = b["hitters_resolved"]
        mean_hr = f"{sum(hr_vals)/len(hr_vals):.1f}" if hr_vals else "na"
        miss    = b["missing_sources"]

        lines.append(
            f"  {label:<6}  n={n} record={record} winshare={ws} "
            f"units_pre={u_pre} roi_pre={roi_pre} "
            f"units_post={u_post} roi_post={roi_post} "
            f"mean_hitters_resolved={mean_hr} picks_missing_sources={miss}"
        )

    lines.append("(end of M2 data)")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def build_calibration(sport: str, date: str, only_model: str,
                      lookback: int, dry_run: bool) -> None:
    root      = Path(__file__).parent.parent
    out_dir   = root / "docs" / "methods" / "calibration"
    dates     = window_dates(date, lookback)

    mode = "  *** DRY-RUN -- nothing written ***" if dry_run else ""
    print(f"\n{'='*60}")
    print(f"  BUILD CALIBRATION  {sport.upper()}  {date}  (lookback {lookback}d)")
    if mode:
        print(mode)
    print(f"{'='*60}\n")

    # --- Load every available grades file in the window (date-major scan) ---
    # A missing file is logged ONCE here (it covers all models for that date), not
    # once per model -- and never crashes the run.
    grades_by_date = {}
    for d in dates:
        doc = load_grades(root, sport, d)
        if doc is None:
            print(f"[SKIP]   grades file missing for {d} -- skipped")
            continue
        grades_by_date[d] = doc

    present_dates = sorted(grades_by_date.keys())
    n_slates      = len(present_dates)
    date_range    = f"{present_dates[0]}..{present_dates[-1]}" if present_dates else "none"
    print(f"\n  {n_slates} grades file(s) found in window "
          f"({date_range if present_dates else 'none'})\n")

    # --- Determine which models to process ---
    try:
        roster = sorted(load_model_roster())
    except Exception as e:
        print(f"[WARN] could not load roster ({e}); using models seen in grades.")
        roster = sorted({m for doc in grades_by_date.values()
                         for m in (doc.get("models") or {})})
    if only_model:
        roster = [only_model]

    # --- Per model: aggregate ONLY that model's graded entries, gate, emit ---
    for model in roster:
        # Collect this model's graded arrays across the window (isolation point:
        # we read grades_by_date[d]["models"][model] and nothing from other models).
        graded_lists = []
        for d in present_dates:
            mblock = (grades_by_date[d].get("models") or {}).get(model)
            if mblock:
                graded_lists.append(mblock.get("graded") or [])

        agg = aggregate_model(graded_lists)
        n   = agg["total_bets"]

        # Integrity gate: no graded games at all -> skip, never synthesize.
        if n == 0:
            print(f"[SKIP]   {model} -- no graded games in window -- no block")
            continue

        # Minimum-sample gate: below the noise floor -> skip.
        if n < MIN_SAMPLE:
            print(f"[SKIP]   {model} -- only {n} bets (< {MIN_SAMPLE} min) -- no block")
            continue

        block = render_block(model, agg, n_slates, date_range)

        # --- Method 2 shadow block (appended to the same calibration file) ---
        # Same discipline: raw numbers only, no verdicts, per-model isolation.
        # Skipped gracefully when no picks have m2_lineup_verdict (pre-M2 slates).
        m2_agg = aggregate_model_m2(graded_lists)
        m2_block = ""
        if m2_agg["total_m2"] == 0:
            print(f"[CALIB]  {model} -- no M2 picks in window -- M2 block skipped")
        elif m2_agg["total_m2"] < MIN_SAMPLE:
            print(f"[CALIB]  {model} -- only {m2_agg['total_m2']} M2 picks "
                  f"(< {MIN_SAMPLE} min) -- M2 block skipped")
        else:
            m2_block = "\n" + render_m2_block(model, m2_agg, n_slates, date_range)

        full_block = block + m2_block

        if dry_run:
            print(f"[CALIB]  {model} -- {n} bets over {n_slates} slates -> block (dry-run, not written)")
            print("-" * 60)
            print(full_block, end="")
            print("-" * 60 + "\n")
        else:
            out_path = out_dir / f"{model}_calibration_{date}.txt"
            write_block_atomic(out_path, full_block)
            print(f"[CALIB]  {model} -- {n} bets over {n_slates} slates -> "
                  f"{out_path.relative_to(root)}")

    print(f"\n{'='*60}")
    print(f"  CALIBRATION COMPLETE  {sport.upper()}  {date}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Produce RAW per-bucket calibration blocks (no API, no verdicts)."
    )
    parser.add_argument("--date", required=True, help="Slate just graded, YYYY-MM-DD (US ET)")
    parser.add_argument("--sport", default="mlb", help="Sport (default: mlb)")
    parser.add_argument("--model", default=None, help="One model only (omit = all roster)")
    parser.add_argument("--lookback", type=int, default=10,
                        help="Days of graded history to aggregate (default: 10)")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                        help="Compute + print blocks; write nothing, call no API")
    args = parser.parse_args()
    build_calibration(sport=args.sport, date=args.date, only_model=args.model,
                      lookback=args.lookback, dry_run=args.dry_run)
