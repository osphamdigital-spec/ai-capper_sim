#!/usr/bin/env python3
"""
qwen_oos.py  --  Out-of-sample / robustness check on qwen's Method 1 ML edge.

Reads the per-pick detail written by backtest_method1.py (method1_results.csv)
and stress-tests whether qwen's moneyline profit is real signal or variance.

qwen's Method 1 function is FIXED (nothing is fitted), so "out-of-sample" here
means: does the edge survive being sliced into independent subsets it had no way
to tune to? Three tests:

  1. TIME SPLIT   -- first half of dates vs second half. A real edge shows up in
                     BOTH halves; variance concentrates in one.
  2. INTERLEAVE   -- odd- vs even-indexed bets (a second independent partition).
  3. BOOTSTRAP    -- resample the per-bet unit outcomes 10k times; if the 5th
                     percentile of total net units is > 0, the profit is unlikely
                     to be luck.
  4. EDGE BUCKETS -- win% and ROI by qwen's own edge size. If the model is truly
                     handicapping, bigger edges should win more; a flat/backwards
                     curve means the edge number is noise even if the total is +.

Only staked bets (3u/1u) count; leans (0u) and passes are excluded.

    python scripts/qwen_oos.py
    python scripts/qwen_oos.py --model qwen --csv data/backtest/method1_results.csv
"""

import argparse
import csv
import random
from pathlib import Path
from statistics import mean

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load(csv_path, model):
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    bets = []
    for r in rows:
        if r["model"] != model:
            continue
        if r["ml_units"] not in ("3u", "1u"):
            continue
        if r["ml_wl"] not in ("W", "L"):
            continue
        bets.append({
            "date": r["date"],
            "game": r["game"],
            "units": 3.0 if r["ml_units"] == "3u" else 1.0,
            "edge": float(r["ml_edge"]),
            "wl": r["ml_wl"],
            "net": float(r["ml_net"]),
        })
    bets.sort(key=lambda b: (b["date"], b["game"]))
    return bets


def summ(bets):
    if not bets:
        return "  (no bets)"
    w = sum(1 for b in bets if b["wl"] == "W")
    l = len(bets) - w
    staked = sum(b["units"] for b in bets)
    net = sum(b["net"] for b in bets)
    roi = 100.0 * net / staked if staked else 0.0
    return (f"  n={len(bets):3d}  {w}-{l}  {100.0*w/len(bets):4.1f}%  "
            f"net {net:+7.2f}u  staked {staked:5.1f}u  ROI {roi:+5.1f}%")


def bootstrap(bets, iters=10000, seed=1):
    rng = random.Random(seed)
    nets = [b["net"] for b in bets]
    n = len(nets)
    totals = []
    for _ in range(iters):
        totals.append(sum(nets[rng.randrange(n)] for _ in range(n)))
    totals.sort()
    p05 = totals[int(0.05 * iters)]
    p50 = totals[int(0.50 * iters)]
    p95 = totals[int(0.95 * iters)]
    frac_pos = sum(1 for t in totals if t > 0) / iters
    return p05, p50, p95, frac_pos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(PROJECT_ROOT / "data" / "backtest" / "method1_results.csv"))
    ap.add_argument("--model", default="qwen")
    args = ap.parse_args()

    bets = load(args.csv, args.model)
    if not bets:
        print(f"No staked ML bets for {args.model} in {args.csv}")
        return

    print(f"=== {args.model} moneyline out-of-sample check ===")
    print(f"span {bets[0]['date']} -> {bets[-1]['date']}\n")

    print("OVERALL"); print(summ(bets))

    # 1. time split
    dates = sorted({b["date"] for b in bets})
    mid = dates[len(dates) // 2]
    first = [b for b in bets if b["date"] < mid]
    second = [b for b in bets if b["date"] >= mid]
    print(f"\nTIME SPLIT  (cut at {mid})")
    print(" first half "); print(summ(first))
    print(" second half"); print(summ(second))

    # 2. interleave
    odd = bets[1::2]
    even = bets[0::2]
    print("\nINTERLEAVE (independent partition)")
    print(" even idx"); print(summ(even))
    print(" odd  idx"); print(summ(odd))

    # 3. bootstrap
    p05, p50, p95, fpos = bootstrap(bets)
    print("\nBOOTSTRAP (10k resamples of net units)")
    print(f"  median {p50:+7.2f}u   90% CI [{p05:+.2f}, {p95:+.2f}]u   "
          f"P(profit) {100*fpos:4.1f}%")
    verdict = "SURVIVES (CI lower bound > 0)" if p05 > 0 else \
              "NOT SIGNIFICANT (CI includes 0)"
    print(f"  -> {verdict}")

    # 4. edge buckets
    print("\nEDGE BUCKETS (does bigger edge win more?)")
    edges = [(0, 4), (4, 6), (6, 9), (9, 13), (13, 999)]
    for lo, hi in edges:
        b = [x for x in bets if lo <= x["edge"] < hi]
        label = f"{lo:>2}-{hi if hi < 999 else '+':>3} pts"
        print(f"  edge {label:9s}{summ(b)}")

    print("\nNOTE: qwen's function is fixed (not fitted), so passing these means the")
    print("edge is stable across partitions -- necessary evidence, not a live guarantee.")
    print("The real proof is forward capture on unseen days.")


if __name__ == "__main__":
    main()
