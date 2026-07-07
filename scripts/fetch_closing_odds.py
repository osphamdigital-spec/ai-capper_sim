#!/usr/bin/env python
"""
scripts/fetch_closing_odds.py  --  closing-line capture (build step 6 of 7)

Fork of fetch_odds.py, narrowed to ONE job: capture the closing line for each
game AFTER first pitch, for CLV (closing line value) grading.

Unlike fetch_odds.py (which writes the whole games.json), this writes a small
per-game file:
    daily/{sport}/{date}/{game_id}/closing_odds.json

Fired post-first-pitch -- either from run_lineup_watcher.py's poll loop (via
a per-game capture window, see CLOSING_CAPTURE_MINS_BEFORE there) or standalone
from the command line. Library calls (fetch_closing_odds()) raise ValueError/
RuntimeError instead of sys.exit() so an embedding caller can catch and
continue; only the CLI __main__ block below converts failures to sys.exit(1).

Source + validation are identical to fetch_odds.py: TheOddsAPI, american odds,
price guard -3000..+3000.

Usage:
    py -3.12 scripts/fetch_closing_odds.py --date 2026-06-24
    py -3.12 scripts/fetch_closing_odds.py --date 2026-06-24 --game-id <gid>
    py -3.12 scripts/fetch_closing_odds.py --sport mlb --date 2026-06-24

Requires ODDS_API_KEY in .env.
"""

import argparse
import json
import os
import statistics
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from tz_util import ET


# ---------------------------------------------------------------------------
# .env loader (stdlib only -- same pattern as fetch_odds.py)
# ---------------------------------------------------------------------------
def _load_dotenv():
    env_path = Path(__file__).parent.parent / ".env"
    if not env_path.exists():
        return
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip())

_load_dotenv()


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SPORT_API_KEYS = {
    "mlb":   "baseball_mlb",
    "nba":   "basketball_nba",
    "nhl":   "icehockey_nhl",
    "nfl":   "americanfootball_nfl",
}
API_BASE  = "https://api.the-odds-api.com/v4"

# Same plausibility guard as fetch_odds.py -- reject corrupt feed prices.
PRICE_MIN = -3000
PRICE_MAX =  3000

# MLB full-name -> abbr (subset needed for closing files; falls back to full name).
MLB_ABBR = {
    "Arizona Diamondbacks": "AZ", "Atlanta Braves": "ATL", "Baltimore Orioles": "BAL",
    "Boston Red Sox": "BOS", "Chicago Cubs": "CHC", "Chicago White Sox": "CHW",
    "Cincinnati Reds": "CIN", "Cleveland Guardians": "CLE", "Colorado Rockies": "COL",
    "Detroit Tigers": "DET", "Houston Astros": "HOU", "Kansas City Royals": "KC",
    "Los Angeles Angels": "LAA", "Los Angeles Dodgers": "LAD", "Miami Marlins": "MIA",
    "Milwaukee Brewers": "MIL", "Minnesota Twins": "MIN", "New York Mets": "NYM",
    "New York Yankees": "NYY", "Oakland Athletics": "OAK", "Athletics": "ATH",
    "Philadelphia Phillies": "PHI", "Pittsburgh Pirates": "PIT", "San Diego Padres": "SD",
    "San Francisco Giants": "SF", "Seattle Mariners": "SEA", "St. Louis Cardinals": "STL",
    "Tampa Bay Rays": "TB", "Texas Rangers": "TEX", "Toronto Blue Jays": "TOR",
    "Washington Nationals": "WAS",
}


# ---------------------------------------------------------------------------
# Helpers (reused verbatim from fetch_odds.py)
# ---------------------------------------------------------------------------
def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_to_et_date(utc_str: str) -> str:
    dt = datetime.fromisoformat(utc_str.replace("Z", "+00:00"))
    return dt.astimezone(ET).strftime("%Y-%m-%d")


def get_abbr(full_name: str) -> str:
    return MLB_ABBR.get(full_name, full_name)


def american_to_decimal(american: int) -> float:
    return (american / 100) + 1.0 if american > 0 else (100 / abs(american)) + 1.0


def decimal_to_american(decimal: float) -> int:
    return round((decimal - 1) * 100) if decimal >= 2.0 else round(-100 / (decimal - 1))


def validate_price(price, team, market, matchup):
    """Reject implausible prices (corrupt feed guard). Same as fetch_odds.py."""
    if price is None:
        return None
    if price < PRICE_MIN or price > PRICE_MAX:
        print(f"  WARNING: implausible price {price} rejected for {team} {market} in {matchup}")
        return None
    return price


def median_american(prices: list):
    if not prices:
        return None
    decimals = [american_to_decimal(p) for p in prices]
    return decimal_to_american(statistics.median(decimals))


def api_get(url: str, params: dict):
    """
    GET TheOddsAPI. Returns (body, headers). Raises RuntimeError on failure --
    never sys.exit(), so a caller embedding this as a library (e.g. the
    watcher's poll loop) can catch and continue instead of the whole process
    dying. The CLI __main__ block below is what turns this back into a
    sys.exit(1) for standalone command-line use.
    """
    full_url = url + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(full_url, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8")
        raise RuntimeError(f"API returned HTTP {e.code}: {body}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"Connection failed -- {e.reason}") from e


# ---------------------------------------------------------------------------
# Parse one event into a compact closing-line record
# ---------------------------------------------------------------------------
def parse_closing(event: dict, sport: str) -> dict:
    """
    Build the closing snapshot for one TheOddsAPI event.
    Consensus = median across books (robust to one stray book). Validated prices only.
    sport is threaded through (never hardcoded) so the record labels the right sport.
    """
    away_name = event["away_team"]
    home_name = event["home_team"]
    matchup   = f"{away_name} @ {home_name}"

    away_ml, home_ml = [], []
    totals, over_p, under_p = [], [], []

    for bk in event.get("bookmakers", []):
        for market in bk.get("markets", []):
            mkey = market["key"]
            if mkey == "h2h":
                for o in market["outcomes"]:
                    p = validate_price(o["price"], o["name"], "moneyline", matchup)
                    if p is None:
                        continue
                    if o["name"] == away_name:
                        away_ml.append(p)
                    elif o["name"] == home_name:
                        home_ml.append(p)
            elif mkey == "totals":
                for o in market["outcomes"]:
                    if o["name"] == "Over":
                        totals.append(o["point"])
                        p = validate_price(o["price"], "Over", "total", matchup)
                        if p is not None:
                            over_p.append(p)
                    elif o["name"] == "Under":
                        p = validate_price(o["price"], "Under", "total", matchup)
                        if p is not None:
                            under_p.append(p)

    record = {
        "game_id":     event["id"],          # TheOddsAPI id == our game_id join key
        "sport":       sport,
        "date_et":     utc_to_et_date(event["commence_time"]),
        "captured_at": now_utc(),
        "away_abbr":   get_abbr(away_name),
        "home_abbr":   get_abbr(home_name),
        "source":      "theoddsapi",
        "moneyline":   None,
        "total":       None,
    }

    if away_ml and home_ml:
        record["moneyline"] = {
            "away": median_american(away_ml),
            "home": median_american(home_ml),
        }
    if totals and over_p and under_p:
        record["total"] = {
            "line":        statistics.median(totals),
            "over_price":  median_american(over_p),
            "under_price": median_american(under_p),
        }
    return record


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def fetch_closing_odds(sport: str = "mlb", date: str = None, game_id: str = None) -> list:
    """
    Capture closing odds for a slate (or one game_id). Returns the list of
    game_ids actually written (whatever TheOddsAPI's current board still has
    for that date) -- callers that need to track what got captured (e.g. the
    watcher's own dedup ledger) use this instead of re-reading the directory.

    Raises ValueError/RuntimeError on failure -- never sys.exit() -- so this
    is safe to call as a library function from a long-running process. The
    __main__ block below converts failures back into sys.exit(1) for CLI use.
    """
    sport = sport.lower()
    if sport not in SPORT_API_KEYS:
        raise ValueError(f"unknown sport '{sport}'. Valid: {list(SPORT_API_KEYS)}")

    api_key = os.environ.get("ODDS_API_KEY")
    if not api_key:
        raise ValueError("ODDS_API_KEY not set (add to .env).")

    target_date = date or datetime.now(ET).strftime("%Y-%m-%d")
    root        = Path(__file__).parent.parent

    print(f"\n{'='*55}")
    print(f"  FETCH CLOSING ODDS  {sport.upper()}  {target_date}")
    if game_id:
        print(f"  Single game: {game_id}")
    print(f"{'='*55}\n")

    # Call TheOddsAPI for the live board (the closing line is the latest board)
    url = f"{API_BASE}/sports/{SPORT_API_KEYS[sport]}/odds"
    params = {
        "apiKey":     api_key,
        "regions":    "us",
        "markets":    "h2h,totals",
        "oddsFormat": "american",
        "dateFormat": "iso",
    }
    print("Step 1: Calling TheOddsAPI for closing board...")
    raw, headers = api_get(url, params)
    remaining = headers.get("x-requests-remaining", "?")
    print(f"  Events: {len(raw)}  |  Credits remaining: {remaining}\n")

    # Filter to slate date (and optionally one game_id)
    written_ids = []
    for event in raw:
        if utc_to_et_date(event["commence_time"]) != target_date:
            continue
        if game_id and event["id"] != game_id:
            continue

        record  = parse_closing(event, sport)
        out_dir = root / "daily" / sport / target_date / record["game_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / "closing_odds.json"

        # Atomic write (temp -> rename)
        tmp = out_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(out_path)

        ml = record["moneyline"]
        ml_s = f"{ml['away']}/{ml['home']}" if ml else "n/a"
        tot  = record["total"]
        tot_s = f"{tot['line']}" if tot else "n/a"
        print(f"  [CLOSE] {record['away_abbr']}@{record['home_abbr']} "
              f"ML {ml_s}  O/U {tot_s}  -> {out_path.relative_to(root)}")
        written_ids.append(record["game_id"])

    print(f"\nDone. Wrote {len(written_ids)} closing_odds.json file(s).\n")
    return written_ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Capture closing odds for CLV grading.")
    parser.add_argument("--date", default=None, help="Slate date YYYY-MM-DD (US ET)")
    parser.add_argument("--sport", default="mlb", help="Sport (default: mlb)")
    parser.add_argument("--game-id", dest="game_id", default=None,
                        help="Capture one game only (omit = all games on slate)")
    args = parser.parse_args()
    try:
        fetch_closing_odds(sport=args.sport, date=args.date, game_id=args.game_id)
    except (ValueError, RuntimeError) as e:
        print(f"ERROR: {e}")
        sys.exit(1)
