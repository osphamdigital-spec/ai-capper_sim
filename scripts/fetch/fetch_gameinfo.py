"""
scripts/fetch/fetch_gameinfo.py

Fetch MLB game schedule + consensus pregame odds + weather for a single date.

Endpoint:  GET /scores/json/GamesByDate/{date}
Docs ref:  SportsData.io MLB v3 Scores — GamesByDate

Key fields we are confirming are present:
  GameID, HomeTeamMoneyLine, AwayTeamMoneyLine, OverUnder,
  OverPayout, UnderPayout, ForecastWindSpeed, ForecastWindDirection,
  ForecastTempHigh, HomeTeamStartingPitcher, AwayTeamStartingPitcher, Status

Output saved to:
  data/historical/{season}/{date}/gameinfo.json   (raw, no transforms)

Usage:
  python scripts/fetch/fetch_gameinfo.py --date 2024-08-01
  python scripts/fetch/fetch_gameinfo.py --date 2024-08-01 --season 2024
"""

import argparse
import json
import sys
import time
from pathlib import Path

import requests

# Allow running as  python scripts/fetch/fetch_gameinfo.py  from project root.
# Inserting the project root lets us import from scripts/config.py.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.config import (
    SDIO_API_KEY,
    SDIO_BASE_URL,
    HISTORICAL_DIR,
    RETRY_ATTEMPTS,
    RETRY_BACKOFF_S,
    HTTP_TIMEOUT_S,
)

# ── Key fields we want to confirm are present in the response ──────────────
EXPECTED_FIELDS = [
    "GameID",
    "HomeTeamMoneyLine",
    "AwayTeamMoneyLine",
    "OverUnder",
    "OverPayout",
    "UnderPayout",
    "ForecastWindSpeed",
    "ForecastWindDirection",
    "ForecastTempHigh",
    "HomeTeamStartingPitcher",
    "AwayTeamStartingPitcher",
    "Status",
]


def fetch_with_retry(url: str, headers: dict) -> requests.Response:
    """
    GET url with exponential backoff on 429 (rate-limit) and 500 (server error).
    Raises RuntimeError if all attempts fail.
    """
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT_S)
        except requests.RequestException as exc:
            # Network-level failure (DNS, timeout, connection reset)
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

        # Any other non-200, or final attempt on 429/500 — hard fail
        raise RuntimeError(
            f"HTTP {resp.status_code} from {url}\n{resp.text[:400]}"
        )

    raise RuntimeError("fetch_with_retry: exhausted all attempts")  # unreachable


def save_raw(data: object, out_path: Path) -> None:
    """Write raw JSON to disk, creating parent dirs as needed."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"\n[saved] {out_path}")


def print_schema_sample(games: list[dict]) -> None:
    """
    Print every key from the first game record so we can visually confirm
    the response schema before building the join layer.
    Marks whether each EXPECTED_FIELD is present.
    """
    if not games:
        print("\n[warn] response is empty — no games on this date.")
        return

    game = games[0]
    print(f"\n── Schema sample (first of {len(games)} games) ──────────────────")
    print(f"  {game.get('AwayTeam','?')} @ {game.get('HomeTeam','?')}")
    print(f"  Status: {game.get('Status','?')}")
    print()

    for key, val in game.items():
        marker = "  [OK]" if key in EXPECTED_FIELDS else "      "
        # Truncate long nested values for readability
        display = repr(val) if not isinstance(val, (dict, list)) else f"<{type(val).__name__} len={len(val)}>"
        print(f"{marker}  {key}: {display}")

    print()
    print("── EXPECTED FIELD CHECK ─────────────────────────────────────────")
    for field in EXPECTED_FIELDS:
        status = "PRESENT" if field in game else "MISSING !"
        print(f"  {status:8s}  {field}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch SportsData.io GamesByDate")
    parser.add_argument(
        "--date", required=True,
        help="Game date in US Eastern YYYY-MM-DD (e.g. 2024-08-01)"
    )
    parser.add_argument(
        "--season", default="2024",
        help="MLB season year (default: 2024)"
    )
    args = parser.parse_args()

    if not SDIO_API_KEY:
        sys.exit(
            "[error] SDIO_API_KEY environment variable not set.\n"
            "  PowerShell: $env:SDIO_API_KEY = 'your_key'\n"
            "  Bash:       export SDIO_API_KEY='your_key'"
        )

    url = f"{SDIO_BASE_URL}/scores/json/GamesByDate/{args.date}"
    headers = {"Ocp-Apim-Subscription-Key": SDIO_API_KEY}
    out_path = HISTORICAL_DIR / args.season / args.date / "gameinfo.json"

    print(f"[fetch] {url}")
    print(f"[dest]  {out_path}")

    resp = fetch_with_retry(url, headers)
    data = resp.json()

    # data is a list of game objects
    if not isinstance(data, list):
        # Defensive: some endpoints wrap in a dict on error
        print(f"[warn] unexpected response type: {type(data).__name__}")
        print(repr(data)[:500])
        sys.exit(1)

    save_raw(data, out_path)
    print_schema_sample(data)
    print(f"\n[done] {len(data)} game(s) returned for {args.date}")


if __name__ == "__main__":
    main()
