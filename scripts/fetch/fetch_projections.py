"""
scripts/fetch/fetch_projections.py

Fetch per-player projected stats for all players with game appearances on a date.
Used for pitcher quality metrics and lineup strength that feed into the
scenario engine (xFIP, WHIP, K/9, BB/9, wOBA, ISO, etc.).

Endpoint:  GET /projections/json/PlayerGameProjectionStatsByDate/{date}
Docs ref:  SportsData.io MLB v3 Projections — PlayerGameProjectionStatsByDate

Key fields confirmed:
  PlayerID, Name, Team, Position, Started, BattingOrder,
  EarnedRunAverage, WalksHitsPerInningsPitched, FieldingIndependentPitching,
  IsolatedPower, WeightedOnBasePercentage,
  PitchingStrikeoutsPerNineInnings, PitchingWalksPerNineInnings,
  PitchingGroundOuts, PitchingFlyOuts, PitchingHomeRuns,
  InningsPitchedDecimal

Output saved to:
  data/historical/{season}/{date}/projections.json  (raw, no transforms)

Usage:
  python scripts/fetch/fetch_projections.py --date 2024-08-01
  python scripts/fetch/fetch_projections.py --date 2024-08-01 --season 2024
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

# ── All expected fields in a player projection record ─────────────────────
EXPECTED_FIELDS = [
    "PlayerID",
    "Name",
    "Team",
    "Position",
    "Started",
    "BattingOrder",
    "EarnedRunAverage",
    "WalksHitsPerInningsPitched",
    "FieldingIndependentPitching",
    "IsolatedPower",
    "WeightedOnBasePercentage",
    "PitchingStrikeoutsPerNineInnings",
    "PitchingWalksPerNineInnings",
    "PitchingGroundOuts",
    "PitchingFlyOuts",
    "PitchingHomeRuns",
    "InningsPitchedDecimal",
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


def print_schema_sample(players: list[dict]) -> None:
    if not players:
        print("\n[warn] response is empty — no projections on this date.")
        return

    # Show a starting pitcher sample if available (more fields populated)
    sp_sample = next(
        (p for p in players if p.get("Started") == 1 or p.get("Position") == "SP"),
        players[0],
    )

    print(f"\n── Schema sample (starting pitcher or first of {len(players)} records) ──")
    print(f"  Name: {sp_sample.get('Name','?')}  Team: {sp_sample.get('Team','?')}")
    print(f"  Position: {sp_sample.get('Position','?')}  Started: {sp_sample.get('Started','?')}")
    print()

    for key, val in sp_sample.items():
        marker = "  [OK]" if key in EXPECTED_FIELDS else "      "
        if isinstance(val, (dict, list)):
            display = f"<{type(val).__name__} len={len(val)}>"
        else:
            display = repr(val)
        print(f"{marker}  {key}: {display}")

    print()
    print("── EXPECTED FIELD CHECK ─────────────────────────────────────────")
    for field in EXPECTED_FIELDS:
        status = "PRESENT" if field in sp_sample else "MISSING !"
        print(f"  {status:8s}  {field}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch SportsData.io PlayerGameProjectionStatsByDate"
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

    url = (
        f"{SDIO_BASE_URL}/projections/json/PlayerGameProjectionStatsByDate/{args.date}"
    )
    headers = {"Ocp-Apim-Subscription-Key": SDIO_API_KEY}
    out_path = HISTORICAL_DIR / args.season / args.date / "projections.json"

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
    print(f"\n[done] {len(data)} player projection record(s) returned for {args.date}")


if __name__ == "__main__":
    main()
