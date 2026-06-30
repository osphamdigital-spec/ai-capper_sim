"""
scripts/fetch/fetch_betting_splits.py

Fetch public betting splits — bet percentage and money percentage per outcome.
Used as a sharp/square signal: when public money is heavily on one side
but the line moves the other way, sharp money is on the other side.

Endpoint:  GET /odds/json/GameBettingSplitsByDate/{date}
Docs ref:  SportsData.io MLB v3 Odds — GameBettingSplitsByDate

Key fields confirmed:
  GameID
  BettingMarketSplits[].BettingBetType
  BettingMarketSplits[].BettingSplits[].BettingOutcomeType
  BettingMarketSplits[].BettingSplits[].BetPercentage
  BettingMarketSplits[].BettingSplits[].MoneyPercentage

Output saved to:
  data/historical/{season}/{date}/betting_splits.json  (raw, no transforms)

Usage:
  python scripts/fetch/fetch_betting_splits.py --date 2024-08-01
  python scripts/fetch/fetch_betting_splits.py --date 2024-08-01 --season 2024
"""

import argparse
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.config import (
    SDIO_API_KEY,
    SDIO_BASE_URL,
    HISTORICAL_DIR,
    RETRY_ATTEMPTS,
    RETRY_BACKOFF_S,
    HTTP_TIMEOUT_S,
)

# ── Top-level game object fields ───────────────────────────────────────────
EXPECTED_GAME_FIELDS = ["GameID"]

# ── Fields inside BettingMarketSplits[] ───────────────────────────────────
EXPECTED_MARKET_FIELDS = ["BettingBetType"]

# ── Fields inside BettingSplits[] (nested under each market) ──────────────
EXPECTED_SPLIT_FIELDS = [
    "BettingOutcomeType",
    "BetPercentage",
    "MoneyPercentage",
]


def fetch_with_retry(url: str, headers: dict) -> requests.Response:
    """GET with exponential backoff on 429/500."""
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT_S)
        except requests.RequestException as exc:
            if attempt == RETRY_ATTEMPTS:
                raise RuntimeError(f"Network error after {attempt} attempts: {exc}") from exc
            wait = RETRY_BACKOFF_S[attempt - 1]
            print(f"  [retry {attempt}] network error — waiting {wait}s: {exc}")
            time.sleep(wait)
            continue

        if resp.status_code == 200:
            return resp

        if resp.status_code in (429, 500, 503) and attempt < RETRY_ATTEMPTS:
            wait = RETRY_BACKOFF_S[attempt - 1]
            print(f"  [retry {attempt}] HTTP {resp.status_code} — waiting {wait}s")
            time.sleep(wait)
            continue

        raise RuntimeError(f"HTTP {resp.status_code} from {url}\n{resp.text[:400]}")

    raise RuntimeError("fetch_with_retry: exhausted all attempts")


def save_raw(data: object, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"\n[saved] {out_path}")


def print_schema_sample(games: list[dict]) -> None:
    if not games:
        print("\n[warn] response is empty — no betting split data for this date.")
        return

    game = games[0]
    print(f"\n── Schema sample (first of {len(games)} games) ──────────────────")
    print(f"  GameID: {game.get('GameID','?')}")
    print()

    # Top-level keys
    print("── TOP-LEVEL FIELDS ──────────────────────────────────────────────")
    for key, val in game.items():
        marker = "  [OK]" if key in EXPECTED_GAME_FIELDS else "      "
        if isinstance(val, (dict, list)):
            display = f"<{type(val).__name__} len={len(val)}>"
        else:
            display = repr(val)
        print(f"{marker}  {key}: {display}")

    # Drill into BettingMarketSplits[]
    markets = game.get("BettingMarketSplits") or []
    print(f"\n── BettingMarketSplits[] — {len(markets)} market(s) ─────────────")
    if markets:
        mkt = markets[0]
        print(f"  First market: BettingBetType={mkt.get('BettingBetType','?')}")
        for key, val in mkt.items():
            marker = "  [OK]" if key in EXPECTED_MARKET_FIELDS else "      "
            if isinstance(val, (dict, list)):
                display = f"<{type(val).__name__} len={len(val)}>"
            else:
                display = repr(val)
            print(f"{marker}  {key}: {display}")

        # Drill into BettingSplits[] inside the first market
        splits = mkt.get("BettingSplits") or []
        print(f"\n── BettingSplits[] inside first market — {len(splits)} outcome(s) ─")
        if splits:
            split = splits[0]
            for key, val in split.items():
                marker = "  [OK]" if key in EXPECTED_SPLIT_FIELDS else "      "
                print(f"{marker}  {key}: {repr(val)}")
        else:
            print("  [warn] BettingSplits[] is empty or absent")
    else:
        print("  [warn] BettingMarketSplits[] is empty or absent")

    # Field checks
    print()
    print("── GAME FIELD CHECK ──────────────────────────────────────────────")
    for field in EXPECTED_GAME_FIELDS:
        print(f"  {'PRESENT' if field in game else 'MISSING !':8s}  {field}")

    sample_market = markets[0] if markets else {}
    print()
    print("── MARKET FIELD CHECK ────────────────────────────────────────────")
    for field in EXPECTED_MARKET_FIELDS:
        print(f"  {'PRESENT' if field in sample_market else 'MISSING !':8s}  BettingMarketSplits[].{field}")

    sample_split = (sample_market.get("BettingSplits") or [{}])[0]
    print()
    print("── SPLIT FIELD CHECK ─────────────────────────────────────────────")
    for field in EXPECTED_SPLIT_FIELDS:
        print(f"  {'PRESENT' if field in sample_split else 'MISSING !':8s}  BettingSplits[].{field}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch SportsData.io GameBettingSplitsByDate"
    )
    parser.add_argument("--date", required=True,
                        help="Game date in US Eastern YYYY-MM-DD")
    parser.add_argument("--season", default="2024",
                        help="MLB season year (default: 2024)")
    args = parser.parse_args()

    if not SDIO_API_KEY:
        sys.exit(
            "[error] SDIO_API_KEY not set.\n"
            "  PowerShell: $env:SDIO_API_KEY = 'your_key'\n"
            "  Bash:       export SDIO_API_KEY='your_key'"
        )

    url = f"{SDIO_BASE_URL}/odds/json/GameBettingSplitsByDate/{args.date}"
    headers = {"Ocp-Apim-Subscription-Key": SDIO_API_KEY}
    out_path = HISTORICAL_DIR / args.season / args.date / "betting_splits.json"

    print(f"[fetch] {url}")
    print(f"[dest]  {out_path}")

    resp = fetch_with_retry(url, headers)
    data = resp.json()

    if not isinstance(data, list):
        print(f"[warn] unexpected response type: {type(data).__name__}")
        print(repr(data)[:500])
        sys.exit(1)

    save_raw(data, out_path)
    print_schema_sample(data)
    print(f"\n[done] {len(data)} game record(s) returned for {args.date}")


if __name__ == "__main__":
    main()
