"""
scripts/fetch/fetch_gameinfoResult.py

Fetch MLB game results with per-sportsbook pregame odds and final scores.
This is the primary CLV (Closing Line Value) data source.

Endpoint:  GET /scores/json/GameInfoResults/{date}
Docs ref:  SportsData.io MLB v3 Scores — GameInfoResults

Key fields confirmed at game level:
  HomeTeamScore, AwayTeamScore, TotalScore, IsClosed

Key fields confirmed inside PregameOdds[] per sportsbook:
  HomeMoneyLine, AwayMoneyLine, OverUnder, OverPayout, UnderPayout,
  OddType, Updated, Unlisted

Output saved to:
  data/historical/{season}/{date}/gameinfo_result.json  (raw, no transforms)

Usage:
  python scripts/fetch/fetch_gameinfoResult.py --date 2024-08-01
  python scripts/fetch/fetch_gameinfoResult.py --date 2024-08-01 --season 2024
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

# ── Fields expected at the top-level game object ──────────────────────────
EXPECTED_GAME_FIELDS = [
    "HomeTeamScore",
    "AwayTeamScore",
    "TotalScore",
    "IsClosed",
]

# ── Fields expected inside each element of PregameOdds[] ──────────────────
EXPECTED_ODDS_FIELDS = [
    "HomeMoneyLine",
    "AwayMoneyLine",
    "OverUnder",
    "OverPayout",
    "UnderPayout",
    "OddType",
    "Updated",
    "Unlisted",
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
        print("\n[warn] response is empty — no games on this date.")
        return

    game = games[0]
    print(f"\n── Schema sample (first of {len(games)} games) ──────────────────")
    print(f"  {game.get('AwayTeam','?')} @ {game.get('HomeTeam','?')}")
    print(f"  IsClosed: {game.get('IsClosed','?')}")
    print()

    print("── GAME-LEVEL FIELDS ─────────────────────────────────────────────")
    for key, val in game.items():
        marker = "  [OK]" if key in EXPECTED_GAME_FIELDS else "      "
        if isinstance(val, (dict, list)):
            display = f"<{type(val).__name__} len={len(val)}>"
        else:
            display = repr(val)
        print(f"{marker}  {key}: {display}")

    # Drill into PregameOdds — this is the CLV source
    pregame = game.get("PregameOdds") or []
    print(f"\n── PregameOdds[] — {len(pregame)} sportsbook record(s) ──────────")
    if pregame:
        odds_rec = pregame[0]
        print(f"  First record (OddType={odds_rec.get('OddType','?')}):")
        for key, val in odds_rec.items():
            marker = "  [OK]" if key in EXPECTED_ODDS_FIELDS else "      "
            print(f"{marker}  {key}: {repr(val)}")
    else:
        print("  [warn] PregameOdds[] is empty or absent")

    # Expected field check
    print()
    print("── GAME FIELD CHECK ──────────────────────────────────────────────")
    for field in EXPECTED_GAME_FIELDS:
        print(f"  {'PRESENT' if field in game else 'MISSING !':8s}  {field}")

    print()
    print("── PREGAME ODDS FIELD CHECK ──────────────────────────────────────")
    sample_odds = pregame[0] if pregame else {}
    for field in EXPECTED_ODDS_FIELDS:
        print(f"  {'PRESENT' if field in sample_odds else 'MISSING !':8s}  {field}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch SportsData.io GameInfoResults")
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

    url = f"{SDIO_BASE_URL}/scores/json/GameInfoResults/{args.date}"
    headers = {"Ocp-Apim-Subscription-Key": SDIO_API_KEY}
    out_path = HISTORICAL_DIR / args.season / args.date / "gameinfo_result.json"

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
    print(f"\n[done] {len(data)} game(s) returned for {args.date}")


if __name__ == "__main__":
    main()
