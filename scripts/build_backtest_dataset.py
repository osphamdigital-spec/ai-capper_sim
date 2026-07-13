#!/usr/bin/env python3
"""
build_backtest_dataset.py  --  Assemble a backtest dataset from captured slates.

WHAT THIS DOES
--------------
For every day in a date range it stitches together THREE sources into one
per-game record, then writes dataset.csv + dataset.json:

  1. temp/<date>/prompt.md      -- the pick-time market snapshot Mark captured
                                   at slate-build time (hours pre-game): moneyline,
                                   totals, best-book lines, team form, starters,
                                   park factor. This is the ONE thing that cannot
                                   be re-fetched later, so it is the anchor.

  2. temp/<date>/_watch.json     -- (only exists for a few days) the JIT watcher's
                                   structured record: mlb_game_pk per game AND the
                                   actual roster picks that fired (side/market/
                                   price/units/reason). Lets you grade real picks.

  3. MLB Stats API (statsapi)    -- fetched live by this script: FINAL scores,
                                   confirmed batting-order lineups, and confirmed
                                   probable starters. These are the outcomes +
                                   the true confirmed lineups (the prompt.md
                                   lineups were only projections at build time).

DESIGN NOTES (per project conventions)
--------------------------------------
* sport + date range are PARAMETERS, never hardcoded (--sport, --start, --end).
* No fabricated odds: the market snapshot comes only from prompt.md. If a book
  price was flagged suspect at capture time we store None, we do not invent one.
* The MLB API call is the only step that needs network. In the Cowork sandbox
  that host is proxy-blocked, so run this ON YOUR MACHINE (same place the repo's
  fetch_*.py already reach statsapi). If the fetch fails the script still emits
  every row with odds/form/picks filled and result/lineup fields left null, and
  prints a warning -- so you can inspect the parse offline, then run for real.

USAGE
-----
  python scripts/build_backtest_dataset.py                 # last 20 days, mlb
  python scripts/build_backtest_dataset.py --start 2026-06-15 --end 2026-07-05
  python scripts/build_backtest_dataset.py --no-api        # skip results (parse only)
"""

import argparse
import csv
import datetime as dt
import json
import re
import sys
import urllib.request
from pathlib import Path

# --------------------------------------------------------------------------
# CONFIG
# --------------------------------------------------------------------------

# Repo root = parent of this scripts/ dir. Everything is resolved relative to it
# so the script is location-independent.
REPO_ROOT = Path(__file__).resolve().parent.parent

# statsapi sportId per sport keyword. MLB = 1. Kept as a dict so the sport stays
# a parameter rather than a magic number buried in the URL.
SPORT_ID = {"mlb": 1}

# statsapi teamId -> the abbreviation style used in the prompt.md GAME headers.
# We join API games to prompt games by (away_abbr, home_abbr) on days that have
# no _watch.json (which otherwise gives us mlb_game_pk directly). Keyed by the
# stable numeric teamId so a franchise rename never breaks the join.
TEAM_ABBR = {
    108: "LAA", 109: "AZ",  110: "BAL", 111: "BOS", 112: "CHC", 113: "CIN",
    114: "CLE", 115: "COL", 116: "DET", 117: "HOU", 118: "KC",  119: "LAD",
    120: "WAS", 121: "NYM", 133: "ATH", 134: "PIT", 135: "SD",  136: "SEA",
    137: "SF",  138: "STL", 139: "TB",  140: "TEX", 141: "TOR", 142: "MIN",
    143: "PHI", 144: "ATL", 145: "CHW", 146: "MIA", 147: "NYY",
}

# Abbreviation aliases: prompt headers and FORM lines are not always identical
# (WAS vs WSH, CHW vs CWS, AZ vs ARI, ATH vs OAK ...). We normalise both sides
# to a canonical token before comparing so the join is robust to that drift.
ABBR_ALIASES = {
    "WSH": "WAS", "CWS": "CHW", "ARI": "AZ", "OAK": "ATH", "ATHL": "ATH",
    "SDP": "SD", "SFG": "SF", "TBR": "TB", "KCR": "KC",
}


def canon_abbr(a: str) -> str:
    """Normalise a team abbreviation to its canonical token."""
    a = a.strip().upper()
    return ABBR_ALIASES.get(a, a)


# --------------------------------------------------------------------------
# prompt.md PARSER
# --------------------------------------------------------------------------
# The slate file is plain text with one block per game. Field labels drifted
# over time (older days: "TEAM FORM"/"STARTING PITCHERS"; newer days:
# "FORM"/"SP"), but the odds lines and the "Away:/Home:" starter lines are
# stable across all days, so we key off those and treat form as best-effort.

# GAME header:  "GAME 3: DET @ TEX  4:06 PM ET  Globe Life Field"
RE_GAME_HDR = re.compile(r"^GAME\s+\d+:\s+(\w+)\s+@\s+(\w+)\s+(.+?ET)\s{2,}(.+?)\s*$")

# Main market line: "  ML:-161/+138  RL:-107/-112  TT:10.0(-119/-105)"
RE_ML = re.compile(r"ML:([+-]\d+)/([+-]\d+)")
RE_TT = re.compile(r"TT:([\d.]+)\(([+-]\d+)/([+-]\d+)\)")

# Best-book line:
#   "best-ML:-159 (LowVig.ag)/+144 (LowVig.ag) best-TT:O-104 (FanDuel)/U[...suspect...]"
# A price may be a real "[+-]\d+" OR a "[price flagged as suspect ...]" placeholder,
# which we store as None (never fabricate).
RE_BEST_ML = re.compile(
    r"best-ML:\s*(\[[^\]]*\]|[+-]\d+)(?:\s*\(([^)]*)\))?\s*/\s*(\[[^\]]*\]|[+-]\d+)(?:\s*\(([^)]*)\))?"
)
RE_BEST_TT = re.compile(
    r"best-TT:\s*O(\[[^\]]*\]|[+-]\d+)(?:\s*\(([^)]*)\))?\s*/\s*U(\[[^\]]*\]|[+-]\d+)(?:\s*\(([^)]*)\))?"
)

# FORM line: "PIT 44-45 L10:5-5 rdiff:+21 away 21-23 RS/RA:5.1/4.9 L10RS:6.4 ..."
RE_FORM = re.compile(
    r"^\s*([A-Z]{2,4})\s+(\d+)-(\d+)\s+L10:(\d+)-(\d+)\s+rdiff:([+-]?\d+).*?RS/RA:([\d.]+)/([\d.]+)"
)

# Starter line: "  Away: Jack Flaherty RHP 1-8 | ERA 4.97 FIP 3.89 ..."
RE_SP = re.compile(
    r"^\s*(Away|Home):\s+(.+?)\s+(RHP|LHP)\b.*?ERA\s+([\d.]+|--)(?:\s+FIP\s+([\d.]+|--))?"
)

# TBD starter: "  Away: TBD" -- starter not yet confirmed at capture time.
RE_SP_TBD = re.compile(r"^\s*(Away|Home):\s*TBD\s*$")

# Park factor -- two formats seen across days:
#   old: "  Park factor: 102 (3yr) | HR: 108 | Runs: 104"
#   new: "PARK Nationals Park: factor 103(3yr) HR 106 Runs 106"
RE_PARK = re.compile(r"Park factor:\s*(\d+).*?HR:\s*(\d+).*?Runs:\s*(\d+)")
RE_PARK2 = re.compile(r"^PARK .*?:\s*factor\s*(\d+).*?HR\s*(\d+).*?Runs\s*(\d+)")


def _price(tok):
    """'[suspect...]' -> None ; '+144' -> 144 (int)."""
    if tok is None or tok.startswith("["):
        return None
    return int(tok)


def _num(tok):
    """'--' -> None ; '4.97' -> 4.97 (float)."""
    if tok in (None, "--"):
        return None
    return float(tok)


def parse_prompt(path: Path) -> dict:
    """
    Parse one prompt.md into {(away_abbr, home_abbr): game_dict}.
    Keys use canonical abbreviations so they line up with the API join.
    """
    text = path.read_text(encoding="utf-8", errors="replace")

    # Split the file into blocks, one per "GAME N:" header. re.split keeps the
    # text between headers; we re-attach each header to its following body.
    parts = re.split(r"(?m)^(GAME\s+\d+:.*)$", text)
    games = {}
    # parts = [preamble, hdr1, body1, hdr2, body2, ...]
    for i in range(1, len(parts), 2):
        block = parts[i] + "\n" + (parts[i + 1] if i + 1 < len(parts) else "")
        g = _parse_block(block)
        if g:
            games[(g["away_abbr"], g["home_abbr"])] = g
    return games


def _parse_block(block: str):
    lines = block.splitlines()
    m = RE_GAME_HDR.match(lines[0])
    if not m:
        return None
    away, home, time_et, venue = m.groups()
    g = {
        "away_abbr": canon_abbr(away),
        "home_abbr": canon_abbr(home),
        "time_et": time_et.strip(),
        "venue": venue.strip(),
        # market
        "ml_away": None, "ml_home": None,
        "total_line": None, "total_over_price": None, "total_under_price": None,
        "best_ml_away": None, "best_ml_away_book": None,
        "best_ml_home": None, "best_ml_home_book": None,
        "best_over_price": None, "best_over_book": None,
        "best_under_price": None, "best_under_book": None,
        # form (best-effort)
        "away_record": None, "home_record": None,
        "away_l10": None, "home_l10": None,
        "away_rdiff": None, "home_rdiff": None,
        "away_rs": None, "away_ra": None, "home_rs": None, "home_ra": None,
        # starters as listed at capture time (projected)
        "away_sp_prompt": None, "away_sp_hand": None, "away_sp_era": None, "away_sp_fip": None,
        "home_sp_prompt": None, "home_sp_hand": None, "home_sp_era": None, "home_sp_fip": None,
        # park
        "park_factor": None, "park_hr": None, "park_runs": None,
    }

    form_seen = 0  # first FORM line = away, second = home
    for ln in lines:
        if g["ml_away"] is None:
            mm = RE_ML.search(ln)
            if mm:
                g["ml_away"], g["ml_home"] = int(mm.group(1)), int(mm.group(2))
        if g["total_line"] is None:
            tt = RE_TT.search(ln)
            if tt:
                g["total_line"] = float(tt.group(1))
                g["total_over_price"] = int(tt.group(2))
                g["total_under_price"] = int(tt.group(3))
        if "best-ML:" in ln:
            bm = RE_BEST_ML.search(ln)
            if bm:
                g["best_ml_away"] = _price(bm.group(1)); g["best_ml_away_book"] = bm.group(2)
                g["best_ml_home"] = _price(bm.group(3)); g["best_ml_home_book"] = bm.group(4)
            bt = RE_BEST_TT.search(ln)
            if bt:
                g["best_over_price"] = _price(bt.group(1)); g["best_over_book"] = bt.group(2)
                g["best_under_price"] = _price(bt.group(3)); g["best_under_book"] = bt.group(4)
        fm = RE_FORM.match(ln)
        if fm and form_seen < 2:
            side = "away" if form_seen == 0 else "home"
            g[f"{side}_record"] = f"{fm.group(2)}-{fm.group(3)}"
            g[f"{side}_l10"] = f"{fm.group(4)}-{fm.group(5)}"
            g[f"{side}_rdiff"] = int(fm.group(6))
            g[f"{side}_rs"] = float(fm.group(7))
            g[f"{side}_ra"] = float(fm.group(8))
            form_seen += 1
        tbd = RE_SP_TBD.match(ln)
        if tbd:
            side = "away" if tbd.group(1) == "Away" else "home"
            g[f"{side}_sp_prompt"] = "TBD"  # explicit: no confirmed starter at capture
        sp = RE_SP.match(ln)
        if sp:
            side = "away" if sp.group(1) == "Away" else "home"
            g[f"{side}_sp_prompt"] = sp.group(2).strip()
            g[f"{side}_sp_hand"] = sp.group(3)
            g[f"{side}_sp_era"] = _num(sp.group(4))
            g[f"{side}_sp_fip"] = _num(sp.group(5))
        pk = RE_PARK.search(ln) or RE_PARK2.match(ln)
        if pk:
            g["park_factor"] = int(pk.group(1))
            g["park_hr"] = int(pk.group(2))
            g["park_runs"] = int(pk.group(3))

    return g


# --------------------------------------------------------------------------
# _watch.json PARSER (recorded picks + mlb_game_pk)
# --------------------------------------------------------------------------

def parse_watch(path: Path) -> dict:
    """
    {(away_abbr, home_abbr): {'mlb_game_pk': int, 'picks': [ {model,...}, ... ]}}
    Only present for a handful of days; absent days simply have no recorded picks.
    """
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for gm in data.get("games", {}).values():
        # matchup like "SF @ MIA"
        m = re.match(r"(\w+)\s*@\s*(\w+)", gm.get("matchup", ""))
        if not m:
            continue
        key = (canon_abbr(m.group(1)), canon_abbr(m.group(2)))
        out[key] = {
            "mlb_game_pk": gm.get("mlb_game_pk"),
            "picks": gm.get("models", []),
        }
    return out


# --------------------------------------------------------------------------
# MLB STATS API (finals + confirmed lineups + confirmed starters)
# --------------------------------------------------------------------------

def fetch_mlb_day(date: str, sport: str) -> dict:
    """
    Return {(away_abbr, home_abbr): api_game_dict} for one date.
    Uses the schedule endpoint hydrated with lineups + probablePitcher, which
    returns everything for the whole slate in a single request.

    Raises on network failure; caller decides whether to continue without results.
    """
    sid = SPORT_ID[sport]
    url = (
        f"https://statsapi.mlb.com/api/v1/schedule"
        f"?sportId={sid}&date={date}&hydrate=lineups,probablePitcher"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "ai-capper-sim/backtest"})
    with urllib.request.urlopen(req, timeout=30) as r:
        payload = json.load(r)

    out = {}
    dates = payload.get("dates", [])
    if not dates:
        return out
    for gm in dates[0].get("games", []):
        away_t = gm["teams"]["away"]["team"]
        home_t = gm["teams"]["home"]["team"]
        akey = canon_abbr(TEAM_ABBR.get(away_t["id"], away_t.get("name", "")[:3]))
        hkey = canon_abbr(TEAM_ABBR.get(home_t["id"], home_t.get("name", "")[:3]))

        def lineup(players):
            # lineups.homePlayers / awayPlayers are already in batting order.
            return [p.get("fullName") for p in players] if players else []

        lu = gm.get("lineups", {}) or {}
        away_pp = gm["teams"]["away"].get("probablePitcher") or {}
        home_pp = gm["teams"]["home"].get("probablePitcher") or {}
        out[(akey, hkey)] = {
            "mlb_game_pk": gm.get("gamePk"),
            "status": gm.get("status", {}).get("detailedState"),
            "away_score": gm["teams"]["away"].get("score"),
            "home_score": gm["teams"]["home"].get("score"),
            "away_sp_confirmed": away_pp.get("fullName"),
            "home_sp_confirmed": home_pp.get("fullName"),
            "away_lineup": lineup(lu.get("awayPlayers")),
            "home_lineup": lineup(lu.get("homePlayers")),
        }
    return out


# --------------------------------------------------------------------------
# MERGE + DERIVED RESULT FIELDS
# --------------------------------------------------------------------------

def build_row(date, key, prompt_g, watch_g, api_g):
    """Combine the three sources for one game and derive outcome fields."""
    row = {"date": date, "away": key[0], "home": key[1]}
    row.update(prompt_g)

    # recorded picks (may be absent)
    row["recorded_picks"] = watch_g.get("picks", []) if watch_g else []
    row["mlb_game_pk"] = (watch_g or {}).get("mlb_game_pk") or (api_g or {}).get("mlb_game_pk")

    # results + confirmed data from the API (may be absent if --no-api / fetch failed)
    for f in ("status", "away_score", "home_score", "away_sp_confirmed",
              "home_sp_confirmed", "away_lineup", "home_lineup"):
        row[f] = (api_g or {}).get(f)

    # Derived outcome fields, only when we have a final score.
    a, h = row.get("away_score"), row.get("home_score")
    if a is not None and h is not None:
        row["total_runs"] = a + h
        row["ml_winner"] = "away" if a > h else ("home" if h > a else "push")
        if row.get("total_line") is not None:
            tot = row["total_runs"]
            line = row["total_line"]
            row["total_result"] = "over" if tot > line else ("under" if tot < line else "push")
        else:
            row["total_result"] = None
    else:
        row["total_runs"] = row["ml_winner"] = row["total_result"] = None

    return row


# --------------------------------------------------------------------------
# OUTPUT
# --------------------------------------------------------------------------

# Column order for the flat CSV. Nested fields (lineups, recorded_picks) are
# JSON-encoded into a single cell so the CSV stays one-row-per-game.
CSV_COLS = [
    "date", "away", "home", "time_et", "venue", "mlb_game_pk", "status",
    "ml_away", "ml_home", "best_ml_away", "best_ml_away_book",
    "best_ml_home", "best_ml_home_book",
    "total_line", "total_over_price", "total_under_price",
    "best_over_price", "best_over_book", "best_under_price", "best_under_book",
    "away_record", "home_record", "away_l10", "home_l10",
    "away_rdiff", "home_rdiff", "away_rs", "away_ra", "home_rs", "home_ra",
    "away_sp_prompt", "away_sp_hand", "away_sp_era", "away_sp_fip",
    "home_sp_prompt", "home_sp_hand", "home_sp_era", "home_sp_fip",
    "away_sp_confirmed", "home_sp_confirmed",
    "park_factor", "park_hr", "park_runs",
    "away_score", "home_score", "total_runs", "ml_winner", "total_result",
    "away_lineup", "home_lineup", "recorded_picks",
]


def write_outputs(rows, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    # JSON: full nested structure.
    (out_dir / "dataset.json").write_text(
        json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    # CSV: flat, nested cells JSON-encoded.
    with (out_dir / "dataset.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            flat = dict(r)
            for nested in ("away_lineup", "home_lineup", "recorded_picks"):
                flat[nested] = json.dumps(r.get(nested), ensure_ascii=False)
            w.writerow(flat)


# --------------------------------------------------------------------------
# DRIVER
# --------------------------------------------------------------------------

def daterange(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def main():
    ap = argparse.ArgumentParser(description="Build MLB backtest dataset from captured slates.")
    ap.add_argument("--sport", default="mlb", choices=sorted(SPORT_ID))
    ap.add_argument("--start", help="YYYY-MM-DD (default: end-19)")
    ap.add_argument("--end", help="YYYY-MM-DD (default: latest temp/ date)")
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    ap.add_argument("--out", default=None, help="output dir (default: <repo>/data/backtest)")
    ap.add_argument("--no-api", action="store_true", help="skip MLB API (parse odds/form/picks only)")
    args = ap.parse_args()

    repo = Path(args.repo_root)
    temp = repo / "temp"
    out_dir = Path(args.out) if args.out else repo / "data" / "backtest"

    # Resolve the date window. Default end = newest dated temp/ folder; start = 19 days back.
    all_dates = sorted(
        p.name for p in temp.iterdir()
        if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
    )
    if not all_dates:
        sys.exit(f"No dated slate folders under {temp}")
    end = dt.date.fromisoformat(args.end) if args.end else dt.date.fromisoformat(all_dates[-1])
    start = dt.date.fromisoformat(args.start) if args.start else end - dt.timedelta(days=19)

    rows, api_ok, api_fail = [], 0, 0
    for d in daterange(start, end):
        ds = d.isoformat()
        pfile = temp / ds / "prompt.md"
        if not pfile.exists():
            continue  # no slate captured that day

        prompt_games = parse_prompt(pfile)
        watch_games = parse_watch(temp / ds / "_watch.json")

        api_games = {}
        if not args.no_api:
            try:
                api_games = fetch_mlb_day(ds, args.sport)
                api_ok += 1
            except Exception as e:  # network/proxy/etc -- keep going without results
                api_fail += 1
                print(f"  [warn] {ds}: MLB API fetch failed ({e}); results left null", file=sys.stderr)

        for key, pg in prompt_games.items():
            row = build_row(ds, key, pg, watch_games.get(key), api_games.get(key))
            rows.append(row)

        graded = sum(1 for k in prompt_games if (api_games.get(k) or {}).get("away_score") is not None)
        note = f"{len(prompt_games)} games parsed"
        if not args.no_api:
            note += f", {graded} with results"
        if watch_games:
            note += ", +picks"
        print(f"{ds}: {note}")

    write_outputs(rows, out_dir)
    print(f"\nWrote {len(rows)} games -> {out_dir/'dataset.csv'} and dataset.json")
    if not args.no_api:
        print(f"MLB API: {api_ok} days ok, {api_fail} days failed")
        if api_fail and not api_ok:
            print("All API fetches failed -- run this on a machine that can reach "
                  "statsapi.mlb.com (same as your fetch_*.py).", file=sys.stderr)


if __name__ == "__main__":
    main()
