#!/usr/bin/env python3
"""
backtest_method1.py  --  Run every model's Method 1 over the backtest dataset.

WHAT THIS DOES
--------------
Takes the dataset built by build_backtest_dataset.py (data/backtest/dataset.json)
and, for every game with a final result, runs each roster model's frozen Method 1
engine through the SAME Layer B path the live runner uses:

    build_fire_payload(game)          # dataset row (+rich prompt inputs) -> contract
      -> model Section 8 fn(payload)     # the model's own scenario table
        -> validate_contract + layer_b_math
          -> build_pick(...)            # ML side + totals side, edges, gate, units

then grades each pick vs the actual outcome (ML side vs ml_winner; totals vs
total_result) and tallies W/L + net units per model, split into staked bets
(3u/1u) vs leans (0u). The math is imported from run_picks.py / run_method1_local.py,
never re-implemented, so backtest and live stay identical.

INPUT ENRICHMENT (--rich, default ON)
-------------------------------------
By default we augment each game with the richer signals parsed straight from that
day's prompt.md (scripts/prompt_inputs.py), which Method 1's scenario logic was
written to use but the flat dataset didn't carry:

    offense.wrc_plus     team wRC+ vs the opposing starter's hand  (was stubbed 100)
    starter.innings_pitched, gb_pct                                 (real)
    park_factor_runs/hr, weather.temp_f                             (real)

Bullpen is intentionally NOT fed: the prompt only lists per-reliever ERA (no relief
FIP, no clean as-of-date relief IP), so any bullpen aggregate would be a weak proxy
that adds noise. It stays neutral-defaulted. Use --no-rich to reproduce the original
thin-input run (runs/game + starter ERA/FIP/hand only).

Pure Python, no network:
    python scripts/backtest_method1.py
    python scripts/backtest_method1.py --no-rich          # original thin baseline
    python scripts/backtest_method1.py --model qwen --verbose
"""

import argparse
import contextlib
import io
import json
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from run_picks import validate_contract, layer_b_math, read_best_odds, build_pick
from run_method1_local import build_fire_payload, load_method1_fn, MODEL_ROSTER
from prompt_inputs import parse_rich


# --------------------------------------------------------------------------
# dataset row (+ rich prompt inputs)  ->  games.json-shaped `game`
# --------------------------------------------------------------------------

def _pf(x):
    return (x / 100.0) if x is not None else None


def row_to_game(r: dict, rich: dict | None) -> dict:
    """
    Build the `game` dict build_fire_payload()/read_best_odds() consume.
    `rich` is the parse_rich() entry for this game (or None for the thin run).
    Real prompt-parsed signals override the flat dataset's neutral placeholders.
    """
    ml_away = r["best_ml_away"] if r.get("best_ml_away") is not None else r.get("ml_away")
    ml_home = r["best_ml_home"] if r.get("best_ml_home") is not None else r.get("ml_home")

    ra = (rich or {}).get("away", {})
    rh = (rich or {}).get("home", {})

    # Park: prefer rich (ratio) else the flat dataset's park_runs/hr integers.
    park = {}
    pr = (rich or {}).get("park_factor_runs")
    ph = (rich or {}).get("park_factor_hr")
    if pr is None and r.get("park_runs") is not None:
        pr = _pf(r["park_runs"])
    if ph is None and r.get("park_hr") is not None:
        ph = _pf(r["park_hr"])
    if pr is not None:
        park["park_factor_runs"] = pr
    if ph is not None:
        park["park_factor_hr"] = ph

    def team(prefix, richside):
        # offense: real wrc_plus (vs opposing hand) when parsed, else neutral.
        t = {"rs_per_game": r.get(f"{prefix}_rs")}
        if richside.get("wrc_plus") is not None:
            t["wrc_plus"] = richside["wrc_plus"]
        return t

    def starter(prefix, richside):
        s = {
            "era":  r.get(f"{prefix}_sp_era"),
            "fip":  r.get(f"{prefix}_sp_fip"),
            "hand": r.get(f"{prefix}_sp_hand"),
        }
        if richside.get("sp_ip") is not None:
            s["innings_pitched"] = richside["sp_ip"]
        if richside.get("sp_gb_pct") is not None:
            s["gb_pct"] = richside["sp_gb_pct"]
        return s

    weather = {"venue": r.get("venue")}
    if (rich or {}).get("temp_f") is not None:
        weather["temp_f"] = rich["temp_f"]

    return {
        "game_id": f"{r['date']}_{r['away']}_{r['home']}",
        "date_et": r["date"],
        "away": {"abbr": r["away"], "name": r["away"]},
        "home": {"abbr": r["home"], "name": r["home"]},
        "context": {
            "team_away": team("away", ra),
            "team_home": team("home", rh),
            "weather": weather,
            "park": park,
            "pitcher_away": starter("away", ra),
            "pitcher_home": starter("home", rh),
            "bullpen_away": {},   # intentionally neutral -- see module docstring
            "bullpen_home": {},
        },
        "odds": {
            "best_available": {
                "moneyline": {"away": {"price": ml_away}, "home": {"price": ml_home}},
                "total": {
                    "over":  {"price": r.get("best_over_price")},
                    "under": {"price": r.get("best_under_price")},
                },
            },
            "current_snapshot": {"total": {"line": r.get("total_line")}},
        },
    }


# --------------------------------------------------------------------------
# Grading + payout
# --------------------------------------------------------------------------

STAKE_UNITS = {"3u": 3.0, "1u": 1.0, "LEAN": 0.0}


def american_profit(stake_units: float, price) -> float:
    if price is None or stake_units == 0:
        return 0.0
    if price > 0:
        return stake_units * price / 100.0
    return stake_units * 100.0 / abs(price)


def grade_leg(pick_side, units, actual, price):
    if pick_side is None or units == "PASS" or actual is None:
        return None, None, 0.0
    bucket = "lean" if units == "LEAN" else "bet"
    if actual == "push":
        return bucket, "P", 0.0
    won = (pick_side == actual)
    stake = STAKE_UNITS[units]
    if won:
        return bucket, "W", american_profit(stake, price)
    return bucket, "L", -stake


def _blank():
    return {"bet_W": 0, "bet_L": 0, "bet_P": 0, "bet_net": 0.0,
            "lean_W": 0, "lean_L": 0, "lean_P": 0, "pass": 0}


def record(tally, wl, bucket, net):
    if bucket is None:
        tally["pass"] += 1
        return
    if bucket == "bet":
        tally[f"bet_{wl}"] += 1
        tally["bet_net"] += net
    else:
        tally[f"lean_{wl}"] += 1


def pct(w, l):
    n = w + l
    return f"{100.0*w/n:5.1f}%" if n else "   -- "


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Backtest every model's Method 1 over the dataset.")
    ap.add_argument("--dataset", default=str(PROJECT_ROOT / "data" / "backtest" / "dataset.json"))
    ap.add_argument("--temp-dir", default=str(PROJECT_ROOT / "temp"),
                    help="dir of <date>/prompt.md slates for --rich inputs")
    ap.add_argument("--model", default=None, help="single model (default: full roster)")
    ap.add_argument("--out", default=str(PROJECT_ROOT / "data" / "backtest" / "method1_results.csv"))
    ap.add_argument("--no-rich", action="store_true", help="thin inputs only (original baseline)")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    rows = json.loads(Path(args.dataset).read_text(encoding="utf-8"))
    graded_rows = [r for r in rows if r.get("total_result") is not None
                   and r.get("ml_winner") in ("away", "home")]
    mode = "THIN (runs/game + starter ERA/FIP/hand)" if args.no_rich else \
           "RICH (+ platoon wRC+, starter IP/GB%, park, temp)"
    print(f"Dataset: {len(rows)} games, {len(graded_rows)} gradeable | inputs: {mode}\n")

    # Rich prompt inputs, parsed once per date (cached).
    temp_dir = Path(args.temp_dir)
    rich_cache = {}

    def rich_for(date, away, home):
        if args.no_rich:
            return None
        if date not in rich_cache:
            pf = temp_dir / date / "prompt.md"
            rich_cache[date] = parse_rich(pf) if pf.exists() else {}
        return rich_cache[date].get((away, home))

    models = [args.model] if args.model else list(MODEL_ROSTER)
    scratch = PROJECT_ROOT / "scripts" / "_m1_scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    fns = {}
    for m in models:
        fn = load_method1_fn(m, scratch)
        if fn is None:
            print(f"[skip] {m}: no loadable Method 1 function")
        else:
            fns[m] = fn
    print()

    ml_tally = defaultdict(_blank)
    tot_tally = defaultdict(_blank)
    errors = defaultdict(int)
    detail = []

    for r in graded_rows:
        rich = rich_for(r["date"], r["away"], r["home"])
        game = row_to_game(r, rich)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                payload = build_fire_payload(game, r["date"])
        except Exception as e:
            errors["_payload"] += 1
            if args.verbose:
                print(f"[payload fail] {game['game_id']}: {e}")
            continue

        odds = read_best_odds(game)
        for m, fn in fns.items():
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    obj = fn(payload)
                    scenarios, _ = validate_contract(obj, game["game_id"])
                    verdict = obj["dispersion_verdict"]
                    math_out = layer_b_math(scenarios)
                    pick = build_pick(game, m, scenarios, verdict, math_out, odds)
            except Exception as e:
                errors[m] += 1
                if args.verbose:
                    print(f"[fn fail] {m} {game['game_id']}: {e}")
                continue

            b, wl, net = grade_leg(pick["side"], pick["ml_units"],
                                   r["ml_winner"], pick["ml_price"])
            record(ml_tally[m], wl, b, net)

            tprice = (pick["totals_over_price"] if pick["totals_side"] == "over"
                      else pick["totals_under_price"])
            tb, twl, tnet = grade_leg(pick["totals_side"], pick["totals_units"],
                                      r["total_result"], tprice)
            record(tot_tally[m], twl, tb, tnet)

            if b or tb:
                detail.append({
                    "date": r["date"], "game": f"{r['away']}@{r['home']}", "model": m,
                    "ml_side": pick["side"], "ml_units": pick["ml_units"],
                    "ml_edge": pick["ml_edge"], "ml_winner": r["ml_winner"],
                    "ml_wl": wl or "", "ml_net": round(net, 3),
                    "tot_side": pick["totals_side"], "tot_units": pick["totals_units"],
                    "tot_edge": pick["totals_edge"], "tot_result": r["total_result"],
                    "tot_wl": twl or "", "tot_net": round(tnet, 3),
                    "model_p": pick["model_p"], "mean_total": pick["mean_total"],
                })

    def line(m, t):
        bw, bl, bp = t["bet_W"], t["bet_L"], t["bet_P"]
        lw, ll = t["lean_W"], t["lean_L"]
        return (f"  {m:9s}  bets {bw:3d}-{bl:3d}"
                f"{('-'+str(bp)) if bp else '   '}  {pct(bw,bl)}  "
                f"net {t['bet_net']:+7.2f}u   |  leans {lw:3d}-{ll:3d} {pct(lw,ll)}")

    print("=" * 78 + "\nMONEYLINE (sides)\n" + "=" * 78)
    for m in models:
        if m in fns:
            print(line(m, ml_tally[m]))
    print("\n" + "=" * 78 + "\nTOTALS (over/under)\n" + "=" * 78)
    for m in models:
        if m in fns:
            print(line(m, tot_tally[m]))

    def pool(tallies):
        agg = _blank()
        for m in models:
            if m in fns:
                for k in agg:
                    agg[k] += tallies[m][k]
        return agg
    print("\n" + "-" * 78)
    print(line("ALL ML", pool(ml_tally)))
    print(line("ALL TOT", pool(tot_tally)))

    if errors:
        print("\nerrors:", dict(errors))

    if detail:
        import csv
        outp = Path(args.out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        with outp.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(detail[0].keys()))
            w.writeheader()
            w.writerows(detail)
        print(f"\nPer-pick detail ({len(detail)} rows) -> {outp}")


if __name__ == "__main__":
    main()
