#!/usr/bin/env python
"""
scripts/fetch_all.py  --  fetch orchestration (pre-slate context build)

Runs every context-fetch script in the correct dependency order for one
sport/date slate, then runs a readiness gate before handing off to
run_lineup_watcher.py. Standalone, run once per morning before the watcher
starts -- NOT invoked by the watcher itself (see docs/OPEN_ITEMS.md decision
2026-07-06: most Method 1 inputs here are stable through the day; only
probable pitchers / weather / vs_hand meaningfully drift, and that is a
separate lighter-weight mid-day refresh, logged as a follow-up, not built
here).

Run order (dependency-derived, see docs/OPEN_ITEMS.md write-up 2026-07-06):
    1. fetch_odds.py                 -- creates games.json (schedule + odds)
    2. fetch_teamstats.py            -- context.team_away/home (rs_per_game, team_id)
       fetch_pitchers.py             -- context.pitcher_away/home, game.mlb_game_pk
    3. fetch_team_offense_splits.py  -- MUST follow both of step 2 (merges onto
                                         team_away/home; vs_hand needs pitcher hand)
    4. fetch_park_factors.py         -- independent, any time after step 1
       fetch_bullpen.py              -- independent, any time after step 1
       fetch_weather.py              -- independent, any time after step 1
       fetch_umpires.py              -- needs fetch_pitchers' mlb_game_pk (step 2)

fetch_lineups.py is intentionally NOT run here -- run_lineup_watcher.py already
polls the MLB API and writes context.lineups itself (see OPEN_ITEMS.md: the
standalone script looks orphaned/superseded, flagged for a separate cleanup
decision, not touched by this orchestrator).

fetch_closing_odds.py is intentionally NOT run here -- it fires post-first-
pitch, after a pick is logged, not part of pre-slate context assembly.

One script failing does NOT abort the chain -- logged and the chain continues;
the affected fields simply stay neutral (each fetch script already fails safe
per-field, never crashing games.json). The readiness gate below is what turns
"some fields neutral" into a loud, decision-worthy signal before the watcher
runs on the slate.

Readiness gate: reuses run_method1_local.build_fire_payload()'s existing
"[M1 WARN] ... N fields neutral-defaulted" mechanism UNCHANGED (no second
counter) -- captures its stdout per game, parses the printed neutral_fields
list back out, and fails loud if any game has neutral fields beyond the
expected set (doubleheader -- never tracked in the list at all -- and any
starter/vs_hand field for a side whose probable pitcher genuinely has not
been posted yet, i.e. starter.name == "DATA UNAVAILABLE").

Usage:
    py -3.12 scripts/fetch_all.py --sport mlb --date 2026-07-06
"""

import argparse
import ast
import io
import json
import re
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
SCRIPTS_DIR  = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

from run_method1_local import build_fire_payload   # reused, not rebuilt

# ---------------------------------------------------------------------------
# Fetch chain -- (script name, extra CLI args as a template using {sport}/{date})
#
# --sport is passed only to scripts whose argparse actually declares it.
# fetch_pitchers.py / fetch_weather.py / fetch_umpires.py have no --sport flag
# today (hardcoded to the mlb path internally) -- pre-existing, not this
# script's problem to fix; flagged in OPEN_ITEMS.md, not silently worked
# around here.
# ---------------------------------------------------------------------------
STEPS = [
    ("fetch_odds.py",                 ["--sport", "{sport}", "--date", "{date}"]),
    ("fetch_teamstats.py",            ["--sport", "{sport}", "--date", "{date}"]),
    ("fetch_pitchers.py",             ["--date", "{date}"]),
    ("fetch_team_offense_splits.py",  ["--sport", "{sport}", "--date", "{date}"]),
    ("fetch_park_factors.py",         ["--sport", "{sport}", "--date", "{date}"]),
    ("fetch_bullpen.py",              ["--sport", "{sport}", "--date", "{date}"]),
    ("fetch_weather.py",              ["--date", "{date}"]),
    ("fetch_umpires.py",              ["--date", "{date}"]),
]

# Scripts whose leakage guard checks a static reference file's mtime as a
# proxy for its stats-through date (see config.assert_no_leakage). Refreshing
# that file the same ET day as the slate (mtime == slate date) trips the
# guard even when the content is genuinely only through the prior day -- the
# owner-confirmed --skip-leakage-check override exists in both scripts for
# exactly this case. Only these two accept the flag; --sport/--date-only
# scripts must not receive it.
LEAKAGE_CHECK_SCRIPTS = {"fetch_pitchers.py", "fetch_team_offense_splits.py"}


def run_step(script_name: str, args_template: list, sport: str, date: str,
             skip_leakage_check: bool = False) -> bool:
    """
    Run one fetch script as a subprocess with the SAME sport/date threaded
    through explicitly (never let a sub-script fall back to its own "today"
    default). Returns True on exit code 0, False otherwise -- never raises,
    so one script's failure can never abort the chain.
    """
    script_path = SCRIPTS_DIR / script_name
    args = [a.format(sport=sport, date=date) for a in args_template]
    if skip_leakage_check and script_name in LEAKAGE_CHECK_SCRIPTS:
        args = args + ["--skip-leakage-check"]
    cmd = [sys.executable, str(script_path)] + args

    print(f"\n{'-'*60}")
    print(f"[FETCH ALL] running {script_name} {' '.join(args)}")
    print(f"{'-'*60}")

    try:
        result = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    except Exception as exc:
        print(f"[FETCH ALL] FAILED to launch {script_name} -- {exc}")
        return False

    if result.returncode != 0:
        print(f"[FETCH ALL] {script_name} exited {result.returncode} -- "
              f"continuing chain, affected fields stay neutral")
        return False

    print(f"[FETCH ALL] {script_name} OK")
    return True


# ---------------------------------------------------------------------------
# Readiness gate -- reuses build_fire_payload()'s existing [M1 WARN] print,
# never a second neutral-field counter.
# ---------------------------------------------------------------------------

NEUTRAL_LINE_RE = re.compile(
    r"\[M1 WARN\] \S+ -- \d+ fields neutral-defaulted \(not yet fetched/joined\): (\[.*\])"
)


def get_neutral_fields(game: dict, date: str) -> tuple:
    """
    Call build_fire_payload() for one game, capturing its stdout to recover
    the neutral_fields list it already prints -- no change to
    run_method1_local.py, no second counter. Returns (payload, neutral_fields)
    or (None, None) if the game can't even build a payload (e.g. rs_per_game
    missing -- fetch_teamstats never ran/joined for this game at all).
    """
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            payload = build_fire_payload(game, date)
    except Exception as exc:
        print(f"[FETCH ALL] {game.get('game_id')} -- build_fire_payload failed: {exc}")
        return None, None

    m = NEUTRAL_LINE_RE.search(buf.getvalue())
    neutral_fields = ast.literal_eval(m.group(1)) if m else []
    return payload, neutral_fields


# team_a/team_b (build_fire_payload's labels) -> the raw context key that
# carries that side's ACTUAL fetched pitcher data (context.pitcher_away/home),
# as opposed to payload["team_a"]["starter"], which already has gs defaulted
# to 1 when neutral -- the raw context is the only place gs==0/missing (a
# real "hasn't started this season yet" signal) survives.
SIDE_TO_CONTEXT_PITCHER = {"team_a": "pitcher_away", "team_b": "pitcher_home"}

# A side's own starter.* fields depend on that side's OWN pitcher, but a
# side's offense.vs_hand split depends on the OPPOSING pitcher's hand (it's
# "this team's batters vs a LHP/RHP", where the LHP/RHP is whoever they're
# facing today) -- so the posted/gs exemption checks for vs_hand must look at
# the opponent's context.pitcher_away/home, not the side's own. Found live
# 2026-07-08: PHI@CIN, PHI's pitcher unposted correctly left CIN's (team_b)
# vs_hand neutral, but the old same-side check looked at CIN's own (posted)
# starter and wrongly flagged it as an unexpected gap.
OPPONENT_SIDE = {"team_a": "team_b", "team_b": "team_a"}


def classify_unexpected(payload: dict, neutral_fields: list, context: dict) -> list:
    """
    Split neutral_fields into expected vs unexpected (a real fetch/join
    failure). Expected-neutral conditions, all meaning "there is genuinely
    little/no real data to join here, not a fetch bug":

      1. Probable pitcher not posted yet -- starter.name == "DATA UNAVAILABLE".
      2. Probable pitcher IS posted but has 0 or no recorded MLB starts this
         season (context.pitcher_away/home.gs is 0 or missing, checked on the
         RAW context -- payload["team_a"]["starter"]["gs"] already defaults
         to 1 when neutral, so it can't be used for this check). Covers a
         real MLB debut start and a veteran's first start back from a
         rehab/minors stint (both verified live 2026-07-04: Brendan Beck --
         gs=0, only relief innings so far; Hunter Greene -- no 2026 MLB stats
         at all, rostered under a minor-league affiliate per the schedule
         hydrate). Neither is a join bug -- there is no real starter rate
         data to join yet for either. For a `.starter.` field this checks the
         SAME side's pitcher; for an `offense.vs_hand` field it checks the
         OPPOSING side's pitcher (see OPPONENT_SIDE above).
      3. Indoor venue (context.weather.roof == "dome") -- fetch_weather.py
         deliberately skips the API call for domes (weather not applicable),
         so weather.* staying neutral is correct, not missing data. Verified
         live 2026-07-06: NYY@TB at Tropicana Field, context.weather.roof ==
         "dome", note == "Indoor stadium -- weather not applicable".
      4. `.starter.gb_pct` specifically, when the pitcher IS posted with real
         starts this season but doesn't meet Fangraphs' qual=5 (min innings
         pitched) threshold baked into PITCHER_SEASON_URL in
         mlb_data_refresh.py -- he will never appear in
         pitchers_season_ld_gb_fb.txt regardless of refresh cadence, so this
         is a permanent source-side gap for low-innings/mostly-relief arms,
         not a staleness or join bug. Verified live 2026-07-08: KC@NYM,
         Steven Cruz -- gs=1, 28.1 IP season-to-date, absent from a
         same-day-refreshed pitchers_season_ld_gb_fb.txt.

    doubleheader is never in neutral_fields at all (build_fire_payload always
    hardcodes it, never appends it) so it needs no special-casing here.
    """
    is_dome = (context.get("weather") or {}).get("roof") == "dome"

    unexpected = []
    for field in neutral_fields:
        side_prefix = field.split(".", 1)[0]          # "team_a" / "team_b" / "park" / "weather"
        side = payload.get(side_prefix, {}) if isinstance(payload.get(side_prefix), dict) else {}
        starter_name = side.get("starter", {}).get("name") if isinstance(side.get("starter"), dict) else None
        pitcher_unposted = starter_name == "DATA UNAVAILABLE"

        ctx_key = SIDE_TO_CONTEXT_PITCHER.get(side_prefix)
        raw_pitcher = (context.get(ctx_key) or {}) if ctx_key else {}
        pitcher_no_starts_this_season = not raw_pitcher.get("gs")   # 0, None, or missing

        is_vs_hand = field.endswith("offense.vs_hand")
        if is_vs_hand:
            opp_prefix = OPPONENT_SIDE.get(side_prefix)
            opp_side = payload.get(opp_prefix, {}) if isinstance(payload.get(opp_prefix), dict) else {}
            opp_starter_name = opp_side.get("starter", {}).get("name") if isinstance(opp_side.get("starter"), dict) else None
            opp_pitcher_unposted = opp_starter_name == "DATA UNAVAILABLE"
            opp_ctx_key = SIDE_TO_CONTEXT_PITCHER.get(opp_prefix)
            opp_raw_pitcher = (context.get(opp_ctx_key) or {}) if opp_ctx_key else {}
            opp_pitcher_no_starts = not opp_raw_pitcher.get("gs")

            if opp_pitcher_unposted or opp_pitcher_no_starts:
                continue  # expected-neutral -- the OPPOSING pitcher (whose hand this split needs) isn't posted / has no starts yet
        else:
            if pitcher_unposted and ".starter." in field:
                continue  # expected-neutral -- probable pitcher not posted yet
            if pitcher_no_starts_this_season and ".starter." in field:
                continue  # expected-neutral -- posted, but 0 real MLB starts this season
            if field.endswith(".starter.gb_pct") and raw_pitcher.get("gs"):
                continue  # expected-neutral -- posted with real starts, but below Fangraphs' qual=5 IP threshold; never in the source table
        if is_dome and field.startswith("weather."):
            continue  # expected-neutral -- indoor venue, weather not applicable
        unexpected.append(field)
    return unexpected


def run_readiness_gate(sport: str, date: str) -> bool:
    """
    Run build_fire_payload() for every game in games.json and print a loud
    banner if any game has unexpected neutral fields. Returns True if the
    slate is ready (no unexpected neutral fields on any game), False otherwise.
    """
    games_path = PROJECT_ROOT / "data" / sport / date / "games.json"
    if not games_path.exists():
        print(f"\n[FETCH ORCHESTRATION] SLATE NOT READY -- {games_path} does not exist "
              f"(fetch_odds.py must have failed above)")
        return False

    games = json.loads(games_path.read_text(encoding="utf-8"))
    if not games:
        print(f"\n[FETCH ORCHESTRATION] SLATE NOT READY -- {games_path} has 0 games")
        return False

    print(f"\n{'='*60}")
    print(f"  READINESS GATE  --  {sport}  {date}  ({len(games)} games)")
    print(f"{'='*60}")

    problems = {}   # game_id -> list of problem descriptions
    for game in games:
        gid = game.get("game_id", "?")

        # ── mlb_game_pk check — independent of build_fire_payload/neutral-fields ──
        # mlb_game_pk isn't part of that payload at all, so its absence produced
        # zero signal here before (2026-07-07 incident: fetch_pitchers crashed on
        # the leakage guard, mlb_game_pk stayed unset for all 16 games, this gate
        # still printed SLATE READY). run_lineup_watcher.py's confirmed-gate
        # (~989-994) hard-requires this field to join to the MLB lineup API --
        # without it a game can NEVER be marked confirmed and NEVER fires a pick,
        # so treat it as at least as blocking as an unexpected neutral field.
        if game.get("mlb_game_pk") is None:
            problems.setdefault(gid, []).append(
                "mlb_game_pk missing -- the watcher cannot confirm this game's "
                "lineup and it will NEVER fire a pick (see run_lineup_watcher.py "
                "confirmed-gate); check fetch_pitchers.py's log/output for this date"
            )

        payload, neutral_fields = get_neutral_fields(game, date)
        if payload is None:
            problems.setdefault(gid, []).append("build_fire_payload() raised -- see error above")
            continue

        unexpected = classify_unexpected(payload, neutral_fields, game.get("context") or {})
        expected_n = len(neutral_fields) - len(unexpected)
        print(f"  {gid} -- {len(neutral_fields)} neutral "
              f"({expected_n} expected-unposted, {len(unexpected)} unexpected)")
        if unexpected:
            problems.setdefault(gid, []).extend(unexpected)

    print(f"{'='*60}")

    if problems:
        print(f"\n[FETCH ORCHESTRATION] SLATE NOT READY -- {len(problems)}/{len(games)} "
              f"game(s) have unexpected neutral fields (real fetch/join gaps, not just "
              f"unposted probable pitchers):")
        for gid, fields in problems.items():
            print(f"    {gid}: {fields}")
        return False

    print(f"\n[FETCH ORCHESTRATION] SLATE READY -- all {len(games)} game(s) have only "
          f"expected-neutral fields (or none)")
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Run the full pre-slate fetch chain, then a readiness gate."
    )
    parser.add_argument("--sport", default="mlb", help="Sport code (default: mlb)")
    parser.add_argument("--date", required=True, help="Slate date YYYY-MM-DD (US Eastern). Required.")
    parser.add_argument(
        "--skip-leakage-check", dest="skip_leakage_check", action="store_true",
        help="Owner-confirmed override forwarded to fetch_pitchers.py / "
             "fetch_team_offense_splits.py for a same-ET-day static file "
             "refresh whose content is confirmed not actually leaked (mtime "
             "only). Never use to silence a real leak.")
    args = parser.parse_args()

    print(f"\n{'='*60}")
    print(f"  FETCH ALL  --  {args.sport}  {args.date}")
    print(f"{'='*60}")

    results = {}
    for script_name, args_template in STEPS:
        results[script_name] = run_step(script_name, args_template, args.sport, args.date,
                                         skip_leakage_check=args.skip_leakage_check)

    print(f"\n{'='*60}")
    print(f"  FETCH CHAIN SUMMARY")
    print(f"{'='*60}")
    for script_name, ok in results.items():
        print(f"  {'OK  ' if ok else 'FAIL'}  {script_name}")
    n_fail = sum(1 for ok in results.values() if not ok)
    if n_fail:
        print(f"\n  {n_fail} script(s) failed -- affected fields stay neutral, "
              f"continuing to readiness gate")

    ready = run_readiness_gate(args.sport, args.date)
    sys.exit(0 if ready else 1)


if __name__ == "__main__":
    main()
