#!/usr/bin/env python
"""
scripts/fetch_method2_bundle.py  --  Method 2 pregame data bundle builder.

Reads every manifest_{model}_v1.json under docs/methods/method2/, unions all
requested sources, fetches/loads each ONCE, writes a frozen bundle to:
    results/{sport}/{date}/method2_bundle.json

The bundle's stats dict is keyed by EVERY alias name each model's manifest
declared, so each gate can be handed its exact source names without knowing
about other models.

Staleness rules (hard-fail, mirrors INPUT_CONTRACT discipline):
  - Live sources (mlb_api, savant): as_of timestamp must be on slate_date (US ET)
  - Static files: file mtime must be within MAX_STATIC_AGE_DAYS of slate_date

PA floor (per-player splits only):
  parse_splits() drops rows below MIN_PA = 25 before they reach the validator.
  Small-PA splits (< 25 PA) are noise for platoon reads and can mislead a gate;
  removing them upstream is cleaner than widening the sane-range bounds to silence
  legitimate-but-useless extreme values.  Pitcher and team-aggregate parsers are
  unaffected (no PA column / different grain).

Sane-range validation (two-tier rule — applies AFTER the PA floor):
  HARD REJECT (build abort) -- structurally impossible values that cannot come from a
    real ≥25-PA sample; signal a parse or data-corruption error:
      wOBA/AVG/OBP outside [0, 1]   |  BB%/K%/SwStr% outside [0, 100]
      wRC+ outside [-100, 400]       |  xFIP/SIERA outside [0, 15]
      ERA outside [0, 30]            |  negative IP or PA
    These abort the build immediately, naming the file and offending row.
    If any of these trigger after the PA floor is in place, it is a genuine
    parse/corruption signal — do NOT widen the bound; investigate the row.
  WARN-AND-KEEP -- statistically extreme but structurally valid values:
    values outside the soft bounds below (but within hard bounds) are logged as
    [WARN] and kept; the gate treats absent data as neutral anyway.

Usage:
    python scripts/fetch_method2_bundle.py --date 2026-06-30
    python scripts/fetch_method2_bundle.py --date 2026-06-30 --sport mlb
    python scripts/fetch_method2_bundle.py --date 2026-06-30 --dry-run
    python scripts/fetch_method2_bundle.py --date 2026-06-30 --max-static-age 5

Reads:
    docs/methods/method2/manifest_{model}_v1.json   (one per active model)
    data/{sport}/*.txt                               (static flat files)
    https://statsapi.mlb.com                         (MLB Stats API)
    https://baseballsavant.mlb.com                   (Baseball Savant CSV)

Writes:
    results/{sport}/{date}/method2_bundle.json        (atomic, UTF-8)
"""

import argparse
import csv
import io
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MLB_SCHEDULE_URL = (
    "https://statsapi.mlb.com/api/v1/schedule"
    "?sportId=1&date={date}&hydrate=team,probablePitcher"
)
MLB_PEOPLE_URL = "https://statsapi.mlb.com/api/v1/people?personIds={ids}"

# How many days of lineup_tracker history to retain in the bundle.
# Full-season history (80+ game days) inflates the bundle to 4+ MB; 14d is enough
# for any gate that checks recent flags or slot consistency.
TRACKER_DAYS = 14
SAVANT_WOBA_URL = (
    "https://baseballsavant.mlb.com/leaderboard/expected_statistics"
    "?type=batter&year={year}&position=&team=&min=10&csv=true"
)

METHOD2_DIR = ROOT / "docs" / "methods" / "method2"
STATIC_DIR  = ROOT / "data" / "mlb"   # static flat files confirmed here

# Approximate US Eastern offset (EDT summer; good enough for daily date compare)
EASTERN = timezone(timedelta(hours=-4))

# Default staleness window for static files (season stats updated every few days)
DEFAULT_STATIC_MAX_AGE = 3  # days

# Per-player splits (vs-LHP/vs-RHP/home/away) drop rows below this PA floor before
# reaching the sane-range validator.  Small-PA splits are noise for platoon reads
# and produce legitimately-extreme stats (wOBA > 1, wRC+ > 400) that would require
# widening the hard-reject bounds to silence — defeating their purpose.
# Removing them upstream is cleaner.  Pitcher and team-aggregate parsers are unaffected.
MIN_PA = 25

# Two-tier sane-range validation (applied AFTER the MIN_PA floor for per-player splits).
#
# HARD_REJECT: structurally impossible for a ≥25-PA sample. Triggers build abort.
# If any of these fire after the PA floor is in place, investigate the row —
# do NOT widen the bound.
HARD_REJECT: dict[str, tuple] = {
    "wOBA":   (0.0,  1.0),     # rate stat bounded at 1 for real samples
    "AVG":    (0.0,  1.0),     # hits/AB
    "OBP":    (0.0,  1.0),
    "BB%":    (0.0,  100.0),
    "K%":     (0.0,  100.0),
    "SwStr%": (0.0,  100.0),
    "wRC+":   (-100, 400),     # index; no ≥25-PA sample produces ±999
    "xFIP":   (0.0,  15.0),
    "SIERA":  (0.0,  15.0),
    "ERA":    (0.0,  30.0),
    "IP":     (0.0,  300.0),   # negative IP is impossible
    "PA":     (0,    2000),
}

# SOFT_WARN: statistically extreme but within hard bounds. Logged as [WARN], kept.
SOFT_WARN: dict[str, tuple] = {
    "wOBA":   (0.200, 0.600),
    "wRC+":   (20,    250),
    "SLG":    (0.0,   4.0),    # SLG can exceed 1 (extra bases); 4+ is extreme
    "OPS":    (0.0,   5.0),
    "xFIP":   (2.0,   7.0),
    "SIERA":  (2.0,   7.0),
    "ERA":    (0.0,   15.0),
    "K/9":    (0.0,   20.0),
    "BB/9":   (0.0,   12.0),
    "gmLI":   (0.0,   6.0),
    "K-BB%":  (-30.0, 45.0),
}

# Static files that require separate parsing logic
STATIC_PARSERS = {
    "splits_vs_LHP.txt",
    "splits_vs_RHP.txt",
    "Bullpen.txt",
    "lineup_tracker.txt",
    "pitchers_xfip_siera.txt",
    "pitchers_last14.txt",
    "pitchers_season_ld_gb_fb.txt",
    "team_barrels.txt",
    "splits_home.txt",
    "splits_away.txt",
    "park_factors_all.txt",
    "park_factors_roof_closed.txt",
}

# ---------------------------------------------------------------------------
# Manifest loading: read all manifest_{model}_v1.json and union sources
# ---------------------------------------------------------------------------
def load_manifests() -> dict:
    """
    Return a dict mapping each manifest source_name to its declaration.
    When two models declare the same static_file under different names, both
    alias names are recorded — the bundle stores data under all of them.

    Returns:
        {
          "splits_vs_LHP.txt": {
              "origin": "static",
              "aliases": ["splits_vs_LHP", "splits_vs_lhp", "vs_lhp", "splits_lhp"],
              "grain": "player",
          },
          "Bullpen.txt": { "origin": "static", "aliases": ["Bullpen","bullpen","bullpen_fatigue"], ... },
          ...mlb_api and savant sources keyed by (origin, name)...
        }
    """
    static_map: dict[str, dict] = {}    # static_file -> {origin, aliases, grain}
    live_map:   dict[str, dict] = {}    # "{origin}::{name}" -> {origin, name, aliases, fields, grain}

    for manifest_path in sorted(METHOD2_DIR.glob("manifest_*_v1.json")):
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        model = manifest_path.stem.replace("manifest_", "").replace("_v1", "")
        for src in manifest.get("sources", []):
            origin     = src["origin"]
            name       = src["name"]
            fields     = src.get("fields", [])
            grain      = src.get("grain", "player")
            static_f   = src.get("static_file", "")

            if origin == "static":
                if static_f not in static_map:
                    static_map[static_f] = {"origin": "static", "aliases": [], "grain": grain, "file": static_f}
                if name not in static_map[static_f]["aliases"]:
                    static_map[static_f]["aliases"].append(name)
            else:
                key = f"{origin}::{name}"
                if key not in live_map:
                    live_map[key] = {"origin": origin, "name": name, "aliases": [name],
                                     "fields": fields, "grain": grain}
                # fields is a union; aliases always just the declared name (live sources are not aliased)

    return {"static": static_map, "live": live_map}


def dry_run_plan(source_plan: dict, slate_date: str, sport: str) -> None:
    """Print what would be fetched / loaded; nothing is actually fetched."""
    print(f"\n{'='*60}")
    print(f"  DRY-RUN: method2 bundle for {sport.upper()} {slate_date}")
    print(f"{'='*60}")
    print(f"\nLIVE fetches that would be made:")
    print(f"  [mlb_api]  GET {MLB_SCHEDULE_URL.format(date=slate_date)}")
    for key, src in source_plan["live"].items():
        if src["origin"] == "mlb_api":
            print(f"  [mlb_api]  derived: {src['name']} (from schedule response)")
        elif src["origin"] == "savant":
            year = slate_date[:4]
            print(f"  [savant]   GET {SAVANT_WOBA_URL.format(year=year)}")
    print(f"\nStatic files that would be loaded from {STATIC_DIR}:")
    for fname, info in source_plan["static"].items():
        aliases = ", ".join(info["aliases"])
        print(f"  {fname:<35} -> aliases: {aliases}")
    print(f"\nBundle would be written to:")
    print(f"  results/{sport}/{slate_date}/method2_bundle.json")
    print(f"\n{'='*60}\n")


# ---------------------------------------------------------------------------
# HTTP helpers (stdlib urllib only)
# ---------------------------------------------------------------------------
def _http_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "ai-capper-sim/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "ai-capper-sim/1.0", "Accept": "text/csv"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


# ---------------------------------------------------------------------------
# Static file parsers
# ---------------------------------------------------------------------------
def _short_col(verbose_header: str) -> str:
    """Extract the short column name from a verbose FanGraphs header cell.

    'wRC+ wRC+ - Runs per PA...' -> 'wRC+'
    'BB% BB% - Walk...'          -> 'BB%'
    """
    return verbose_header.split(" ")[0].strip()


def _to_float(s: str, default=None):
    """Parse a FanGraphs numeric string (may have % or be empty)."""
    if s is None:
        return default
    s = s.strip().rstrip("%")
    if not s or s in ("-", ".", "—"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def _validate_row(row: dict, source_name: str, row_label: str = "") -> list[str]:
    """
    Two-tier sane-range check on a parsed data row.

    HARD_REJECT fields: raise RuntimeError on violation (build abort). These bounds
    are structurally impossible regardless of sample size — a violation means the row
    is corrupted or mis-parsed, not just statistically extreme.

    SOFT_WARN fields: return the list of out-of-soft-bounds fields (logged as [WARN],
    row is kept). These are legitimate small-sample extreme values.
    """
    soft_bad = []
    for field, (lo, hi) in HARD_REJECT.items():
        if field in row and row[field] is not None:
            try:
                fv = float(row[field])
                if not (lo <= fv <= hi):
                    raise RuntimeError(
                        f"[HARD REJECT] {source_name} row '{row_label}': "
                        f"{field}={fv} is outside structurally-impossible bound [{lo}, {hi}]. "
                        "This signals a parse/corruption error, not a small sample. "
                        "Check the static file and re-run."
                    )
            except (TypeError, ValueError):
                pass

    for field, (lo, hi) in SOFT_WARN.items():
        if field in row and row[field] is not None:
            try:
                fv = float(row[field])
                if not (lo <= fv <= hi):
                    soft_bad.append(f"{field}={fv}")
            except (TypeError, ValueError):
                pass

    return soft_bad


def parse_splits(path: Path) -> dict:
    """
    Parse splits_vs_LHP.txt / splits_vs_RHP.txt / splits_home.txt / splits_away.txt.
    Returns: {player_name: {name, Team, wOBA, wRC+, PA, AVG, BB%, K%, SLG, OBP, OPS}}
    Short column names extracted from verbose FanGraphs headers (first word).

    PA floor: rows with PA < MIN_PA are dropped before the sane-range check.
    Small-PA splits are noise for platoon reads and produce legitimately-extreme
    stats that would require widening the hard-reject bounds — removing them
    upstream keeps the bounds meaningful.  Pitcher/team parsers are unaffected.
    """
    result = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]

    # First non-empty line is the header
    raw_cols = lines[0].split("\t")
    cols = [_short_col(c) for c in raw_cols]
    # Expected: #, Name, Team, BB%, AVG, OBP, wRC+, PA, K%, SLG, wOBA, OPS
    if "Name" not in cols:
        print(f"  [WARN] {path.name}: unexpected header, skipping")
        return result

    dropped_pa = 0

    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < len(cols):
            continue
        row_data = {cols[i]: parts[i].strip() for i in range(len(cols))}
        player_name = row_data.get("Name", "").strip()
        if not player_name or player_name == "Name":  # skip duplicate headers
            continue

        # Parse numerics
        out: dict = {"name": player_name}
        for col in ("Team", "wOBA", "wRC+", "PA", "AVG", "BB%", "K%", "SLG", "OBP", "OPS"):
            raw = row_data.get(col, "")
            if col == "Team":
                out[col] = raw
            elif col in ("wRC+", "wOBA", "AVG", "BB%", "K%", "SLG", "OBP", "OPS"):
                out[col] = _to_float(raw)
            elif col == "PA":
                v = _to_float(raw)
                out[col] = int(v) if v is not None else None

        # Drop header-clutter and sub-floor rows before sane-range check.
        pa = out.get("PA")
        if pa is None or pa < 1:
            continue                    # header artefact
        if pa < MIN_PA:
            dropped_pa += 1
            continue                    # noise — too few PA for a meaningful split

        bad = _validate_row(out, path.name, player_name)
        if bad:
            print(f"  [WARN] {path.name} {player_name}: out-of-sane-range {bad}")

        result[player_name] = out

    print(f"  [PA floor] {path.name}: dropped {dropped_pa} rows with PA < {MIN_PA}")
    return result


def parse_pitchers(path: Path) -> dict:
    """
    Parse pitchers_xfip_siera.txt, pitchers_last14.txt, pitchers_season_ld_gb_fb.txt.
    Returns: {player_name: {name, Team, xFIP, SIERA, K/9, BB/9, K-BB%, IP, gmLI, Stuff+, ...}}
    """
    result = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return result

    raw_cols = lines[0].split("\t")
    cols = [_short_col(c) for c in raw_cols]
    if "Name" not in cols:
        print(f"  [WARN] {path.name}: unexpected header, skipping")
        return result

    float_fields = {"K/9", "BB/9", "K-BB%", "xFIP", "SIERA", "IP", "gmLI",
                    "Stuff+", "LD%", "GB%", "FB%"}

    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < len(cols):
            continue
        row_data = {cols[i]: parts[i].strip() for i in range(len(cols))}
        player_name = row_data.get("Name", "").strip()
        if not player_name or player_name == "Name":
            continue

        out: dict = {"name": player_name}
        for col, raw in row_data.items():
            if col in ("#",):
                continue
            if col in float_fields:
                # K-BB% may carry a % sign; strip it
                out[col] = _to_float(raw.rstrip("%"))
            else:
                out[col] = raw.strip() if raw else None

        bad = _validate_row(out, path.name)
        if bad:
            print(f"  [WARN] {path.name} {player_name}: {bad}")

        result[player_name] = out

    return result


def parse_team_barrels(path: Path) -> dict:
    """
    Parse team_barrels.txt.
    Returns: {team_abbr: {Barrel%, HardHit%, GB%, FB%, Pull%, LA}}
    """
    result = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return result
    raw_cols = lines[0].split("\t")
    cols = [_short_col(c) for c in raw_cols]
    if "Team" not in cols:
        print(f"  [WARN] {path.name}: unexpected header")
        return result

    float_fields = {"Barrel%", "HardHit%", "GB%", "FB%", "Pull%", "LA"}
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < len(cols):
            continue
        row_data = {cols[i]: parts[i].strip() for i in range(len(cols))}
        team = row_data.get("Team", "").strip()
        if not team or team == "Team":
            continue
        out: dict = {}
        for col, raw in row_data.items():
            if col in float_fields:
                out[col] = _to_float(raw.rstrip("%"))
            elif col != "#":
                out[col] = raw
        result[team] = out
    return result


def parse_park_factors(path: Path) -> dict:
    """
    Parse park_factors_all.txt / park_factors_roof_closed.txt.
    Returns: {team_abbr_or_park: {Park Factor, wOBAcon, ...}}
    """
    result = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return result
    raw_cols = lines[0].split("\t")
    cols = [_short_col(c) for c in raw_cols]

    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        row_data = {cols[i]: parts[i].strip() for i in range(min(len(cols), len(parts)))}
        # Key by second column if first is a rank number
        key = None
        for k in ("Team", "Park"):
            if k in row_data and row_data[k].strip():
                key = row_data[k].strip()
                break
        if not key:
            # Try second column as team identifier
            if len(parts) > 1:
                key = parts[1].strip()
        if not key or key in cols:
            continue
        out: dict = {}
        for col, raw in row_data.items():
            if col == "#":
                continue
            v = _to_float(raw.rstrip("%"))
            out[col] = v if v is not None else raw
        result[key] = out
    return result


def parse_bullpen(path: Path) -> tuple:
    """
    Parse Bullpen.txt.
    Returns:
        list_data: [{player_name, team, appearances_last_6d, ERA, IP, K%, BB%, SwStr%, gmLI, role}]
            -- suitable for 'Bullpen' and 'bullpen' aliases
        fatigue_data: {player_name: {appearances_6d, season_IP, SwStr%, team}}
            -- suitable for 'bullpen_fatigue' alias
    """
    list_data = []
    fatigue_data = {}

    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    # Find the main header row: "TEAM\tPLAYER\tTHR\t..."
    header_idx = None
    header_cols: list[str] = []
    day_indices: list[int] = []   # column indices for the 6 day columns

    for i, line in enumerate(lines):
        parts = line.split("\t")
        if parts and parts[0].strip() == "TEAM" and len(parts) > 4:
            header_idx = i
            header_cols = [c.strip() for c in parts]
            break

    if header_idx is None:
        print(f"  [WARN] {path.name}: cannot locate TEAM header row")
        return list_data, fatigue_data

    # Identify the 6 day columns: they come after PROJECTED ROLE and before the P/IP season stats
    # Day column headers contain a date pattern like "Mon 6/29" or "Sun 6/28"
    # They appear between index 4 and the start of the trailing season stats
    for j, col in enumerate(header_cols):
        # Day headers match "Mon/Tue/Wed/Thu/Fri/Sat/Sun" followed by date
        day_name = col.split(" ")[0] if col else ""
        if day_name in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun") and j >= 4:
            day_indices.append(j)

    # After day cols, stats start with "P" (total pitches) then "IP", "G", "IP", "ERA", ...
    # Find index of "P" column that follows the day columns
    season_stat_cols = ["P", "IP", "G", "IP", "ERA", "Sv", "HLD", "SD", "MD",
                        "SwStr%", "K%", "K/9", "BB%", "BB/9"]

    def _find_col(name: str, after_idx: int = 0) -> int:
        for j in range(after_idx, len(header_cols)):
            if header_cols[j].split(" ")[0] == name:
                return j
        return -1

    era_idx   = _find_col("ERA")
    ip_idx    = _find_col("IP", after_idx=1)   # second IP column (season total)
    swstr_idx = _find_col("SwStr%")
    kpct_idx  = _find_col("K%")
    bbpct_idx = _find_col("BB%")

    current_team = ""
    for line in lines[header_idx + 1:]:
        parts = [c.strip() for c in line.split("\t")]
        if not any(parts):
            continue
        if len(parts) < 4:
            continue

        # Skip duplicate header rows
        if parts[0] == "TEAM":
            continue

        # Team section header rows: cols 0-3 may have a team label in col 0 and rest empty/notes
        # A genuine team label row (like "Athletics") has no pitcher data
        # Detect: col 1 (PLAYER) is empty and col 0 is non-empty short string
        if not parts[1] and parts[0] and len(parts[0]) <= 40:
            current_team = parts[0]
            continue

        # Data row: col 0 = team abbr (3-4 chars), col 1 = player name
        team_cell = parts[0]
        player_cell = parts[1] if len(parts) > 1 else ""
        if not player_cell:
            continue

        # Update current_team from team cell if present (3-4 char abbr)
        if len(team_cell) <= 4 and team_cell and team_cell != current_team:
            current_team = team_cell

        # Appearances last 6 days: count non-empty day cells
        apps = 0
        for di in day_indices:
            if di < len(parts) and parts[di]:
                apps += 1

        era     = _to_float(parts[era_idx])   if era_idx   >= 0 and era_idx   < len(parts) else None
        ip_seas = _to_float(parts[ip_idx])    if ip_idx    >= 0 and ip_idx    < len(parts) else None
        swstr   = _to_float(parts[swstr_idx].rstrip("%")) if swstr_idx >= 0 and swstr_idx < len(parts) else None
        kpct    = _to_float(parts[kpct_idx].rstrip("%"))  if kpct_idx  >= 0 and kpct_idx  < len(parts) else None
        bbpct   = _to_float(parts[bbpct_idx].rstrip("%")) if bbpct_idx >= 0 and bbpct_idx < len(parts) else None
        role    = parts[3] if len(parts) > 3 else ""
        hand    = parts[2] if len(parts) > 2 else ""

        rec = {
            "player_name":        player_cell,
            "team":               current_team,
            "hand":               hand,
            "role":               role,
            "appearances_last_6d": apps,
            "ERA":                era,
            "IP":                 ip_seas,
            "SwStr%":             swstr,
            "K%":                 kpct,
            "BB%":                bbpct,
        }
        list_data.append(rec)
        fatigue_data[player_cell] = {
            "appearances_6d": apps,
            "season_IP":      ip_seas,
            "SwStr%":         swstr,
            "team":           current_team,
        }

    return list_data, fatigue_data


def parse_lineup_tracker(path: Path, player_team_map: dict, slate_date: str = "") -> tuple:
    """
    Parse lineup_tracker.txt.
    lineup_tracker.txt has no Team column; we use player_team_map (from splits files)
    to assign teams. Players not in the map are placed under team key 'unknown'.

    Returns:
        team_dict:   {team_abbr: [{player, team, date, slot, flag}]}
            -- for 'lineup_tracker' alias (deepseek, chatgpt, gemini etc.)
        status_dict: {player_name: {status: 'ACTIVE'|'INJ'|'IL'|..., slot: int|None}}
            -- for 'lineup_status' alias (qwen)
    """
    team_dict:   dict[str, list] = {}
    status_dict: dict[str, dict] = {}
    FLAGS = {"INJ", "IL", "AAA", "SUSP", "DNP"}

    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if not lines:
        return team_dict, status_dict

    # Find header row: starts with "Name\tRole\t..."
    header_idx = None
    date_cols: list[tuple[int, str]] = []   # (col_index, "YYYY-MM-DD")

    for i, line in enumerate(lines):
        parts = line.split("\t")
        if parts and parts[0].strip() == "Name" and len(parts) > 3:
            header_idx = i
            # Parse date columns (index >= 4): format "Mon 6/29 vs. R" -> "2026-06-29"
            for j in range(4, len(parts)):
                hdr = parts[j].strip()
                # Extract "M/D" part between day-name and " vs."
                tokens = hdr.split()
                if len(tokens) >= 2 and tokens[0] in ("Mon","Tue","Wed","Thu","Fri","Sat","Sun"):
                    date_str = tokens[1]   # e.g. "6/29"
                    try:
                        m, d = date_str.split("/")
                        # Use current year; if month < current month it's prior year (not applicable)
                        # We don't know the year from the header; parse it from the file mtime
                        date_cols.append((j, f"{m}/{d}"))
                    except ValueError:
                        pass
            break

    if header_idx is None:
        print(f"  [WARN] {path.name}: cannot find Name header row")
        return team_dict, status_dict

    # Determine year and cutoff: keep only last TRACKER_DAYS of entries
    if slate_date:
        year_str = slate_date[:4]
        cutoff   = date.fromisoformat(slate_date) - timedelta(days=TRACKER_DAYS)
    else:
        year_str = str(datetime.fromtimestamp(path.stat().st_mtime).year)
        cutoff   = None

    def _parse_date(m_d: str) -> str:
        try:
            m, d = m_d.split("/")
            return f"{year_str}-{int(m):02d}-{int(d):02d}"
        except Exception:
            return m_d

    def _parse_cell(cell: str) -> tuple:
        """Return (slot: int|None, flag: str) from a cell like 'SS ( 1 )' or 'INJ'."""
        cell = cell.strip()
        if not cell:
            return None, ""
        if cell in FLAGS:
            return None, cell
        # Pattern: "POS ( N )"
        if "(" in cell and ")" in cell:
            inner = cell[cell.index("(")+1:cell.index(")")].strip()
            try:
                return int(inner), ""
            except ValueError:
                return None, ""
        return None, ""

    for line in lines[header_idx + 1:]:
        parts = line.split("\t")
        if not parts or not parts[0].strip():
            continue
        player_name = parts[0].strip()
        if player_name == "Name":   # duplicate header
            continue

        team = player_team_map.get(player_name, "unknown")

        # Determine most recent status: scan date_cols left-to-right (leftmost = most recent)
        latest_status = "ACTIVE"
        latest_slot   = None
        for col_idx, m_d in date_cols:
            if col_idx >= len(parts):
                continue
            cell = parts[col_idx].strip()
            if not cell:
                continue
            slot, flag = _parse_cell(cell)
            if flag in FLAGS:
                latest_status = flag
                latest_slot   = None
                break
            if slot is not None:
                latest_status = "ACTIVE"
                latest_slot   = slot
                break

        status_dict[player_name] = {"status": latest_status, "slot": latest_slot}

        # Build per-player history list for team_dict (last TRACKER_DAYS only)
        history = []
        for col_idx, m_d in date_cols:
            if col_idx >= len(parts):
                continue
            cell = parts[col_idx].strip()
            if not cell:
                continue
            date_str = _parse_date(m_d)
            # Trim to recent window
            if cutoff:
                try:
                    entry_date = date.fromisoformat(date_str)
                    if entry_date < cutoff:
                        continue
                except ValueError:
                    pass
            slot, flag = _parse_cell(cell)
            entry = {
                "player": player_name,
                "team":   team,
                "date":   date_str,
                "slot":   slot,
                "flag":   flag,
            }
            history.append(entry)

        if team not in team_dict:
            team_dict[team] = []
        team_dict[team].extend(history)

    return team_dict, status_dict


# ---------------------------------------------------------------------------
# Live fetchers
# ---------------------------------------------------------------------------
def fetch_slate(slate_date: str, sport: str) -> tuple:
    """
    Call MLB Stats API schedule endpoint.
    Returns:
        games: [{game_id, away_abbr, away_id, home_abbr, home_id}]
        team_set: set of team abbreviations on today's slate
        schedule_raw: raw API response (for probable_starters extraction)
    """
    url = MLB_SCHEDULE_URL.format(date=slate_date)
    print(f"  [mlb_api] GET schedule {slate_date}")
    data = _http_get_json(url)

    games = []
    team_set: set[str] = set()

    for date_block in data.get("dates", []):
        for game in date_block.get("games", []):
            gid   = str(game.get("gamePk", ""))
            teams = game.get("teams", {})
            away  = teams.get("away", {}).get("team", {})
            home  = teams.get("home", {}).get("team", {})
            away_abbr = away.get("abbreviation", "")
            home_abbr = home.get("abbreviation", "")
            away_id   = away.get("id")
            home_id   = home.get("id")
            if away_abbr and home_abbr:
                games.append({
                    "game_id":   gid,
                    "away_abbr": away_abbr,
                    "away_id":   away_id,
                    "home_abbr": home_abbr,
                    "home_id":   home_id,
                })
                team_set.add(away_abbr)
                team_set.add(home_abbr)

    return games, team_set, data


def fetch_probable_starters(schedule_raw: dict) -> dict:
    """
    Extract probable starters from the schedule API response, then batch-fetch
    pitchHand from /api/v1/people (schedule hydration does not include it).
    Returns: {team_abbr: {full_name, pitch_hand, team_id, pitcher_id}}
    """
    starters: dict[str, dict] = {}
    pitcher_ids: list[int] = []

    for date_block in schedule_raw.get("dates", []):
        for game in date_block.get("games", []):
            for side in ("away", "home"):
                team_info = game.get("teams", {}).get(side, {})
                abbr      = team_info.get("team", {}).get("abbreviation", "")
                team_id   = team_info.get("team", {}).get("id")
                pitcher   = team_info.get("probablePitcher", {})
                if pitcher and abbr:
                    pid = pitcher.get("id")
                    starters[abbr] = {
                        "full_name":  pitcher.get("fullName", ""),
                        "pitch_hand": "",    # filled below
                        "team_id":    team_id,
                        "pitcher_id": pid,
                    }
                    if pid:
                        pitcher_ids.append(pid)

    # Batch-fetch pitchHand from /api/v1/people (schedule endpoint lacks it)
    if pitcher_ids:
        ids_str = ",".join(str(i) for i in set(pitcher_ids))
        url     = MLB_PEOPLE_URL.format(ids=ids_str)
        print(f"  [mlb_api]  batch pitchHand for {len(set(pitcher_ids))} pitchers")
        try:
            data    = _http_get_json(url)
            hand_map: dict[int, str] = {}
            for p in data.get("people", []):
                ph = p.get("pitchHand", {})
                if isinstance(ph, dict):
                    hand_map[p["id"]] = ph.get("code", "")
            for abbr, rec in starters.items():
                pid = rec.get("pitcher_id")
                if pid and pid in hand_map:
                    rec["pitch_hand"] = hand_map[pid].upper()
        except Exception as e:
            print(f"  [WARN] pitchHand batch fetch failed: {e} -- pitch_hand will be empty")

    return starters


def compute_team_splits(
    lhp_data: dict, rhp_data: dict, team_set: set
) -> dict:
    """
    Derive team-level wOBA_vs_LHP and wOBA_vs_RHP by PA-weighted average
    of the static player splits, filtered to teams on the slate.

    The MLB Stats API has no clean wOBA-by-hand endpoint so we derive from
    the static splits files (which carry actual wOBA values from FanGraphs).
    Declared origin in the manifest is 'mlb_api' but data is derived locally.
    """
    team_splits: dict[str, dict] = {}

    def _aggregate(data: dict, split_key: str) -> dict:
        acc: dict[str, list] = {}   # team -> [(wOBA, PA)]
        for player_name, row in data.items():
            team = row.get("Team", "")
            if not team or team not in team_set:
                continue
            woba = row.get("wOBA")
            pa   = row.get("PA")
            if woba is not None and pa is not None:
                try:
                    acc.setdefault(team, []).append((float(woba), int(pa)))
                except (TypeError, ValueError):
                    pass
        result: dict = {}
        for team, pairs in acc.items():
            total_pa = sum(p for _, p in pairs)
            if total_pa > 0:
                wavg = sum(w * p for w, p in pairs) / total_pa
                result[team] = round(wavg, 4)
        return result

    vs_lhp = _aggregate(lhp_data, "LHP")
    vs_rhp = _aggregate(rhp_data, "RHP")

    for team in team_set:
        team_splits[team] = {
            "wOBA_vs_LHP": vs_lhp.get(team),
            "wOBA_vs_RHP": vs_rhp.get(team),
        }

    return team_splits


def fetch_savant_woba(year: str) -> dict:
    """
    Fetch player season wOBA from Baseball Savant expected stats leaderboard.
    Returns: {player_name: wOBA_float}
    """
    url = SAVANT_WOBA_URL.format(year=year)
    print(f"  [savant]   GET expected stats {year}")
    try:
        text = _http_get_text(url)
    except urllib.error.HTTPError as e:
        print(f"  [savant]   HTTP {e.code} -- returning empty (gate will treat as neutral)")
        return {}

    # Savant CSV starts with a UTF-8 BOM (﻿) and uses "last_name, first_name"
    # as the combined name column.  Strip the BOM before parsing so DictReader
    # sees the first column as 'last_name, first_name' rather than a BOM-mangled
    # fragment split at the comma.
    text = text.lstrip("﻿")

    result: dict[str, float] = {}
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        # Savant column: "last_name, first_name" -> "Wood, James"
        # Fall back to legacy key names in case the format ever changes.
        raw_name = (
            row.get("last_name, first_name")
            or row.get("player_name")
            or row.get("name")
            or ""
        ).strip()
        # Normalise to "First Last" order (Savant returns "Last, First")
        if "," in raw_name:
            last, first = raw_name.split(",", 1)
            name = f"{first.strip()} {last.strip()}"
        else:
            name = raw_name

        raw_woba = (row.get("woba") or row.get("w_oba") or "").strip()
        if name and raw_woba:
            v = _to_float(raw_woba)
            if v is not None:
                result[name] = v

    return result


# ---------------------------------------------------------------------------
# Staleness checks (HARD FAIL on violation)
# ---------------------------------------------------------------------------
def _now_et() -> datetime:
    return datetime.now(tz=EASTERN)


def check_live_staleness(source_name: str, fetch_time: datetime, slate_date: str) -> None:
    """Assert fetch_time is on the same calendar day as slate_date (US Eastern)."""
    fetch_date = fetch_time.astimezone(EASTERN).date()
    slate      = date.fromisoformat(slate_date)
    if fetch_date != slate:
        raise RuntimeError(
            f"[STALENESS ABORT] {source_name}: live fetch returned data as-of "
            f"{fetch_date} but slate_date is {slate}. "
            "Do not run fetch_method2_bundle.py on a future/past date. "
            "This mirrors the INPUT_CONTRACT hard-fail on stale data."
        )


def check_static_staleness(
    source_name: str, path: Path, slate_date: str, max_age_days: int
) -> None:
    """Assert the static file was last modified within max_age_days of slate_date."""
    mtime      = datetime.fromtimestamp(path.stat().st_mtime).date()
    slate      = date.fromisoformat(slate_date)
    age_days   = (slate - mtime).days
    if age_days > max_age_days:
        raise RuntimeError(
            f"[STALENESS ABORT] {source_name} ({path.name}): file is {age_days}d old "
            f"(last modified {mtime}), exceeds max-static-age of {max_age_days}d for "
            f"slate {slate_date}. Update the static file and re-run."
        )
    if age_days < 0:
        # File is dated AFTER slate — possible time-zone or clock issue; warn, don't abort
        print(f"  [WARN] {source_name}: file mtime {mtime} is after slate {slate_date} "
              "(clock/tz issue? treating as current)")


# ---------------------------------------------------------------------------
# Atomic write
# ---------------------------------------------------------------------------
def write_bundle_atomic(path: Path, bundle: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# Main bundle builder
# ---------------------------------------------------------------------------
def build_bundle(
    sport: str,
    slate_date: str,
    dry_run: bool,
    max_static_age: int,
) -> None:
    print(f"\n{'='*60}")
    print(f"  FETCH METHOD2 BUNDLE  {sport.upper()}  {slate_date}")
    if dry_run:
        print(f"  *** DRY-RUN -- nothing will be written ***")
    print(f"{'='*60}\n")

    # 1. Load manifests -> union source plan
    source_plan = load_manifests()
    print(f"  Manifests read: {len(list(METHOD2_DIR.glob('manifest_*_v1.json')))} models")
    print(f"  Static files to load: {len(source_plan['static'])}")
    print(f"  Live sources:         {len(source_plan['live'])}")

    if dry_run:
        dry_run_plan(source_plan, slate_date, sport)
        return

    fetch_time = _now_et()

    # 2. Fetch slate (need team set for static filtering and probable_starters)
    print(f"\n--- Live fetches ---")
    games, team_set, schedule_raw = fetch_slate(slate_date, sport)
    if not games:
        raise RuntimeError(f"No games found for {sport} {slate_date}. Cannot build bundle.")
    print(f"  Slate: {len(games)} games, {len(team_set)} teams: {', '.join(sorted(team_set))}")

    check_live_staleness("mlb_api/schedule", fetch_time, slate_date)

    # 3. Fetch probable starters
    probable_starters = fetch_probable_starters(schedule_raw)
    print(f"  Probable starters: {len(probable_starters)} pitchers declared")

    # 4. Fetch Savant wOBA (only if any manifest requests it)
    savant_woba: dict = {}
    needs_savant = any(
        s["origin"] == "savant"
        for s in source_plan["live"].values()
    )
    if needs_savant:
        year = slate_date[:4]
        savant_woba = fetch_savant_woba(year)
        print(f"  Savant wOBA: {len(savant_woba)} players")
        check_live_staleness("savant/expected_statistics", fetch_time, slate_date)

    # 5. Load static files
    print(f"\n--- Static files ---")

    static_dir = ROOT / "data" / sport
    if not static_dir.exists():
        raise RuntimeError(f"Static dir not found: {static_dir}")

    # Parse all static files that any manifest requested
    parsed_static: dict[str, any] = {}   # static_file -> parsed data

    for fname, info in source_plan["static"].items():
        path = static_dir / fname
        if not path.exists():
            print(f"  [WARN] {fname}: file not found at {path} -- aliases will be empty")
            parsed_static[fname] = {}
            continue

        check_static_staleness(fname, path, slate_date, max_static_age)

        mtime_str = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%dT%H:%M:%S")

        if fname in ("splits_vs_LHP.txt", "splits_vs_RHP.txt",
                     "splits_home.txt", "splits_away.txt"):
            data = parse_splits(path)
            # Filter to slate teams only
            data = {n: r for n, r in data.items() if r.get("Team") in team_set}
            print(f"  {fname:<35} {len(data)} players (slate teams) mtime={mtime_str}")

        elif fname in ("pitchers_xfip_siera.txt", "pitchers_last14.txt",
                       "pitchers_season_ld_gb_fb.txt"):
            data = parse_pitchers(path)
            data = {n: r for n, r in data.items() if r.get("Team") in team_set}
            print(f"  {fname:<35} {len(data)} pitchers (slate teams) mtime={mtime_str}")

        elif fname == "team_barrels.txt":
            data = parse_team_barrels(path)
            data = {t: v for t, v in data.items() if t in team_set}
            print(f"  {fname:<35} {len(data)} teams mtime={mtime_str}")

        elif fname in ("park_factors_all.txt", "park_factors_roof_closed.txt"):
            data = parse_park_factors(path)
            print(f"  {fname:<35} {len(data)} parks mtime={mtime_str}")

        elif fname == "Bullpen.txt":
            list_data, fatigue_data = parse_bullpen(path)
            list_data  = [r for r in list_data if r.get("team") in team_set]
            fatigue_data = {n: r for n, r in fatigue_data.items() if r.get("team") in team_set}
            data = (list_data, fatigue_data)
            print(f"  {fname:<35} {len(list_data)} relievers (slate teams) mtime={mtime_str}")

        elif fname == "lineup_tracker.txt":
            # Need a player->team map; build from splits files if parsed already
            player_team_map: dict[str, str] = {}
            for sf in ("splits_vs_RHP.txt", "splits_vs_LHP.txt"):
                if sf in parsed_static and isinstance(parsed_static[sf], dict):
                    for pname, row in parsed_static[sf].items():
                        if pname not in player_team_map and row.get("Team"):
                            player_team_map[pname] = row["Team"]
            team_dict, status_dict = parse_lineup_tracker(path, player_team_map, slate_date)
            # Filter to slate teams
            team_dict = {t: v for t, v in team_dict.items() if t in team_set or t == "unknown"}
            # status_dict: keep players whose team is on slate
            status_dict = {
                n: v for n, v in status_dict.items()
                if player_team_map.get(n, "") in team_set
            }
            data = (team_dict, status_dict)
            print(f"  {fname:<35} {sum(len(v) for v in team_dict.values())} entries, "
                  f"{len(status_dict)} players (status) mtime={mtime_str}")
        else:
            # Generic: try splits parser
            data = parse_splits(path)
            print(f"  {fname:<35} {len(data)} rows mtime={mtime_str}")

        parsed_static[fname] = data

    # 6. Compute team_splits from static (declared as mlb_api; derived from static)
    lhp_data = parsed_static.get("splits_vs_LHP.txt", {})
    rhp_data = parsed_static.get("splits_vs_RHP.txt", {})
    if isinstance(lhp_data, dict) and isinstance(rhp_data, dict):
        team_splits = compute_team_splits(lhp_data, rhp_data, team_set)
    else:
        team_splits = {}
    print(f"\n  team_splits (derived): {len(team_splits)} teams")

    # 7. Build stats dict -- store under every alias name each manifest declared
    print(f"\n--- Building stats dict ---")
    stats: dict[str, any] = {}

    for fname, info in source_plan["static"].items():
        aliases = info["aliases"]
        raw = parsed_static.get(fname, {})

        if fname == "Bullpen.txt":
            list_data, fatigue_data = raw if isinstance(raw, tuple) else ({}, {})
            for alias in aliases:
                if alias in ("bullpen_fatigue",):
                    stats[alias] = fatigue_data
                else:
                    stats[alias] = list_data   # "Bullpen", "bullpen"

        elif fname == "lineup_tracker.txt":
            team_dict, status_dict = raw if isinstance(raw, tuple) else ({}, {})
            for alias in aliases:
                if alias in ("lineup_status",):
                    stats[alias] = status_dict
                else:
                    stats[alias] = team_dict   # "lineup_tracker"

        else:
            for alias in aliases:
                stats[alias] = raw

        print(f"  {fname:<35} -> {', '.join(aliases)}")

    # Live sources
    for key, src in source_plan["live"].items():
        name   = src["name"]
        origin = src["origin"]
        aliases = src["aliases"]

        if origin == "mlb_api" and name == "probable_starters":
            for alias in aliases:
                stats[alias] = probable_starters
        elif origin == "mlb_api" and name == "team_splits":
            for alias in aliases:
                stats[alias] = team_splits
        elif origin == "savant" and name == "player_season_woba":
            for alias in aliases:
                stats[alias] = savant_woba
        else:
            # Fallback: if an mlb_api source we haven't specifically handled,
            # store empty dict so gates get NEUTRAL (contract: missing = neutral)
            print(f"  [WARN] live source '{name}' ({origin}) not implemented -- storing empty")
            for alias in aliases:
                stats[alias] = {}

        print(f"  {name:<35} [{origin}] -> {', '.join(aliases)}")

    # 8. Assemble bundle
    source_meta: dict = {}
    mtime_cache: dict[str, str] = {}
    for fname in source_plan["static"]:
        p = static_dir / fname
        if p.exists():
            mt = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%dT%H:%M:%S")
            for alias in source_plan["static"][fname]["aliases"]:
                source_meta[alias] = {"origin": "static", "file": fname, "as_of": mt}
    for key, src in source_plan["live"].items():
        for alias in src["aliases"]:
            source_meta[alias] = {
                "origin":   src["origin"],
                "as_of":    fetch_time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "derived":  src["name"] == "team_splits",
            }

    bundle = {
        "meta": {
            "slate_date": slate_date,
            "sport":      sport,
            "built_at":   fetch_time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "games":      len(games),
            "teams":      sorted(team_set),
            "sources":    source_meta,
        },
        "games":  games,
        "stats":  stats,
    }

    # 9. Write atomically
    out_path = ROOT / "results" / sport / slate_date / "method2_bundle.json"
    write_bundle_atomic(out_path, bundle)
    print(f"\n{'='*60}")
    print(f"  BUNDLE WRITTEN: {out_path.relative_to(ROOT)}")
    print(f"  games={len(games)}  teams={len(team_set)}  stat_keys={len(stats)}")
    print(f"{'='*60}\n")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Build the Method 2 pregame data bundle (fetch + static load)."
    )
    parser.add_argument("--date",   required=True, help="Slate date YYYY-MM-DD (US Eastern)")
    parser.add_argument("--sport",  default="mlb",  help="Sport (default: mlb)")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                        help="Print fetch plan; write nothing, call no API")
    parser.add_argument("--max-static-age", type=int, default=DEFAULT_STATIC_MAX_AGE,
                        dest="max_static_age",
                        help=f"Max days since static file mtime (default {DEFAULT_STATIC_MAX_AGE})")
    args = parser.parse_args()

    try:
        build_bundle(
            sport=args.sport,
            slate_date=args.date,
            dry_run=args.dry_run,
            max_static_age=args.max_static_age,
        )
    except RuntimeError as e:
        # RuntimeError is our structured abort (staleness, empty slate, etc.)
        print(f"\n[ABORT] {e}\n", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
