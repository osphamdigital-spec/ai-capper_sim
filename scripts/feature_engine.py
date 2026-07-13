#!/usr/bin/env python
"""
scripts/feature_engine.py

LAYER 1 FEATURE ENGINE (four-layer v2 re-authoring, Phase B).

build_features(game_id, profile) -> dict
    profile in {"m1_baseline", "m2_rich"}. Reads Postgres, joins every dated
    stat table WHERE stat_date <= games.stats_through_date, hard-fails if any
    touched stat_date exceeds that cutoff, and returns the reconciled feature
    contract from docs/FEATURE_CONTRACT_v2.md (46 canonical m1_baseline
    features + a small m2_rich superset).

Storage split (FOUR_LAYER_REAUTHORING_PLAN.md Step 1, point 7): Postgres is
the operational source of truth; build_features_batch() materializes as-of-date
vectors to Parquet (data/features/{profile}.parquet) so walk-forward backtests
iterate without re-querying Postgres per game.

Team-level HITTER aggregates resolve their roster from `batter_appearances`
(schema v1.6) -- who actually appeared at the plate for a team in games
STRICTLY BEFORE the target game's slate_date (a trailing window), never from
the target game's own box score (that would leak its lineup) and never from
`players.team` (a current-team snapshot that would silently pull a traded
player's LATER team into an earlier game -- a lookahead bug fixed 2026-07-12).
PITCHER features resolve identity via `game_starters` (schema v1.5), a
pre-game-known fact (leakage-safe by construction) that needs no trailing
window.

Leakage rule: every stat-table join filters `stat_date <= games.stats_through_date`;
park_factor_runs/park_factor_hr are read directly off `games` (already the
correct decimal multiplier, joined at year=season-1 by load_park_factors.py at
ingest time -- see docs/FEATURE_CONTRACT_v2.md canonical scale note).

Usage:
    from scripts.feature_engine import build_features
    vec = build_features("2024-03-20-LAD-SD", "m1_baseline")

    # materialize a season to Parquet:
    python scripts/feature_engine.py --season 2024 --profile m1_baseline
"""

import argparse
import datetime
import decimal
import os
import sys
from pathlib import Path

import psycopg2
import psycopg2.extras
import pyarrow as pa
import pyarrow.parquet as pq

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"
FEATURES_DIR = PROJECT_ROOT / "data" / "features"

FEATURE_VERSION = "1.1.0"  # docs/FEATURE_CONTRACT_v2.md revision this engine implements

# Trailing window (in days, back from a game's stats_through_date) used to
# resolve a team's ACTIVE hitter roster from batter_appearances. Games older
# than this are presumed to reflect a since-departed player (trade/DFA/IL);
# newer than this and still on the team is the working definition of "current
# roster" here. Chosen to comfortably span a normal turn through a 9-man
# lineup + bench multiple times without reaching back past the trade deadline
# season-to-season churn.
ROSTER_WINDOW_DAYS = 20


# ---------------------------------------------------------------------------
# Leakage guard
# ---------------------------------------------------------------------------

class LeakageError(ValueError):
    pass


def _assert_no_leakage(touched_dates: list, cutoff, context: str) -> None:
    """Hard-fail if any stat_date pulled for this feature vector is after the
    game's stats_through_date. touched_dates may contain None (skipped, not a
    violation) -- mirrors scripts/config.py's assert_no_leakage() semantics."""
    bad = [d for d in touched_dates if d is not None and d > cutoff]
    if bad:
        raise LeakageError(
            f"leakage in {context}: stat_date(s) {sorted(set(bad))} exceed "
            f"stats_through_date {cutoff}"
        )


# ---------------------------------------------------------------------------
# DB connection (module-level, reused across build_features calls in a batch)
# ---------------------------------------------------------------------------

def _connect():
    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    return psycopg2.connect(db_url)


# ---------------------------------------------------------------------------
# Per-side sub-builders
# ---------------------------------------------------------------------------

def _team_roster(cur, team_abbr: str, cutoff, window_start) -> list:
    """Point-in-time hitter roster: every player_id who appeared at the plate
    for `team_abbr` in a game with slate_date in [window_start, cutoff] --
    i.e. games strictly BEFORE the target game (cutoff = target's
    stats_through_date = target's slate_date - 1), never the target game's
    own box score. This is what makes the join leakage-safe across mid-season
    trades: a departed player's appearances age out of the window, and a
    newly-acquired player only enters it once he's actually played for the
    new team."""
    cur.execute(
        """
        SELECT DISTINCT ba.player_id
        FROM batter_appearances ba
        JOIN games g2 ON g2.game_id = ba.game_id
        WHERE ba.team = %s AND g2.slate_date > %s AND g2.slate_date <= %s
        """,
        (team_abbr, window_start, cutoff),
    )
    return [r[0] for r in cur.fetchall()]


def _team_hitter_agg(cur, team_abbr: str, cutoff, touched: list) -> dict:
    """PA-weighted team hitter aggregate as of `cutoff`, over the point-in-time
    roster resolved from batter_appearances (see _team_roster)."""
    window_start = cutoff - datetime.timedelta(days=ROSTER_WINDOW_DAYS)
    player_ids = _team_roster(cur, team_abbr, cutoff, window_start)
    out = {
        "team_woba": None, "team_xwoba": None, "team_wrc_plus": None, "team_iso": None,
        "team_bb_pct": None, "team_k_pct": None, "team_barrel_pct": None, "team_hardhit_pct": None,
    }
    if not player_ids:
        return out

    cur.execute(
        """
        SELECT DISTINCT ON (player_id)
            player_id, stat_date, pa, woba, xwoba, wrc_plus, iso, bb_pct, k_pct,
            barrel_pct, hardhit_pct
        FROM hitter_stats_daily
        WHERE player_id = ANY(%s) AND stat_date <= %s
        ORDER BY player_id, stat_date DESC
        """,
        (player_ids, cutoff),
    )
    rows = cur.fetchall()
    for r in rows:
        touched.append(r[1])  # stat_date

    total_pa = sum((r[2] or 0) for r in rows)
    if total_pa <= 0:
        return out

    def wavg(idx):
        num = sum((r[2] or 0) * r[idx] for r in rows if r[idx] is not None)
        den = sum((r[2] or 0) for r in rows if r[idx] is not None)
        return round(num / den, 4) if den else None

    out["team_woba"] = wavg(3)
    out["team_xwoba"] = wavg(4)
    out["team_wrc_plus"] = wavg(5)
    out["team_iso"] = wavg(6)
    out["team_bb_pct"] = wavg(7)
    out["team_k_pct"] = wavg(8)
    out["team_barrel_pct"] = wavg(9)
    out["team_hardhit_pct"] = wavg(10)
    return out


def _team_statcast_agg(cur, team_abbr: str, cutoff, touched: list) -> dict:
    out = {"bat_barrel": None, "bat_hardhit": None, "pitch_barrel_allowed": None}
    cur.execute(
        """
        SELECT side, stat_date, barrel_pct, hardhit_pct
        FROM team_statcast_daily
        WHERE team = %s AND stat_date <= %s AND side IN ('bat', 'pitch')
        ORDER BY stat_date DESC
        """,
        (team_abbr, cutoff),
    )
    seen = set()
    for side, stat_date, barrel_pct, hardhit_pct in cur.fetchall():
        if side in seen:
            continue  # already have the latest (nearest <= cutoff) row for this side
        seen.add(side)
        touched.append(stat_date)
        if side == "bat":
            out["bat_barrel"] = barrel_pct
            out["bat_hardhit"] = hardhit_pct
        else:
            out["pitch_barrel_allowed"] = barrel_pct
    return out


def _starter_features(cur, game_id: str, team: str, cutoff, touched: list) -> dict:
    """Resolve the confirmed starter (game_starters) then join its stat line
    as of `cutoff`. Starter identity itself carries no leakage rule (see module
    docstring); only the stat_date on its pitcher_stats_daily row does."""
    keys = ("sp_fip", "sp_xfip", "sp_siera", "sp_k_pct", "sp_k_bb_pct", "sp_gb_pct",
            "sp_xwoba_allowed", "sp_barrel_allowed", "sp_velocity", "sp_ip", "sp_gs")
    out = {k: None for k in keys}
    out["sp_ip_per_gs"] = None

    cur.execute(
        "SELECT player_id FROM game_starters WHERE game_id = %s AND team = %s",
        (game_id, team),
    )
    row = cur.fetchone()
    if row is None:
        return out
    player_id = row[0]

    cur.execute(
        """
        SELECT stat_date, fip, xfip, siera, k_pct, k_bb_pct, gb_pct, xwoba_allowed,
               barrel_pct_allowed, velocity, ip, gs
        FROM pitcher_stats_daily
        WHERE player_id = %s AND stat_date <= %s
        ORDER BY stat_date DESC
        LIMIT 1
        """,
        (player_id, cutoff),
    )
    r = cur.fetchone()
    if r is None:
        return out
    touched.append(r[0])
    (out["sp_fip"], out["sp_xfip"], out["sp_siera"], out["sp_k_pct"], out["sp_k_bb_pct"],
     out["sp_gb_pct"], out["sp_xwoba_allowed"], out["sp_barrel_allowed"], out["sp_velocity"],
     out["sp_ip"], out["sp_gs"]) = r[1:]
    if out["sp_ip"] is not None and out["sp_gs"]:
        out["sp_ip_per_gs"] = round(float(out["sp_ip"]) / out["sp_gs"], 3)
    return out


def _bullpen_features(cur, game_id: str, team: str) -> dict:
    """bullpen_usage is already a per-(game_id, team) as-of-date snapshot --
    no additional stat_date filter needed, it was written pre-filtered at load
    time (scripts/load_bullpen_usage.py)."""
    out = {
        "pen_fip": None, "pen_era": None, "bullpen_ip_last_3d": None,
        "bullpen_ip_last_7d": None, "bullpen_available": None,
        "bullpen_fatigue_index": None,
    }
    cur.execute(
        """
        SELECT pen_fip, pen_era, bullpen_ip_last_3d, bullpen_ip_last_7d, available
        FROM bullpen_usage WHERE game_id = %s AND team = %s
        """,
        (game_id, team),
    )
    r = cur.fetchone()
    if r is None:
        return out
    out["pen_fip"], out["pen_era"], out["bullpen_ip_last_3d"], out["bullpen_ip_last_7d"], avail = r
    out["bullpen_available"] = bool(avail) if avail is not None else None
    ip3 = float(out["bullpen_ip_last_3d"]) if out["bullpen_ip_last_3d"] is not None else 0.0
    ip7 = float(out["bullpen_ip_last_7d"]) if out["bullpen_ip_last_7d"] is not None else 0.0
    # canonical composite fatigue index, adopted from gemini's Section-9 formula
    # (docs/FEATURE_CONTRACT_v2.md conflict #3) -- additive convenience feature.
    out["bullpen_fatigue_index"] = round(0.7 * ip3 + 0.3 * ip7, 3)
    return out


# ---------------------------------------------------------------------------
# m2_rich extras (confirmed lineup) -- additive superset over m1_baseline.
# Historical `lineups.captured_at` timing is currently unavailable (see
# FEATURE_CATALOG.md), so for any historical game these resolve to
# available=False rather than a fabricated value. Live (today's slate) lineups
# do carry real rows once confirmed.
# ---------------------------------------------------------------------------

def _lineup_features(cur, game_id: str, team: str) -> dict:
    out = {"lineup_confirmed": False, "lineup_weighted_woba": None}
    cur.execute(
        "SELECT count(*) FROM lineups WHERE game_id = %s AND team = %s",
        (game_id, team),
    )
    (n,) = cur.fetchone()
    out["lineup_confirmed"] = n >= 9
    # Deliberately NOT computing lineup_weighted_woba from historical lineup
    # rows -- box-score order != pick-time order (FEATURE_CATALOG.md), so it
    # is not leakage-safe for backtest. Live wiring (Method 2, run_picks.py)
    # already sources this from the live confirmed-lineup fetch, not here.
    return out


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def build_features(game_id: str, profile: str, conn=None) -> dict:
    if profile not in ("m1_baseline", "m2_rich"):
        raise ValueError(f"unknown profile {profile!r} (expected m1_baseline or m2_rich)")

    own_conn = conn is None
    conn = conn or _connect()
    touched = []
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT slate_date, stats_through_date, home_team, away_team, stadium,
                       park_factor_runs, park_factor_hr, roof, temp_f, wind_speed_mph,
                       wind_effect, humidity_pct, pressure_hpa, dew_point_f, precip_pct,
                       wind_from_deg, doubleheader
                FROM games WHERE game_id = %s
                """,
                (game_id,),
            )
            g = cur.fetchone()
            if g is None:
                raise ValueError(f"game_id {game_id!r} not found in games")
            (slate_date, cutoff, home_team, away_team, stadium, pf_runs, pf_hr, roof,
             temp_f, wind_speed_mph, wind_effect, humidity_pct, pressure_hpa, dew_point_f,
             precip_pct, wind_from_deg, doubleheader) = g

            cur.execute(
                "SELECT elevation_ft, roof_type FROM stadiums WHERE team = %s",
                (home_team,),
            )
            srow = cur.fetchone()
            elevation_ft, roof_type = srow if srow else (None, None)

            vec: dict = {
                "game_id": game_id,
                "feature_version": FEATURE_VERSION,
                "profile": profile,
                "park_factor_runs": float(pf_runs) if pf_runs is not None else None,
                "park_factor_hr": float(pf_hr) if pf_hr is not None else None,
                "temp_f": temp_f, "humidity_pct": float(humidity_pct) if humidity_pct is not None else None,
                "pressure_hpa": float(pressure_hpa) if pressure_hpa is not None else None,
                "dew_point_f": float(dew_point_f) if dew_point_f is not None else None,
                "precip_pct": float(precip_pct) if precip_pct is not None else None,
                "wind_speed_mph": wind_speed_mph, "wind_effect": wind_effect,
                "wind_from_deg": wind_from_deg, "roof": roof, "roof_type": roof_type,
                "stadium_elevation": float(elevation_ft) if elevation_ft is not None else None,
                "doubleheader": doubleheader,
            }

            for side, team in (("away", away_team), ("home", home_team)):
                hb = _team_hitter_agg(cur, team, cutoff, touched)
                sc = _team_statcast_agg(cur, team, cutoff, touched)
                sp = _starter_features(cur, game_id, team, cutoff, touched)
                pen = _bullpen_features(cur, game_id, team)
                for k, v in hb.items():
                    vec[f"{side}_{k}"] = v
                for k, v in sc.items():
                    vec[f"{side}_team_{k}"] = v
                for k, v in sp.items():
                    vec[f"{side}_{k}"] = v
                for k, v in pen.items():
                    vec[f"{side}_{k}"] = v

                if profile == "m2_rich":
                    lu = _lineup_features(cur, game_id, team)
                    for k, v in lu.items():
                        vec[f"{side}_{k}"] = v

        _assert_no_leakage(touched, cutoff, context=f"build_features({game_id!r}, {profile!r})")
        # psycopg2 returns NUMERIC columns as decimal.Decimal; every consumer
        # (Section 9 model code, adapters) does plain float arithmetic, so
        # normalize once here rather than per-field at every query site.
        for k, v in vec.items():
            if isinstance(v, decimal.Decimal):
                vec[k] = float(v)
        return vec
    finally:
        if own_conn:
            conn.close()


# ---------------------------------------------------------------------------
# Batch materialization to Parquet
# ---------------------------------------------------------------------------

def build_features_batch(game_ids: list, profile: str, out_path: Path) -> int:
    conn = _connect()
    vectors = []
    errors = []
    try:
        for gid in game_ids:
            try:
                vectors.append(build_features(gid, profile, conn=conn))
            except LeakageError:
                raise  # never swallow a leakage hard-fail
            except Exception as e:
                errors.append((gid, str(e)))
    finally:
        conn.close()

    if errors:
        print(f"[feature_engine] {len(errors)} game(s) failed to build (skipped):")
        for gid, msg in errors[:10]:
            print(f"  {gid}: {msg}")

    if not vectors:
        print("[feature_engine] nothing to write.")
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(vectors)
    pq.write_table(table, out_path)
    print(f"[feature_engine] wrote {len(vectors)} vectors -> {out_path}")
    return len(vectors)


def main():
    ap = argparse.ArgumentParser(description="Build Layer-1 feature vectors from Postgres.")
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--profile", choices=["m1_baseline", "m2_rich"], default="m1_baseline")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT game_id FROM games WHERE extract(year from slate_date) = %s "
                "AND is_final ORDER BY game_id",
                (args.season,),
            )
            game_ids = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()

    print(f"[feature_engine] {len(game_ids)} final games for season {args.season}, profile={args.profile}")
    out_path = Path(args.out) if args.out else FEATURES_DIR / f"{args.profile}_{args.season}.parquet"
    build_features_batch(game_ids, args.profile, out_path)


if __name__ == "__main__":
    main()
