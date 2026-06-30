"""
scripts/fetch/fetch_stadiums.py

Fetch static MLB stadium/park data from SportsData.io.
This is a ONE-TIME pull — the data does not change by date.
Run it once and commit data/stadiums.json to the repo.

Endpoint:  GET /scores/json/Stadiums
Docs ref:  SportsData.io MLB v3 Scores — Stadiums

Key fields confirmed:
  StadiumID, Name, LeftField, CenterField, RightField,
  HomePlateDirection, Altitude, Surface, Type

Output saved to:
  data/stadiums.json   (NOT date-partitioned — static reference file)

Usage:
  python scripts/fetch/fetch_stadiums.py
  python scripts/fetch/fetch_stadiums.py --season 2024   (season flag ignored for
                                                          this endpoint but accepted
                                                          for CLI consistency)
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
    STADIUMS_FILE,
    RETRY_ATTEMPTS,
    RETRY_BACKOFF_S,
    HTTP_TIMEOUT_S,
)

EXPECTED_FIELDS = [
    "StadiumID",
    "Name",
    "LeftField",
    "CenterField",
    "RightField",
    "HomePlateDirection",
    "Altitude",
    "Surface",
    "Type",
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


def print_schema_sample(stadiums: list[dict]) -> None:
    if not stadiums:
        print("\n[warn] response is empty.")
        return

    stadium = stadiums[0]
    print(f"\n── Schema sample (first of {len(stadiums)} stadiums) ─────────────")
    print(f"  Name: {stadium.get('Name','?')}")
    print()

    for key, val in stadium.items():
        marker = "  [OK]" if key in EXPECTED_FIELDS else "      "
        print(f"{marker}  {key}: {repr(val)}")

    print()
    print("── EXPECTED FIELD CHECK ─────────────────────────────────────────")
    for field in EXPECTED_FIELDS:
        status = "PRESENT" if field in stadium else "MISSING !"
        print(f"  {status:8s}  {field}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch SportsData.io Stadiums (one-time)")
    # --season accepted for CLI consistency but this endpoint is not date-scoped
    parser.add_argument("--season", default="2024", help="Ignored for this endpoint")
    args = parser.parse_args()

    if not SDIO_API_KEY:
        sys.exit(
            "[error] SDIO_API_KEY not set.\n"
            "  PowerShell: $env:SDIO_API_KEY = 'your_key'\n"
            "  Bash:       export SDIO_API_KEY='your_key'"
        )

    url = f"{SDIO_BASE_URL}/scores/json/Stadiums"
    headers = {"Ocp-Apim-Subscription-Key": SDIO_API_KEY}
    out_path = STADIUMS_FILE   # data/stadiums.json — not date-partitioned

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
    print(f"\n[done] {len(data)} stadium record(s) saved to {out_path}")


if __name__ == "__main__":
    main()
