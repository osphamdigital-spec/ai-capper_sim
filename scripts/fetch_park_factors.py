#!/usr/bin/env python
"""
scripts/fetch_park_factors.py

Join real park-factor data into each game's context.park block in
data/{sport}/{date}/games.json -- home-team keyed, static/multi-year source
(never current-season-only, per docs/INPUT_CONTRACT.md's leakage note).

Source: data/mlb/park_factors_all.txt, parsed by the EXISTING
parse_park_factors() in fetch_method2_bundle.py (reused, not rewritten). That
file already covers Method 2's bundle; this script is the first join of the
same real numbers into Method 1's fire-time payload (see docs/OPEN_ITEMS.md
item 1 -- park_factor_runs/hr were neutral-defaulted 1.0 in
run_method1_local.build_fire_payload() until this join exists).

Leakage note: park factors are a static, multi-year reference table with no
per-game date field -- exempt from config.assert_no_leakage() by construction
(see that function's docstring). The leakage rule here is enforced by WHICH
file is fetched (a fixed multi-year table), not a per-record date check.

Team keying: park_factors_all.txt is keyed by team NICKNAME ("Rockies",
"Athletics"), not the full team name games.json uses ("Colorado Rockies").
TEAM_NICKNAME below maps every full name (as used in fetch_weather.py's
STADIUM_TABLE, which games.json's game["home"]["name"]/game["away"]["name"]
already match) to its park_factors_all.txt nickname -- verified against the
actual file contents, not a naming heuristic (heuristics like "last word of
the name" would mis-map Red Sox / White Sox / Blue Jays).

Usage:
    python scripts/fetch_park_factors.py --date 2026-06-25
    python scripts/fetch_park_factors.py --date 2026-06-25 --sport mlb

Modifies:
    data/{sport}/{date}/games.json -- writes context.park.park_factor_runs/hr
    Existing context fields (pitcher_away, pitcher_home, weather, umpire,
    team_away, team_home, bullpen_away, bullpen_home) are never touched.
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

from fetch_method2_bundle import parse_park_factors   # reused, not rewritten

# Full team name (games.json / fetch_weather.py STADIUM_TABLE convention) ->
# park_factors_all.txt "Team" nickname. Verified 2026-07-03 against the actual
# 30 keys in both files -- not a "last word" heuristic (would break on the
# four multi-word nicknames marked below).
TEAM_NICKNAME = {
    "Arizona Diamondbacks":   "D-backs",
    "Athletics":              "Athletics",
    "Oakland Athletics":      "Athletics",
    "Atlanta Braves":         "Braves",
    "Baltimore Orioles":      "Orioles",
    "Boston Red Sox":         "Red Sox",          # multi-word nickname
    "Chicago Cubs":           "Cubs",
    "Chicago White Sox":      "White Sox",        # multi-word nickname
    "Cincinnati Reds":        "Reds",
    "Cleveland Guardians":    "Guardians",
    "Colorado Rockies":       "Rockies",
    "Detroit Tigers":         "Tigers",
    "Houston Astros":         "Astros",
    "Kansas City Royals":     "Royals",
    "Los Angeles Angels":     "Angels",
    "Los Angeles Dodgers":    "Dodgers",
    "Miami Marlins":          "Marlins",
    "Milwaukee Brewers":      "Brewers",
    "Minnesota Twins":        "Twins",
    "New York Mets":          "Mets",
    "New York Yankees":       "Yankees",
    "Philadelphia Phillies":  "Phillies",
    "Pittsburgh Pirates":     "Pirates",
    "San Diego Padres":       "Padres",
    "San Francisco Giants":   "Giants",
    "Seattle Mariners":       "Mariners",
    "St. Louis Cardinals":    "Cardinals",
    "Tampa Bay Rays":         "Rays",
    "Texas Rangers":          "Rangers",
    "Toronto Blue Jays":      "Blue Jays",        # multi-word nickname
    "Washington Nationals":   "Nationals",
}


def save_json_atomic(path: Path, doc) -> None:
    """Write JSON atomically: temp file then rename. Crash-safe."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def fetch_park_factors(sport: str, date: str) -> None:
    games_path = PROJECT_ROOT / "data" / sport / date / "games.json"
    if not games_path.exists():
        print(f"ERROR: games.json not found at {games_path}")
        print(f"  Run fetch scripts first.")
        sys.exit(1)

    park_factors_path = PROJECT_ROOT / "data" / "mlb" / "park_factors_all.txt"
    if not park_factors_path.exists():
        print(f"ERROR: static park factors file not found at {park_factors_path}")
        sys.exit(1)

    parsed = parse_park_factors(park_factors_path)
    print(f"\n{'='*55}")
    print(f"  FETCH PARK FACTORS  {sport.upper()}  {date}")
    print(f"  Parsed {len(parsed)} team park-factor rows from "
          f"{park_factors_path.name}")
    print(f"{'='*55}\n")

    games = json.loads(games_path.read_text(encoding="utf-8"))

    updated, missing = 0, []
    for game in games:
        home_name = (game.get("home") or {}).get("name")
        nickname = TEAM_NICKNAME.get(home_name)
        row = parsed.get(nickname) if nickname else None

        if row is None or "R" not in row or "HR" not in row:
            missing.append(home_name or "?")
            continue

        # File is on a 100=neutral percentage scale; INPUT_CONTRACT wants a
        # 1.00=neutral multiplier -- divide by 100, nothing else.
        park_factor_runs = round(row["R"] / 100.0, 4)
        park_factor_hr   = round(row["HR"] / 100.0, 4)

        ctx = game.get("context") or {}
        park = ctx.get("park") or {}
        park["park_factor_runs"] = park_factor_runs
        park["park_factor_hr"]   = park_factor_hr
        park["park_factor_source"] = park_factors_path.name
        ctx["park"] = park
        game["context"] = ctx

        matchup = f"{game.get('away', {}).get('abbr')}@{game.get('home', {}).get('abbr')}"
        print(f"  {matchup}: {home_name} ({row.get('Venue', '?')}) -> "
              f"park_factor_runs={park_factor_runs}  park_factor_hr={park_factor_hr}")
        updated += 1

    save_json_atomic(games_path, games)

    print(f"\n{'='*55}")
    print(f"  DONE  --  {updated}/{len(games)} games updated")
    if missing:
        print(f"  MISSING team mapping/park-factor row: {missing}")
        print(f"  (context.park left unset for these -- build_fire_payload()")
        print(f"   falls back to neutral 1.0, never crashes)")
    print(f"{'='*55}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Join real park-factor data into games.json context.park."
    )
    parser.add_argument("--date", required=True, help="Slate date YYYY-MM-DD (US Eastern).")
    parser.add_argument("--sport", default="mlb", help="Sport code (default: mlb)")
    args = parser.parse_args()

    fetch_park_factors(sport=args.sport, date=args.date)
