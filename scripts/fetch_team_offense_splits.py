#!/usr/bin/env python
"""
scripts/fetch_team_offense_splits.py

Join real, PA-weighted team-offense aggregates into each game's
context.team_away/home block (the block fetch_teamstats.py owns and writes
rs_per_game into) -- home/away wRC+, wOBA, ISO, K%, BB%, and each team's
vs_hand split (wOBA/ISO against the OPPOSING starter's specific hand).

Why a new script rather than editing fetch_teamstats.py: this is a materially
different data source (player-grain FanGraphs-style splits files, not the MLB
Stats API team-record endpoint fetch_teamstats.py calls) and a materially
different computation (PA-weighted aggregation across a roster, not a single
API response field) -- kept separate for reviewability, same pattern as
fetch_park_factors.py. It still writes into the SAME context.team_away/home
keys fetch_teamstats.py already owns (not a new context block), since this is
the same "team offense" data domain Method 1 reads from.

Source: data/mlb/splits_home.txt, splits_away.txt, splits_vs_LHP.txt,
splits_vs_RHP.txt -- player-grain, PA/wOBA/wRC+/K%/BB%/SLG/AVG per player,
parsed by the EXISTING parse_splits() in fetch_method2_bundle.py (reused, not
rewritten; it already applies the MIN_PA=25 floor and sane-range validation).

Aggregation (PA-weighted average, never fabricated):
  - team_woba, wrc_plus, team_k_pct, team_bb_pct, team_iso: combine
    splits_home.txt + splits_away.txt for the team's full-season profile
    (each player's home PA and away PA both counted -- their true season
    total, not a single-venue slice).
  - vs_hand: splits_vs_LHP.txt or splits_vs_RHP.txt alone, keyed to the
    OPPOSING starter's hand for this specific game (a team's vs_hand split is
    meaningless without knowing which hand it's being read against).
  - Multi-team players ("2 Tms" / "3 Tms" rows, mid-season trades) are
    excluded automatically -- they never match a real team abbreviation, so
    the per-team filter below skips them without special-casing. Never
    attributed to either team without real per-team data.

Leakage: these split files are season-to-date aggregates with NO per-record
date field (verified -- header has no date/timestamp column). Per
docs/INPUT_CONTRACT.md's leakage rule, file mtime is used as the as-of proxy:
each file's last-modified date is checked with the SHARED
config.assert_no_leakage() (a single-record list of {"date": mtime}), hard-
failing if mtime > stats_through_date (slate_date - 1). This guarantees the
file was not modified same-day-or-later relative to the slate, which is the
guarantee the leakage rule asks for -- it does NOT independently prove the
underlying stats stop before that date (that would need a per-record date
inside the file, which doesn't exist). Flagged explicitly, not assumed.

Usage:
    python scripts/fetch_team_offense_splits.py --date 2026-06-25
    python scripts/fetch_team_offense_splits.py --date 2026-06-25 --sport mlb

Modifies:
    data/{sport}/{date}/games.json -- writes context.team_away/home.{wrc_plus,
    team_woba, team_iso, team_k_pct, team_bb_pct, vs_hand}. Existing keys in
    that block (rs_per_game etc., owned by fetch_teamstats.py) are preserved.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

from fetch_method2_bundle import parse_splits   # reused, not rewritten
from config import assert_no_leakage             # shared, not duplicated
from tz_util import ET                          # canonical slate timezone (CLAUDE.md TIMEZONE rule)

STATIC_DIR = PROJECT_ROOT / "data" / "mlb"

# Full team name (games.json convention) -> splits-file "Team" abbreviation.
# Verified 2026-07-05 against the actual unique "Team" values in
# splits_home.txt (30 real-team abbrs: ARI ATH ATL BAL BOS CHC CHW CIN CLE
# COL DET HOU KCR LAA LAD MIA MIL MIN NYM NYY PHI PIT SDP SEA SFG STL TBR TEX
# TOR WSN) plus "2 Tms"/"3 Tms" traded-player rows, which are intentionally
# excluded (never matched) rather than attributed to either team.
TEAM_ABBR = {
    "Arizona Diamondbacks":   "ARI",
    "Athletics":              "ATH",
    "Oakland Athletics":      "ATH",
    "Atlanta Braves":         "ATL",
    "Baltimore Orioles":      "BAL",
    "Boston Red Sox":         "BOS",
    "Chicago Cubs":           "CHC",
    "Chicago White Sox":      "CHW",
    "Cincinnati Reds":        "CIN",
    "Cleveland Guardians":    "CLE",
    "Colorado Rockies":       "COL",
    "Detroit Tigers":         "DET",
    "Houston Astros":         "HOU",
    "Kansas City Royals":     "KCR",
    "Los Angeles Angels":     "LAA",
    "Los Angeles Dodgers":    "LAD",
    "Miami Marlins":          "MIA",
    "Milwaukee Brewers":      "MIL",
    "Minnesota Twins":        "MIN",
    "New York Mets":          "NYM",
    "New York Yankees":       "NYY",
    "Philadelphia Phillies":  "PHI",
    "Pittsburgh Pirates":     "PIT",
    "San Diego Padres":       "SDP",
    "Seattle Mariners":       "SEA",
    "San Francisco Giants":   "SFG",
    "St. Louis Cardinals":    "STL",
    "Tampa Bay Rays":         "TBR",
    "Texas Rangers":          "TEX",
    "Toronto Blue Jays":      "TOR",
    "Washington Nationals":   "WSN",
}


def assert_file_not_leaked(path: Path, stats_through_date: str,
                           skip_leakage_check: bool = False) -> None:
    """
    File-level leakage check: treat the file's mtime as a single dated
    "record" and run it through the shared config.assert_no_leakage(), rather
    than inventing a separate check. Hard-fails if mtime > stats_through_date.

    skip_leakage_check is an owner-confirmed override for a same-day file
    refresh whose underlying stats content is confirmed still leakage-safe
    (mtime is just the day of the refresh, not a proxy for real content) --
    never use it to silence an actual leak.

    mtime is read in ET (the canonical slate timezone, CLAUDE.md TIMEZONE
    rule), not the machine's local timezone -- an AEST-local owner refreshing
    this file after US games finish would otherwise see the mtime roll to the
    next ET day and trip this guard on content that is genuinely still only
    through the ET cutoff.
    """
    mtime_date = datetime.fromtimestamp(path.stat().st_mtime, tz=ET).strftime("%Y-%m-%d")
    if skip_leakage_check:
        print(f"  [LEAKAGE CHECK SKIPPED] {path.name} mtime={mtime_date} "
              f"(stats_through_date={stats_through_date}) -- --skip-leakage-check passed")
        return
    assert_no_leakage([{"date": mtime_date}], stats_through_date, date_key="date")


def aggregate_team_offense(team_abbr: str, parsed_files: list) -> dict | None:
    """
    PA-weighted average of wOBA, wRC+, K%, BB%, ISO(=SLG-AVG) across every
    row in `parsed_files` (one or more parse_splits() outputs) matching
    team_abbr exactly. A player appearing in multiple files (e.g. both home
    and away) contributes each file's PA separately -- their true combined
    total, not double-counted or averaged-of-averages.

    Returns None if no matching rows have every required field (never
    substitutes a fabricated value for a missing one).
    """
    total_pa = 0
    sum_woba = sum_wrc = sum_k = sum_bb = sum_iso = 0.0

    for parsed in parsed_files:
        for row in parsed.values():
            if row.get("Team") != team_abbr:
                continue
            pa   = row.get("PA")
            woba = row.get("wOBA")
            wrc  = row.get("wRC+")
            k    = row.get("K%")
            bb   = row.get("BB%")
            slg  = row.get("SLG")
            avg  = row.get("AVG")
            if None in (pa, woba, wrc, k, bb, slg, avg):
                continue
            iso = slg - avg
            total_pa += pa
            sum_woba += pa * woba
            sum_wrc  += pa * wrc
            sum_k    += pa * k
            sum_bb   += pa * bb
            sum_iso  += pa * iso

    if total_pa == 0:
        return None

    return {
        "team_woba":   round(sum_woba / total_pa, 4),
        "wrc_plus":    round(sum_wrc / total_pa, 1),
        "team_k_pct":  round(sum_k / total_pa, 2),
        "team_bb_pct": round(sum_bb / total_pa, 2),
        "team_iso":    round(sum_iso / total_pa, 4),
        "pa_total":    total_pa,
    }


def save_json_atomic(path: Path, doc) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def fetch_team_offense_splits(sport: str, date: str, skip_leakage_check: bool = False) -> None:
    games_path = PROJECT_ROOT / "data" / sport / date / "games.json"
    if not games_path.exists():
        print(f"ERROR: games.json not found at {games_path}")
        sys.exit(1)

    slate_dt = datetime.strptime(date, "%Y-%m-%d")
    stats_through_date = (slate_dt - timedelta(days=1)).strftime("%Y-%m-%d")

    files = {
        "home":    STATIC_DIR / "splits_home.txt",
        "away":    STATIC_DIR / "splits_away.txt",
        "vs_LHP":  STATIC_DIR / "splits_vs_LHP.txt",
        "vs_RHP":  STATIC_DIR / "splits_vs_RHP.txt",
    }
    for label, path in files.items():
        if not path.exists():
            print(f"ERROR: static split file not found: {path}")
            sys.exit(1)
        assert_file_not_leaked(path, stats_through_date, skip_leakage_check)   # hard-fails on violation unless skipped

    print(f"\n{'='*55}")
    print(f"  FETCH TEAM OFFENSE SPLITS  {sport.upper()}  {date}")
    print(f"  stats_through_date: {stats_through_date}  (leakage check passed)")
    print(f"{'='*55}\n")

    parsed = {label: parse_splits(path) for label, path in files.items()}

    games = json.loads(games_path.read_text(encoding="utf-8"))

    updated, missing = 0, []
    for game in games:
        away_name = (game.get("away") or {}).get("name")
        home_name = (game.get("home") or {}).get("name")
        away_abbr = TEAM_ABBR.get(away_name)
        home_abbr = TEAM_ABBR.get(home_name)

        ctx = game.get("context") or {}
        pitcher_away_hand = (ctx.get("pitcher_away") or {}).get("hand")
        pitcher_home_hand = (ctx.get("pitcher_home") or {}).get("hand")

        for side, team_name, team_abbr, opp_hand in (
            ("team_away", away_name, away_abbr, pitcher_home_hand),
            ("team_home", home_name, home_abbr, pitcher_away_hand),
        ):
            if team_abbr is None:
                missing.append(team_name or "?")
                continue

            agg = aggregate_team_offense(team_abbr, [parsed["home"], parsed["away"]])
            if agg is None:
                missing.append(f"{team_name} (no matching rows)")
                continue

            team_ctx = ctx.get(side) or {}
            team_ctx.update(agg)

            # vs_hand: needs the OPPOSING starter's hand for this game -- not
            # computable without it (e.g. pitcher not yet confirmed).
            if opp_hand in ("L", "R"):
                split_key = "vs_LHP" if opp_hand == "L" else "vs_RHP"
                vs_agg = aggregate_team_offense(team_abbr, [parsed[split_key]])
                if vs_agg is not None:
                    team_ctx["vs_hand"] = {
                        "split_vs":  opp_hand,
                        "woba":      vs_agg["team_woba"],
                        "iso":       vs_agg["team_iso"],
                        "available": True,
                    }
                else:
                    team_ctx["vs_hand"] = {"available": False}
            else:
                team_ctx["vs_hand"] = {"available": False}

            ctx[side] = team_ctx
            updated += 1

        game["context"] = ctx
        matchup = f"{game.get('away',{}).get('abbr')}@{game.get('home',{}).get('abbr')}"
        print(f"  {matchup}: away wRC+={ (ctx.get('team_away') or {}).get('wrc_plus') } "
              f" home wRC+={ (ctx.get('team_home') or {}).get('wrc_plus') }")

    save_json_atomic(games_path, games)

    print(f"\n{'='*55}")
    print(f"  DONE  --  {updated}/{len(games) * 2} team-sides updated")
    if missing:
        print(f"  MISSING team mapping/aggregate: {missing}")
        print(f"  (offense fields left unset for these -- build_fire_payload()")
        print(f"   falls back to neutral, never crashes)")
    print(f"{'='*55}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Join PA-weighted real team-offense aggregates into games.json."
    )
    parser.add_argument("--date", required=True, help="Slate date YYYY-MM-DD (US Eastern).")
    parser.add_argument("--sport", default="mlb", help="Sport code (default: mlb)")
    parser.add_argument(
        "--skip-leakage-check", dest="skip_leakage_check", action="store_true",
        help="Skip the splits-file mtime leakage guard. Owner-confirmed override only -- "
             "use when a file's mtime is same-day-or-later but its underlying stats "
             "content is confirmed to still be leakage-safe. Never use to silence a real "
             "leak. NOTE: the guard now reads mtime in ET (not local time), so an "
             "AEST-owner's same-day refresh rarely trips it anymore -- this flag is a "
             "fallback, not the primary path."
    )
    args = parser.parse_args()

    fetch_team_offense_splits(sport=args.sport, date=args.date,
                              skip_leakage_check=args.skip_leakage_check)
