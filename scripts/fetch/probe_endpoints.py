"""
scripts/fetch/probe_endpoints.py

Discovery script — probe every plausible SportsData.io MLB v3 endpoint and
report which ones are accessible with the current API key.

For each endpoint records:
  - URL attempted
  - HTTP status code
  - If 200: top-level field names (first record if response is a list)
  - If non-200: short error snippet

Tests two dates (2024-08-01 historical, 2026-06-20 recent) for date-param
endpoints, because some free-trial keys only serve current season.

Usage:
  python scripts/fetch/probe_endpoints.py
  (SDIO_API_KEY must be set as an environment variable)
"""

import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from scripts.config import SDIO_API_KEY, SDIO_BASE_URL, HTTP_TIMEOUT_S

# ── Test parameters ────────────────────────────────────────────────────────
TEST_DATE_HISTORICAL = "2024-08-01"
TEST_DATE_RECENT     = "2026-06-20"
TEST_SEASON          = "2024"
TEST_SEASON_RECENT   = "2026"
TEST_GAME_ID         = "19620"   # placeholder — confirms endpoint exists even on 404

# ── Endpoint definitions ────────────────────────────────────────────────────
# Each entry: (label, path_template)
# {date} → substituted with test date
# {season} → substituted with test season
# {gameId} → substituted with TEST_GAME_ID
ENDPOINTS = [
    # Scores / Schedule
    ("Games/{season}",                   "/scores/json/Games/{season}"),
    ("GamesByDate/{date}",               "/scores/json/GamesByDate/{date}"),
    ("GamesByDateBasic/{date}",          "/scores/json/GamesByDateBasic/{date}"),
    ("Standings/{season}",               "/scores/json/Standings/{season}"),
    ("Teams",                            "/scores/json/Teams"),
    ("Players",                          "/scores/json/Players"),
    ("Stadiums",                         "/scores/json/Stadiums"),
    ("CurrentSeason",                    "/scores/json/CurrentSeason"),
    # Box scores
    ("BoxScores/{date}",                 "/scores/json/BoxScores/{date}"),
    ("BoxScoresSimple/{date}",           "/scores/json/BoxScoresSimple/{date}"),
    ("BoxScoresDelta/{date}/1",          "/scores/json/BoxScoresDelta/{date}/1"),
    # Lineups
    ("StartingLineupsByDate/{date}",     "/scores/json/StartingLineupsByDate/{date}"),
    ("LineupsByDate/{date}",             "/scores/json/LineupsByDate/{date}"),
    # Player / team stats
    ("PlayerGameStatsByDate/{date}",     "/stats/json/PlayerGameStatsByDate/{date}"),
    ("PlayerSeasonStats/{season}",       "/stats/json/PlayerSeasonStats/{season}"),
    ("TeamGameStatsByDate/{date}",       "/stats/json/TeamGameStatsByDate/{date}"),
    ("TeamSeasonStats/{season}",         "/stats/json/TeamSeasonStats/{season}"),
    # Projections
    ("PlayerGameProjectionStatsByDate",  "/projections/json/PlayerGameProjectionStatsByDate/{date}"),
    ("DfsSlatesByDate/{date}",           "/projections/json/DfsSlatesByDate/{date}"),
    # Odds
    ("GameOddsByDate/{date}",            "/odds/json/GameOddsByDate/{date}"),
    ("GameOddsLineMovement/{gameId}",    "/odds/json/GameOddsLineMovement/{gameId}"),
    ("BettingEvents/{season}",           "/odds/json/BettingEvents/{season}"),
    ("GameBettingSplitsByDate/{date}",   "/odds/json/GameBettingSplitsByDate/{date}"),
    ("BettingFuturesByDate/{date}",      "/odds/json/BettingFuturesByDate/{date}"),
    # GameInfo / Results
    ("GameInfoResults/{date}",           "/scores/json/GameInfoResults/{date}"),
    ("GameInfoResult/{gameId}",          "/scores/json/GameInfoResult/{gameId}"),
]


def probe(url: str, headers: dict) -> tuple[int, str]:
    """
    Hit url once (no retry — this is discovery, not production).
    Returns (status_code, notes_string).
    """
    try:
        resp = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT_S)
    except requests.RequestException as exc:
        return 0, f"NETWORK ERROR: {exc}"

    status = resp.status_code

    if status == 200:
        try:
            data = resp.json()
        except Exception:
            return status, "200 but body is not valid JSON"

        # Extract top-level field names from first record
        if isinstance(data, list):
            if not data:
                return status, "200 — empty list []"
            first = data[0]
            count = len(data)
            if isinstance(first, dict):
                fields = list(first.keys())
                fields_str = ", ".join(fields[:12])
                if len(fields) > 12:
                    fields_str += f" ... (+{len(fields)-12} more)"
                return status, f"list[{count}] fields: {fields_str}"
            else:
                return status, f"list[{count}] of {type(first).__name__}: {repr(first)[:80]}"
        elif isinstance(data, dict):
            fields = list(data.keys())
            fields_str = ", ".join(fields[:12])
            if len(fields) > 12:
                fields_str += f" ... (+{len(fields)-12} more)"
            return status, f"dict fields: {fields_str}"
        else:
            return status, f"scalar: {repr(data)[:80]}"

    else:
        # Non-200: capture short error body
        snippet = resp.text[:120].replace("\n", " ").strip()
        return status, snippet


def build_url(path_template: str, date: str, season: str) -> str:
    return (
        SDIO_BASE_URL
        + path_template
        .replace("{date}",   date)
        .replace("{season}", season)
        .replace("{gameId}", TEST_GAME_ID)
    )


def main() -> None:
    if not SDIO_API_KEY:
        sys.exit(
            "[error] SDIO_API_KEY not set.\n"
            "  PowerShell: $env:SDIO_API_KEY = 'your_key'\n"
            "  Bash:       export SDIO_API_KEY='your_key'"
        )

    headers = {"Ocp-Apim-Subscription-Key": SDIO_API_KEY}

    # Collect results: list of (label, url, status, notes)
    results = []

    print(f"\nProbing {len(ENDPOINTS)} endpoints against SportsData.io MLB v3 ...")
    print(f"  Historical date : {TEST_DATE_HISTORICAL}  season {TEST_SEASON}")
    print(f"  Recent date     : {TEST_DATE_RECENT}      season {TEST_SEASON_RECENT}")
    print(f"  GameID          : {TEST_GAME_ID}\n")

    for label, path in ENDPOINTS:
        needs_date   = "{date}"   in path
        needs_season = "{season}" in path

        # Primary probe — historical date / 2024 season
        url_hist = build_url(path, TEST_DATE_HISTORICAL, TEST_SEASON)
        status_h, notes_h = probe(url_hist, headers)
        time.sleep(0.25)   # be polite to the rate limiter

        row = {"label": label, "url": url_hist, "status": status_h, "notes": notes_h}

        # Secondary probe — recent date / 2026 season (only if primary failed and endpoint uses a param)
        if status_h != 200 and (needs_date or needs_season):
            url_rec = build_url(path, TEST_DATE_RECENT, TEST_SEASON_RECENT)
            status_r, notes_r = probe(url_rec, headers)
            time.sleep(0.25)
            row["url2"]    = url_rec
            row["status2"] = status_r
            row["notes2"]  = notes_r

        results.append(row)
        # Live progress tick
        tick = "OK " if status_h == 200 else f"{status_h}"
        print(f"  [{tick}]  {label}")

    # ── Print summary table ────────────────────────────────────────────────
    print("\n")
    print("=" * 100)
    print(f"  {'ENDPOINT':<45}  {'STATUS':>6}  NOTES")
    print("=" * 100)

    accessible = []
    for row in results:
        label  = row["label"]
        status = row["status"]
        notes  = row["notes"]

        # Status display — colour-code by category
        if status == 200:
            status_str = " 200 OK"
            accessible.append(row)
        elif status == 401:
            status_str = "   401 "
        elif status == 403:
            status_str = "   403 "
        elif status == 404:
            status_str = "   404 "
        elif status == 0:
            status_str = "  NET  "
        else:
            status_str = f"  {status:3d}  "

        # Truncate notes to keep table readable
        notes_trunc = notes[:65] if len(notes) > 65 else notes
        print(f"  {label:<45}  {status_str}  {notes_trunc}")

        # Secondary result (recent date) if present
        if "status2" in row:
            s2 = row["status2"]
            n2 = row["notes2"][:65] if len(row["notes2"]) > 65 else row["notes2"]
            url2_short = row["url2"].replace(SDIO_BASE_URL, "")
            s2_str = f" {s2:3d} " if s2 != 200 else " 200 OK"
            print(f"    {'(2026 retry) ' + url2_short:<47}  {s2_str}  {n2}")

    print("=" * 100)
    print(f"\n  ACCESSIBLE (HTTP 200): {len(accessible)} of {len(ENDPOINTS)} endpoints\n")
    for row in accessible:
        print(f"    {row['url'].replace(SDIO_BASE_URL, '')}")
    print()


if __name__ == "__main__":
    main()
