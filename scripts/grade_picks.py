#!/usr/bin/env python
"""
scripts/grade_picks.py  --  grader + leaderboard (build step 6 of 7)

Reads the v3 flat picks file picks/{sport}/{date}/picks.json (written by
run_picks.py), grades each pick's ML and totals legs against the final score
(from the MLB Stats API), computes per-pick units result + CLV, aggregates per
model, writes results/{sport}/{date}/grades.json, and prints a leaderboard.

v3 differs from v2: one flat picks.json (not per-model files), each row carrying
both an ML leg (side/ml_units/ml_price) and a totals leg (totals_side/
totals_units/totals_line). LEAN legs record W/L at 0 units; PASS legs are skipped.

Usage:
    py -3.12 scripts/grade_picks.py --date 2026-06-24
    py -3.12 scripts/grade_picks.py --date 2026-06-24 --model kimi
    py -3.12 scripts/grade_picks.py --date 2026-06-24 --no-clv
"""

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from tz_util import ET
from build_prompt import load_model_roster   # full roster incl. glm

MLB_API_BASE = "https://statsapi.mlb.com/api/v1"

# MLB API final-state mapping (LEARNINGS: "Game Over"/"Completed Early" are also final)
FINAL_STATES = {"Final", "Game Over", "Completed Early"}

# Stake size in units per stake label. LEAN = recorded but 0 units staked.
STAKE = {"3u": 3.0, "1u": 1.0, "LEAN": 0.0}

# Totals price IS captured at fire (run_picks writes totals_over_price/
# totals_under_price onto each pick), and totals_price() prefers it. This default
# is only the last-resort fallback if both the fire price and the games.json
# best-available price are missing -- standard -110 juice.
DEFAULT_TOTALS_PRICE = -110


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def win_profit(price, units: float) -> float:
    """Profit in units for a winning bet. +130 on 1u -> +1.30u; -150 on 1u -> +0.667u."""
    price = float(price)
    if price > 0:
        return round(units * (price / 100.0), 4)
    return round(units * (100.0 / abs(price)), 4)


def american_to_decimal(price) -> float:
    p = float(price)
    return (100.0 / abs(p) + 1.0) if p < 0 else (p / 100.0 + 1.0)


def devig_two_way(price_a, price_b) -> float:
    """Multiplicative devig. Returns implied P(team_a/away wins)."""
    da = american_to_decimal(price_a)
    db = american_to_decimal(price_b)
    return db / (da + db)


def fmt_units(u: float) -> str:
    return f"+{u:.1f}u" if u >= 0 else f"{u:.1f}u"


def fmt_pct(p) -> str:
    if p is None:
        return "--"
    return f"+{p:.1f}%" if p >= 0 else f"{p:.1f}%"


def fmt_clv(c) -> str:
    if c is None:
        return "--"
    return f"+{c:.3f}" if c >= 0 else f"{c:.3f}"


# ---------------------------------------------------------------------------
# MLB API final-score fetch
# ---------------------------------------------------------------------------
def fetch_finals(date: str) -> dict:
    """
    One MLB Stats API schedule call. Returns {gamePk: {away_score, home_score, final}}.
    A game counts as final only when its detailedState is in FINAL_STATES.
    """
    url = (f"{MLB_API_BASE}/schedule?"
           + urllib.parse.urlencode({"sportId": 1, "date": date, "hydrate": "linescore"}))
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"  [WARN] MLB API schedule fetch failed: {e}")
        return {}

    finals = {}
    for block in data.get("dates", []):
        for g in block.get("games", []):
            pk     = g.get("gamePk")
            state  = (g.get("status") or {}).get("detailedState", "")
            teams  = g.get("teams") or {}
            a_sc   = (teams.get("away") or {}).get("score")
            h_sc   = (teams.get("home") or {}).get("score")
            finals[pk] = {
                "away_score": a_sc,
                "home_score": h_sc,
                "final":      state in FINAL_STATES and a_sc is not None and h_sc is not None,
            }
    return finals


def final_from_games_json(game: dict):
    """Fallback: read a final score from the games.json result block, if present."""
    r = game.get("result") or {}
    if r.get("away_score") is not None and r.get("home_score") is not None:
        return r["away_score"], r["home_score"], True
    return None, None, False


# ---------------------------------------------------------------------------
# Closing odds + totals price lookups
# ---------------------------------------------------------------------------
def load_closing(root: Path, sport: str, date: str, game_id: str):
    """Load closing_odds.json for one game, or None if absent."""
    p = root / "daily" / sport / date / game_id / "closing_odds.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def totals_price(pick: dict, game: dict, side: str):
    """
    Totals price for the chosen side, in priority order:
      1. price captured at fire on the pick (totals_over_price / totals_under_price)
      2. games.json best-available totals price (grade-time proxy)
      3. DEFAULT_TOTALS_PRICE (-110)
    """
    fire = pick.get("totals_over_price") if side == "over" else pick.get("totals_under_price")
    if fire is not None:
        return fire
    ba = ((game.get("odds") or {}).get("best_available") or {}).get("total") or {}
    leg = ba.get(side) or {}
    return leg.get("price", DEFAULT_TOTALS_PRICE)


# ---------------------------------------------------------------------------
# Leg graders
# ---------------------------------------------------------------------------
def grade_ml_leg(pick: dict, winner: str):
    """
    Grade the moneyline leg. Returns (result, units, profit) or None if no ML bet.
    LEAN records result at 0 units.
    """
    units_label = pick.get("ml_units")
    side        = pick.get("side")
    price       = pick.get("ml_price")
    if units_label not in STAKE or side not in ("away", "home"):
        return None   # PASS or no side

    units  = STAKE[units_label]
    result = "win" if side == winner else "loss"
    if result == "win" and price is not None:
        profit = win_profit(price, units)
    else:
        profit = -units   # 0.0 for LEAN
    return result, units, round(profit, 4)


def grade_totals_leg(pick: dict, game: dict, total_runs: int):
    """
    Grade the totals leg. Returns (result, units, profit) or None if no totals bet.
    PUSH when the final total lands exactly on the line.
    """
    units_label = pick.get("totals_units")
    side        = pick.get("totals_side")
    line        = pick.get("totals_line")
    if units_label not in STAKE or side not in ("over", "under") or line is None:
        return None

    units = STAKE[units_label]
    if total_runs == line:
        return "push", units, 0.0

    over_hit = total_runs > line
    won      = (side == "over" and over_hit) or (side == "under" and not over_hit)
    result   = "win" if won else "loss"
    if result == "win":
        profit = win_profit(totals_price(pick, game, side), units)
    else:
        profit = -units
    return result, units, round(profit, 4)


def compute_clv(pick: dict, closing: dict):
    """
    CLV = closing_implied_p(side) - fire_implied_p(side). Positive = beat the close.
    Uses the ML leg's chosen side. Returns None if closing ML unavailable.
    """
    side = pick.get("side")
    if side not in ("away", "home") or not closing:
        return None
    cml = closing.get("moneyline")
    if not cml or cml.get("away") is None or cml.get("home") is None:
        return None

    closing_implied_away = devig_two_way(cml["away"], cml["home"])
    closing_side = closing_implied_away if side == "away" else (1.0 - closing_implied_away)

    fire_away = pick.get("implied_p")   # team_a (away) implied at fire
    if fire_away is None:
        return None
    fire_side = fire_away if side == "away" else (1.0 - fire_away)

    return round(closing_side - fire_side, 4)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def grade_picks(sport: str, date: str, only_model: str, no_clv: bool):
    root        = Path(__file__).parent.parent
    picks_path  = root / "picks"  / sport / date / "picks.json"
    games_path  = root / "data"   / sport / date / "games.json"
    results_dir = root / "results" / sport / date

    print(f"\n{'='*60}")
    print(f"  GRADE PICKS  {sport.upper()}  {date}")
    print(f"{'='*60}\n")

    if not picks_path.exists():
        print(f"ERROR: picks.json not found at {picks_path}")
        print("  Run run_picks.py first.")
        sys.exit(1)
    picks = json.loads(picks_path.read_text(encoding="utf-8"))
    if only_model:
        picks = [p for p in picks if p.get("model") == only_model]

    games_by_id = {}
    if games_path.exists():
        for g in json.loads(games_path.read_text(encoding="utf-8")):
            games_by_id[g["game_id"]] = g
    else:
        print(f"  [WARN] games.json not found at {games_path}")

    print("Step 1: Fetching final scores from MLB Stats API...")
    finals_by_pk = fetch_finals(date)
    print(f"  {sum(1 for v in finals_by_pk.values() if v['final'])} final game(s) reported\n")

    graded_at = now_utc()
    stats = {}

    def model_bucket(m):
        return stats.setdefault(m, {
            "model": m, "wins": 0, "losses": 0, "pushes": 0,
            "units_risked": 0.0, "units_net": 0.0,
            "clv_values": [], "graded": [],
        })

    print("Step 2: Grading legs...\n")
    best_bet_row = None

    for pick in picks:
        model   = pick.get("model")
        gid     = pick.get("game_id")
        game    = games_by_id.get(gid)
        bucket  = model_bucket(model)

        # Capture the designated best bet BEFORE any non-final skip, so a best bet
        # whose game has not gone final yet still appears in the footer (its result
        # fills in on a later grading run). Designation happens at pick time, not here.
        if pick.get("best_bet"):
            best_bet_row = pick

        away_score = home_score = None
        is_final   = False
        if game:
            pk = game.get("mlb_game_pk")
            fin = finals_by_pk.get(pk)
            if fin and fin["final"]:
                away_score, home_score, is_final = fin["away_score"], fin["home_score"], True
            else:
                away_score, home_score, is_final = final_from_games_json(game)

        if not is_final:
            print(f"  [SKIP] {model} {gid} -- no final score available")
            continue

        winner     = "away" if away_score > home_score else "home"
        total_runs = away_score + home_score

        clv = None
        if not no_clv:
            closing = load_closing(root, sport, date, gid)
            if closing is None:
                print(f"  [CLV] {model} {gid} -- CLOSING UNAVAILABLE")
            else:
                clv = compute_clv(pick, closing)

        ml = grade_ml_leg(pick, winner)
        ml_result = ml_units_n = ml_profit = None
        if ml:
            ml_result, ml_units_n, ml_profit = ml
            bucket["units_risked"] += ml_units_n
            bucket["units_net"]    += ml_profit
            if ml_result == "win":
                bucket["wins"] += 1
            elif ml_result == "loss":
                bucket["losses"] += 1
            if clv is not None:
                bucket["clv_values"].append(clv)

        tot = grade_totals_leg(pick, game or {}, total_runs)
        tot_result = tot_units_n = tot_profit = None
        if tot:
            tot_result, tot_units_n, tot_profit = tot
            bucket["units_risked"] += tot_units_n
            bucket["units_net"]    += tot_profit
            if tot_result == "win":
                bucket["wins"] += 1
            elif tot_result == "loss":
                bucket["losses"] += 1
            elif tot_result == "push":
                bucket["pushes"] += 1

        graded = {
            "game_id":            gid,
            "away":               pick.get("away"),
            "home":               pick.get("home"),
            "final":              f"{away_score}-{home_score}",
            "side":               pick.get("side"),
            "ml_units":           pick.get("ml_units"),
            "ml_price":           pick.get("ml_price"),
            "ml_result":          ml_result,
            "ml_profit":          ml_profit,
            "totals_side":        pick.get("totals_side"),
            "totals_units":       pick.get("totals_units"),
            "totals_line":        pick.get("totals_line"),
            "totals_result":      tot_result,
            "totals_profit":      tot_profit,
            "clv":                clv,
            "model_p":            pick.get("model_p"),
            "mean_total":         pick.get("mean_total"),
            "winshare":           pick.get("winshare"),
            "dispersion_verdict": pick.get("dispersion_verdict"),
            "gate_used":          pick.get("gate_used"),
            "best_bet":           pick.get("best_bet", False),
        }
        bucket["graded"].append(graded)

        ml_s  = f"ML {pick.get('side')} {pick.get('ml_units')} {ml_result}" if ml else "ML --"
        tot_s = (f"TOT {pick.get('totals_side')} {pick.get('totals_units')} {tot_result}"
                 if tot else "TOT --")
        print(f"  [GRADED] {model} {gid} {away_score}-{home_score} | {ml_s} | {tot_s} | clv={fmt_clv(clv)}")

    for s in stats.values():
        risked = s["units_risked"]
        s["roi_pct"]  = round(s["units_net"] / risked * 100, 2) if risked > 0 else None
        s["avg_clv"]  = (round(sum(s["clv_values"]) / len(s["clv_values"]), 4)
                         if s["clv_values"] else None)
        s["units_net"] = round(s["units_net"], 4)
        s["units_risked"] = round(s["units_risked"], 2)

    results_dir.mkdir(parents=True, exist_ok=True)
    grades_doc = {
        "date":      date,
        "sport":     sport,
        "graded_at": graded_at,
        "models":    {m: {k: v for k, v in s.items() if k != "clv_values"}
                      for m, s in stats.items()},
        "best_bet":  ({
            "model": best_bet_row.get("model"),
            "game_id": best_bet_row.get("game_id"),
            "away": best_bet_row.get("away"),
            "home": best_bet_row.get("home"),
            "side": best_bet_row.get("side"),
            "ml_units": best_bet_row.get("ml_units"),
            "ml_price": best_bet_row.get("ml_price"),
            "totals_side": best_bet_row.get("totals_side"),
            "totals_units": best_bet_row.get("totals_units"),
        } if best_bet_row else None),
    }
    grades_path = results_dir / "grades.json"
    tmp = grades_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(grades_doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(grades_path)
    print(f"\nStep 3: Saved -> {grades_path.relative_to(root)}")

    print_leaderboard(sport, date, stats, best_bet_row, only_model)


def print_leaderboard(sport, date, stats, best_bet_row, only_model):
    """Print the ranked leaderboard. All roster models shown; no-pick models dashed."""
    try:
        roster = sorted(load_model_roster())
    except Exception:
        roster = sorted(stats.keys())
    if only_model:
        roster = [only_model]

    ranked = sorted(
        [s for s in stats.values() if (s["wins"] + s["losses"] + s["pushes"]) > 0],
        key=lambda s: (s["roi_pct"] if s["roi_pct"] is not None else -9999),
        reverse=True,
    )
    ranked_models = [s["model"] for s in ranked]
    no_pick = [m for m in roster if m not in ranked_models]

    print(f"\n{'='*60}")
    print(f"  LEADERBOARD  {sport.upper()}  {date}")
    print(f"{'='*60}")
    print(f"  {'Rank':<5} {'Model':<10} {'W':>3} {'L':>3} {'Units':>7} {'ROI%':>7} {'CLV':>7}")
    print(f"  {'-'*5} {'-'*10} {'-'*3} {'-'*3} {'-'*7} {'-'*7} {'-'*7}")

    rank = 1
    for s in ranked:
        print(f"  {rank:<5} {s['model']:<10} {s['wins']:>3} {s['losses']:>3} "
              f"{fmt_units(s['units_net']):>7} {fmt_pct(s['roi_pct']):>7} {fmt_clv(s['avg_clv']):>7}")
        rank += 1

    for m in no_pick:
        # glm has no API wired yet -> "not yet active". A configured model that simply
        # made no plays on this slate -> "no picks". Kept distinct so a quiet slate on a
        # live model is never misread as a broken config.
        note = "-- not yet active" if m == "glm" else "-- no picks"
        print(f"  {rank:<5} {m:<10} {'--':>3} {'--':>3} {'--':>7} {'--':>7} {'--':>7}  {note}")
        rank += 1

    print(f"{'='*60}")

    # Gate-source tally across every graded pick: "model" = the model's own parsed gate
    # was used; "fallback" = the universal fallback gate (model gate absent/unparseable).
    gate_counts = {}
    for s in stats.values():
        for g in s["graded"]:
            gu = g.get("gate_used", "unknown")
            gate_counts[gu] = gate_counts.get(gu, 0) + 1
    # Render model first, then fallback, then any other labels -- e.g. "6 model / 1 fallback".
    parts = []
    for label in ("model", "fallback"):
        if label in gate_counts:
            parts.append(f"{gate_counts.pop(label)} {label}")
    for label, n in sorted(gate_counts.items()):
        parts.append(f"{n} {label}")
    print(f"  gate: {' / '.join(parts) if parts else 'none'}")

    if best_bet_row:
        bb = best_bet_row
        leg = (f"{bb.get('side')} {bb.get('ml_units')} {bb.get('ml_price')}"
               if bb.get("ml_units") in ("3u", "1u")
               else f"{bb.get('totals_side')} {bb.get('totals_units')}")
        print(f"  BEST BET: {bb.get('model')} {bb.get('away')}@{bb.get('home')} {leg}")
    else:
        print(f"  BEST BET: none designated")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Grade v3 picks and print leaderboard.")
    parser.add_argument("--date", required=True, help="Slate date YYYY-MM-DD (US ET)")
    parser.add_argument("--sport", default="mlb", help="Sport (default: mlb)")
    parser.add_argument("--model", default=None, help="Grade one model only")
    parser.add_argument("--no-clv", dest="no_clv", action="store_true",
                        help="Skip CLV (closing odds not yet captured)")
    args = parser.parse_args()
    grade_picks(sport=args.sport, date=args.date, only_model=args.model, no_clv=args.no_clv)
