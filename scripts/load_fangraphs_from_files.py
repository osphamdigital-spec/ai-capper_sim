#!/usr/bin/env python
"""
scripts/load_fangraphs_from_files.py

PART 2 of 2 -- CC RUNS THIS. No browser, no Cloudflare, pure file + DB work.
Reads the CSVs scripts/fetch_fangraphs_daily.py already dumped to
data/fangraphs/{group}/{YYYY-MM-DD}.csv and loads them into Postgres.

STEP 1 -- player mapping (FanGraphs Name+Team -> MLBAM players.player_id).
    FanGraphs has no MLBAM id in these leaderboard exports, so every row is
    matched by normalized name (accents/suffix-stripped) against the
    `players` table already populated by load_pitcher_stats_daily.py /
    load_hitter_stats_daily.py. Team is used only to disambiguate when two
    players share a normalized name -- NOT as a hard-equality join key,
    because `players.team` is a single snapshot column (last load's roster)
    while FanGraphs' team column reflects whoever the player was on for THAT
    date, so a mid-season trade would break a hard team match. Team-abbrev
    drift (SFG/WSN vs SF/WAS etc.) is normalized via canon_abbr, reused from
    scripts/build_backtest_dataset.py, plus a small FanGraphs-specific alias
    extension. Ambiguous or unmatched rows are logged and skipped -- never
    guessed. The match rate is reported before any DB write; a run below
    --min-match-rate aborts (override with --force).

STEP 2 -- write:
    - pitcher_counts_daily / hitter_counts_daily : the raw cumulative counts
      (docs/db/schema_v1_2.sql).
    - existing pitcher_stats_daily / hitter_stats_daily rate columns this
      loader can fill from the same snapshot: xfip, siera, k_bb_pct, fip
      (pitchers -- fip computed from counts, same static FIP_CONSTANT
      convention as scripts/fetch_bullpen.py, not scraped) and wrc_plus
      (hitters). UPDATE only -- never inserts a new (player_id, stat_date)
      row into those tables; if the Stats-API loaders haven't created that
      row yet, the update is a no-op and is counted/reported, not silently
      dropped.

Idempotent: both counts tables use ON CONFLICT (player_id, stat_date) DO
UPDATE, so re-running a date range never duplicates rows.

Usage:
    pip install psycopg2-binary   # one-time
    python scripts/load_fangraphs_from_files.py --group pitchers --season 2024
    python scripts/load_fangraphs_from_files.py --group hitters --season 2024
    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_fangraphs_from_files.py --group pitchers --season 2024

Requires: docs/db/schema_v1_2.sql already applied, data/fangraphs/{group}/*.csv
already dumped by scripts/fetch_fangraphs_daily.py, and players already
populated for the season (scripts/load_pitcher_stats_daily.py /
load_hitter_stats_daily.py).
"""

import argparse
import csv
import os
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_batch

sys.path.insert(0, str(Path(__file__).parent))
from build_backtest_dataset import ABBR_ALIASES, canon_abbr  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
FANGRAPHS_DIR = REPO_ROOT / "data" / "fangraphs"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"

# FanGraphs-specific abbreviation quirks not already in build_backtest_dataset's
# ABBR_ALIASES (that dict already covers WSH/CWS/ARI/OAK/SDP/SFG/TBR/KCR).
FG_ABBR_EXTRA = {"WSN": "WAS"}


def fg_canon_abbr(a: str) -> str:
    a = (a or "").strip().upper()
    return FG_ABBR_EXTRA.get(a, canon_abbr(a))


SUFFIXES = {"JR", "SR", "II", "III", "IV"}


def normalize_name(name: str) -> str:
    """Strip accents, punctuation, and generational suffixes; lowercase;
    collapse whitespace -- e.g. 'José Ramírez' and 'Jose Ramirez' match,
    'Ronald Acuña Jr.' and 'Ronald Acuna Jr' match."""
    n = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    n = n.replace(".", "").replace(",", "")
    tokens = [t for t in n.split() if t.upper() not in SUFFIXES]
    return " ".join(tokens).strip().lower()


def outs_to_ip(outs):
    return round(outs // 3 + (outs % 3) / 10.0, 1) if outs is not None else None


def parse_ip_to_outs(ip_str):
    """FanGraphs IP is baseball notation ('123.1' = 123 and 1/3 innings),
    same convention as scripts/load_pitcher_stats_daily.py."""
    if ip_str in (None, "", "-"):
        return None
    whole, _, frac = str(ip_str).partition(".")
    whole = int(whole) if whole else 0
    frac_outs = int(frac) if frac else 0
    return whole * 3 + frac_outs


def to_int(v):
    if v in (None, "", "-"):
        return None
    try:
        return int(float(v))
    except ValueError:
        return None


def to_float(v):
    if v in (None, "", "-"):
        return None
    v = str(v).replace("%", "").replace(",", "")
    try:
        return float(v)
    except ValueError:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# STEP 1 -- player mapping
# ─────────────────────────────────────────────────────────────────────────────
def build_player_index(conn):
    """normalized_name -> list of (player_id, canon_team)."""
    with conn.cursor() as cur:
        cur.execute("SELECT player_id, name, team FROM players")
        rows = cur.fetchall()
    index = {}
    for player_id, name, team in rows:
        key = normalize_name(name)
        index.setdefault(key, []).append((player_id, fg_canon_abbr(team) if team else None))
    return index


def match_player(index, fg_name, fg_team, unmatched_log):
    key = normalize_name(fg_name)
    candidates = index.get(key, [])
    if len(candidates) == 1:
        return candidates[0][0]
    if len(candidates) > 1:
        team = fg_canon_abbr(fg_team)
        team_matches = [pid for pid, t in candidates if t == team]
        if len(team_matches) == 1:
            return team_matches[0]
        unmatched_log.append((fg_name, fg_team, "ambiguous", [c[0] for c in candidates]))
        return None
    unmatched_log.append((fg_name, fg_team, "not_found", []))
    return None


# ─────────────────────────────────────────────────────────────────────────────
# STEP 2 -- upserts
# ─────────────────────────────────────────────────────────────────────────────
FIP_CONSTANT = 3.10  # same static approximation as scripts/fetch_bullpen.py

PITCHER_COUNTS_UPSERT = """
INSERT INTO pitcher_counts_daily (
    player_id, stat_date, tbf, ip_outs, k, bb, hr, h, r, er, hbp, fb, gb, ld
) VALUES (
    %(player_id)s, %(stat_date)s, %(tbf)s, %(ip_outs)s, %(k)s, %(bb)s, %(hr)s,
    %(h)s, %(r)s, %(er)s, %(hbp)s, %(fb)s, %(gb)s, %(ld)s
)
ON CONFLICT (player_id, stat_date) DO UPDATE SET
    tbf = EXCLUDED.tbf, ip_outs = EXCLUDED.ip_outs, k = EXCLUDED.k, bb = EXCLUDED.bb,
    hr = EXCLUDED.hr, h = EXCLUDED.h, r = EXCLUDED.r, er = EXCLUDED.er,
    hbp = EXCLUDED.hbp, fb = EXCLUDED.fb, gb = EXCLUDED.gb, ld = EXCLUDED.ld;
"""

HITTER_COUNTS_UPSERT = """
INSERT INTO hitter_counts_daily (
    player_id, stat_date, pa, ab, h, doubles, triples, hr, r, rbi, bb, so, hbp, sb, cs, sf
) VALUES (
    %(player_id)s, %(stat_date)s, %(pa)s, %(ab)s, %(h)s, %(doubles)s, %(triples)s, %(hr)s,
    %(r)s, %(rbi)s, %(bb)s, %(so)s, %(hbp)s, %(sb)s, %(cs)s, %(sf)s
)
ON CONFLICT (player_id, stat_date) DO UPDATE SET
    pa = EXCLUDED.pa, ab = EXCLUDED.ab, h = EXCLUDED.h, doubles = EXCLUDED.doubles,
    triples = EXCLUDED.triples, hr = EXCLUDED.hr, r = EXCLUDED.r, rbi = EXCLUDED.rbi,
    bb = EXCLUDED.bb, so = EXCLUDED.so, hbp = EXCLUDED.hbp, sb = EXCLUDED.sb,
    cs = EXCLUDED.cs, sf = EXCLUDED.sf;
"""

PITCHER_RATE_UPDATE = """
UPDATE pitcher_stats_daily SET
    xfip = %(xfip)s, siera = %(siera)s, k_bb_pct = %(k_bb_pct)s, fip = %(fip)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""

HITTER_RATE_UPDATE = """
UPDATE hitter_stats_daily SET wrc_plus = %(wrc_plus)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""


def find_col(header, candidates):
    for c in candidates:
        if c in header:
            return c
    return None


def load_pitcher_file(path, player_index, unmatched_log, counts_rows, rate_rows):
    stat_date = date.fromisoformat(path.stem)
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        idx = {c: i for i, c in enumerate(header)}
        k_col = find_col(header, ("K", "SO"))
        tbf_col = find_col(header, ("TBF", "BF"))

        for row in reader:
            name, team = row[idx["Name"]], row[idx["Team"]]
            player_id = match_player(player_index, name, team, unmatched_log)
            if player_id is None:
                continue

            ip_outs = parse_ip_to_outs(row[idx["IP"]]) if "IP" in idx else None
            k = to_int(row[idx[k_col]]) if k_col else None
            bb = to_int(row[idx["BB"]]) if "BB" in idx else None
            hr = to_int(row[idx["HR"]]) if "HR" in idx else None
            h = to_int(row[idx["H"]]) if "H" in idx else None
            r = to_int(row[idx["R"]]) if "R" in idx else None
            er = to_int(row[idx["ER"]]) if "ER" in idx else None
            hbp = to_int(row[idx["HBP"]]) if "HBP" in idx else None
            tbf = to_int(row[idx[tbf_col]]) if tbf_col else None

            # A player with no innings/batters-faced as-of this date hasn't
            # played yet -- not a real zero. Skip so no row is written; an
            # absent (player_id, stat_date) is already treated as a zero
            # baseline by cumulative differencing downstream. Covers both
            # qual=0 phantom rows in old dumps and any residual zero rows.
            if not ip_outs and not tbf:
                continue

            # FanGraphs' leaderboard exposes GB%/FB%/LD% as rates, not raw
            # batted-ball counts, and there's no reliable batted-balls-in-play
            # denominator in this scrape to back them out from. Left NULL
            # rather than approximated -- pitcher_stats_daily.gb_pct (already
            # filled by the Stats-API loader) remains the source of truth for
            # season GB%; a windowed GB/FB/LD% is simply not derivable from
            # this data source and is documented as such in schema_v1_2.sql.
            fb = gb = ld = None

            xfip = to_float(row[idx["xFIP"]]) if "xFIP" in idx else None
            siera = to_float(row[idx["SIERA"]]) if "SIERA" in idx else None
            k_bb_pct = to_float(row[idx["K-BB%"]]) if "K-BB%" in idx else None
            fip = None
            if None not in (hr, bb, k, ip_outs) and ip_outs:
                fip = round((13 * hr + 3 * bb - 2 * k) / (ip_outs / 3.0) + FIP_CONSTANT, 2)

            counts_rows.append({
                "player_id": player_id, "stat_date": stat_date, "tbf": tbf,
                "ip_outs": ip_outs, "k": k, "bb": bb, "hr": hr, "h": h, "r": r,
                "er": er, "hbp": hbp, "fb": fb, "gb": gb, "ld": ld,
            })
            rate_rows.append({
                "player_id": player_id, "stat_date": stat_date,
                "xfip": xfip, "siera": siera, "k_bb_pct": k_bb_pct, "fip": fip,
            })


def load_hitter_file(path, player_index, unmatched_log, counts_rows, rate_rows):
    stat_date = date.fromisoformat(path.stem)
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        idx = {c: i for i, c in enumerate(header)}
        so_col = find_col(header, ("SO", "K"))

        for row in reader:
            name, team = row[idx["Name"]], row[idx["Team"]]
            player_id = match_player(player_index, name, team, unmatched_log)
            if player_id is None:
                continue

            pa = to_int(row[idx["PA"]]) if "PA" in idx else None
            ab = to_int(row[idx["AB"]]) if "AB" in idx else None
            h = to_int(row[idx["H"]]) if "H" in idx else None
            doubles = to_int(row[idx["2B"]]) if "2B" in idx else None
            triples = to_int(row[idx["3B"]]) if "3B" in idx else None
            hr = to_int(row[idx["HR"]]) if "HR" in idx else None
            r = to_int(row[idx["R"]]) if "R" in idx else None
            rbi = to_int(row[idx["RBI"]]) if "RBI" in idx else None
            bb = to_int(row[idx["BB"]]) if "BB" in idx else None
            so = to_int(row[idx[so_col]]) if so_col else None
            hbp = to_int(row[idx["HBP"]]) if "HBP" in idx else None
            sb = to_int(row[idx["SB"]]) if "SB" in idx else None
            cs = to_int(row[idx["CS"]]) if "CS" in idx else None
            sf = to_int(row[idx["SF"]]) if "SF" in idx else None

            # A player with no plate appearances as-of this date hasn't
            # played yet -- not a real zero. Skip, same reasoning as pitchers.
            if not pa:
                continue

            wrc_plus = to_float(row[idx["wRC+"]]) if "wRC+" in idx else None

            counts_rows.append({
                "player_id": player_id, "stat_date": stat_date, "pa": pa, "ab": ab,
                "h": h, "doubles": doubles, "triples": triples, "hr": hr, "r": r,
                "rbi": rbi, "bb": bb, "so": so, "hbp": hbp, "sb": sb, "cs": cs, "sf": sf,
            })
            rate_rows.append({
                "player_id": player_id, "stat_date": stat_date, "wrc_plus": wrc_plus,
            })


def main():
    ap = argparse.ArgumentParser(description="Load dumped FanGraphs daily-cumulative CSVs into Postgres.")
    ap.add_argument("--group", required=True, choices=["pitchers", "hitters"])
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--min-match-rate", type=float, default=0.90,
                     help="Abort before writing if the player-match rate falls below this (default 0.90).")
    ap.add_argument("--force", action="store_true", help="Write even if below --min-match-rate.")
    args = ap.parse_args()

    src_dir = FANGRAPHS_DIR / args.group
    files = sorted(
        p for p in src_dir.glob("*.csv")
        if p.stem.startswith(str(args.season))
    ) if src_dir.exists() else []
    if not files:
        print(f"[load_fangraphs_from_files] no CSVs found under {src_dir} for season {args.season}. "
              f"Run scripts/fetch_fangraphs_daily.py first.")
        return 1

    print(f"[load_fangraphs_from_files] group={args.group} season={args.season} "
          f"-> {len(files)} date file(s) in {src_dir}")

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    conn = psycopg2.connect(db_url)
    try:
        print("[load_fangraphs_from_files] building player index from `players`...")
        player_index = build_player_index(conn)
        ambiguous_names = sum(1 for v in player_index.values() if len(v) > 1)
        print(f"  {len(player_index)} distinct normalized names, {ambiguous_names} ambiguous (share a name).")

        unmatched_log = []
        counts_rows, rate_rows = [], []
        total_rows = 0

        loader_fn = load_pitcher_file if args.group == "pitchers" else load_hitter_file
        for path in files:
            before = len(counts_rows)
            loader_fn(path, player_index, unmatched_log, counts_rows, rate_rows)
            total_rows += len(counts_rows) - before

        matched = total_rows
        attempted = matched + len(unmatched_log)
        match_rate = matched / attempted if attempted else 0.0
        print(f"\n[load_fangraphs_from_files] match rate: {matched}/{attempted} = {match_rate:.1%}")

        if unmatched_log:
            log_path = REPO_ROOT / "data" / "fangraphs" / f"unmatched_{args.group}_{args.season}.csv"
            with open(log_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["name", "team", "reason", "candidate_player_ids"])
                for name, team, reason, cands in unmatched_log:
                    w.writerow([name, team, reason, ";".join(str(c) for c in cands)])
            print(f"  {len(unmatched_log)} unmatched row(s) logged -> {log_path.relative_to(REPO_ROOT)}")

        if match_rate < args.min_match_rate and not args.force:
            print(f"[load_fangraphs_from_files] ABORTING: match rate {match_rate:.1%} "
                  f"below --min-match-rate {args.min_match_rate:.0%}. Review the unmatched log, "
                  f"fix mapping, and re-run (or pass --force to write anyway).")
            return 1

        print(f"\n[load_fangraphs_from_files] writing {len(counts_rows)} counts row(s)...")
        counts_upsert = PITCHER_COUNTS_UPSERT if args.group == "pitchers" else HITTER_COUNTS_UPSERT
        with conn, conn.cursor() as cur:
            execute_batch(cur, counts_upsert, counts_rows, page_size=500)

        print(f"[load_fangraphs_from_files] updating {len(rate_rows)} existing daily rate row(s)...")
        rate_update = PITCHER_RATE_UPDATE if args.group == "pitchers" else HITTER_RATE_UPDATE
        updated = 0
        with conn, conn.cursor() as cur:
            for r in rate_rows:
                cur.execute(rate_update, r)
                updated += cur.rowcount
        no_op = len(rate_rows) - updated
        print(f"  {updated} row(s) updated, {no_op} no-op (no matching pitcher/hitter_stats_daily "
              f"row yet -- run the Stats-API loader for this season first if that number is large).")

        table = "pitcher_counts_daily" if args.group == "pitchers" else "hitter_counts_daily"
        with conn.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table} WHERE extract(year from stat_date) = %s", (args.season,))
            (total,) = cur.fetchone()
        print(f"\n[load_fangraphs_from_files] done. {table} rows for {args.season}: {total}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
