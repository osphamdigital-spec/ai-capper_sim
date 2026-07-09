#!/usr/bin/env python
"""
scripts/load_statcast_daily.py

AS-OF-DATE SNAPSHOT LOADER (SUPPLEMENTAL) — fills the Statcast columns in the
already-populated `hitter_stats_daily` / `pitcher_stats_daily` tables (Tier A
+ Tier B, schema v1.1) and populates the two new per-pitch-grain Tier C tables
`pitch_arsenal_daily` / `batter_vs_pitchtype_daily`, all from Baseball
Savant's free statcast_search CSV endpoint. Does NOT insert new
hitter/pitcher_stats_daily rows and does NOT load raw per-pitch data into
`pitch_data` (that is a separate, larger pull for later) -- it pulls
per-pitch CSV transiently, aggregates in memory, and discards the raw rows.
One event-level CSV pull per week backs every column below.

Columns filled -- Tier A (unchanged):
  hitter_stats_daily : xwoba, barrel_pct, hardhit_pct
  pitcher_stats_daily: velocity (avg fastball release speed), csw_pct

Columns filled -- Tier B (schema v1.1):
  hitter_stats_daily : xba, xslg, avg_exit_velo, launch_angle, sweet_spot_pct,
                        chase_pct, whiff_pct, swing_pct, contact_pct
  pitcher_stats_daily: xba_allowed, xslg_allowed, xwoba_allowed,
                        barrel_pct_allowed, hardhit_pct_allowed,
                        avg_exit_velo_allowed, extension, release_height,
                        release_side, avg_spin, h_break, v_break,
                        xwoba_vs_lhb, xwoba_vs_rhb, barrel_pct_vs_lhb,
                        barrel_pct_vs_rhb

Tables filled -- Tier C (schema v1.1, upsert):
  pitch_arsenal_daily        : per (pitcher, date, pitch_type)
  batter_vs_pitchtype_daily  : per (batter, date, pitch_type)

Deliberately NOT filled here (see docs/INPUT_CONTRACT.md / user decision
2026-07-09): sprint_speed -- Savant's sprint speed is a season-cumulative
leaderboard metric with no as-of-date reconstruction path from statcast_search;
left NULL rather than stamping a season value backward across earlier dates.

APPROXIMATIONS (documented, not fabricated):
  - h_break / v_break use Savant's raw pfx_x / pfx_z units (feet), not the
    x12 inches convention some sites display.
  - run_value in both Tier C tables is our own delta_run_exp-based sum
    (pitcher-perspective = -delta_run_exp, batter-perspective = +delta_run_exp),
    NOT Savant's own proprietary "Run Value" metric, which uses a different
    linear-weights model we cannot reproduce for free. Directionally similar,
    not numerically identical.
  - batter_vs_pitchtype_daily.slg is derived from `events` (single/double/
    triple/home_run/out-type) per pitch type: total_bases / AB, the standard
    definition, computed ourselves rather than pulled from a pre-built field.
  - zone-based chase/whiff/swing/contact %: Savant `zone` 1-9 = in the
    strike zone, 11-14 = outside (the standard Savant convention). Swing =
    any `description` containing a swing (foul, hit_into_play, swinging_
    strike[_blocked]). This mirrors Savant's own published methodology.

Leakage rule: same as every other loader in this repo -- a row/table entry
stamped stat_date holds the CUMULATIVE season line THROUGH that date only. We
pull Savant's per-pitch CSV in weekly batches (politer than per-player-per-day
or per-pitch-type-per-day), bucket every pitch/event by (player_id, game_date)
and, for Tier C, additionally by pitch_type, then for each EXISTING
(player_id, stat_date) row already in hitter/pitcher_stats_daily (created by
the Stats-API loaders) we compute the cumulative Statcast aggregate using only
events with game_date <= stat_date and UPDATE that row. Tier C rows are
upserted directly (they don't pre-exist) but are still gated to only the set
of stat_dates that already have a matching Stats-API row for that player, so
Tier C never introduces a date the rest of the pipeline doesn't already know
about.

Source: https://baseballsavant.mlb.com/statcast_search/csv (type=details,
one row per pitch). Barrel flag: Savant's own `launch_speed_angle == 6`.
Hard-hit: launch_speed >= 95. xwOBA: PA-weighted mean of
`estimated_woba_using_speedangle` over rows where `woba_denom` = 1 (Savant's
own PA-ending-event denominator, not raw batted-ball count). Fastball velo:
mean `release_speed` over pitch_type in (FF, SI, FT, FA). CSW%: pitches whose
`description` is a called/swinging strike, over all pitches.

Usage:
    pip install psycopg2-binary requests   # one-time
    python scripts/load_statcast_daily.py --season 2024
    python scripts/load_statcast_daily.py --start 2024-04-01 --end 2024-04-07  # smoke test

    DATABASE_URL=postgresql://capper:something_local@localhost:5432/capper_sim \
        python scripts/load_statcast_daily.py --season 2024

Requires the docker Postgres to be up, schema_v1_1.sql applied, and
hitter_stats_daily/pitcher_stats_daily already populated for the range
(scripts/load_hitter_stats_daily.py / load_pitcher_stats_daily.py).
"""

import argparse
import csv
import io
import os
import time
from collections import defaultdict
from datetime import date, timedelta

import psycopg2
import requests
from psycopg2.extras import execute_batch

SAVANT_CSV_URL = "https://baseballsavant.mlb.com/statcast_search/csv"
DEFAULT_DB = "postgresql://capper:something_local@localhost:5432/capper_sim"
FASTBALL_TYPES = {"FF", "SI", "FT", "FA"}
STRIKE_DESCRIPTIONS = {"called_strike", "swinging_strike", "swinging_strike_blocked"}
SWING_DESCRIPTIONS = {
    "foul", "hit_into_play", "swinging_strike", "swinging_strike_blocked",
    "foul_tip", "foul_bunt", "missed_bunt",
}
WHIFF_DESCRIPTIONS = {"swinging_strike", "swinging_strike_blocked", "foul_tip"}
IN_ZONE = {"1", "2", "3", "4", "5", "6", "7", "8", "9"}
OUT_ZONE = {"11", "12", "13", "14"}
HIT_EVENT_BASES = {"single": 1, "double": 2, "triple": 3, "home_run": 4}
# events that count as an at-bat (excludes BB/HBP/SF/SH/catcher's interference)
AB_EVENTS_EXCLUDE = {
    "walk", "hit_by_pitch", "sac_fly", "sac_fly_double_play", "sac_bunt",
    "sac_bunt_double_play", "catcher_interf", None, "",
}


def week_ranges(start, end):
    cur = start
    while cur <= end:
        wend = min(cur + timedelta(days=6), end)
        yield cur, wend
        cur = wend + timedelta(days=1)


def fetch_week_csv(gt, lt, retries=3):
    params = {
        "all": "true",
        "hfGT": "R|",
        "hfSea": "",
        "game_date_gt": gt.isoformat(),
        "game_date_lt": lt.isoformat(),
        "player_type": "batter",
        "type": "details",
    }
    for attempt in range(retries):
        try:
            resp = requests.get(SAVANT_CSV_URL, params=params, timeout=120)
            resp.raise_for_status()
            return resp.content.decode("utf-8-sig")  # Savant CSV is BOM-prefixed
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(5)


def _new_hitter_bucket():
    return {
        "woba_sum": 0.0, "woba_n": 0, "barrels": 0, "hh": 0, "bbe": 0,
        "xba_sum": 0.0, "xba_n": 0, "xslg_sum": 0.0, "xslg_n": 0,
        "ev_sum": 0.0, "la_sum": 0.0, "sweet_spot": 0,
        "pitches": 0, "swings": 0, "whiffs": 0,
        "out_zone_pitches": 0, "out_zone_swings": 0,
    }


def _new_pitcher_bucket():
    return {
        "velo_sum": 0.0, "velo_n": 0, "strikes": 0, "pitches": 0,
        # allowed-side batting metrics (pitcher is the defender here)
        "woba_sum": 0.0, "woba_n": 0, "barrels": 0, "hh": 0, "bbe": 0,
        "xba_sum": 0.0, "xba_n": 0, "xslg_sum": 0.0, "xslg_n": 0,
        "ev_sum": 0.0, "ev_n": 0,
        "ext_sum": 0.0, "ext_n": 0, "relz_sum": 0.0, "relx_sum": 0.0,
        "spin_sum": 0.0, "spin_n": 0, "pfxx_sum": 0.0, "pfxz_sum": 0.0, "pfx_n": 0,
        "woba_l_sum": 0.0, "woba_l_n": 0, "woba_r_sum": 0.0, "woba_r_n": 0,
        "barrels_l": 0, "bbe_l": 0, "barrels_r": 0, "bbe_r": 0,
    }


def _new_arsenal_bucket():
    return {
        "pitches": 0, "velo_sum": 0.0, "velo_n": 0, "spin_sum": 0.0, "spin_n": 0,
        "pfxx_sum": 0.0, "pfxz_sum": 0.0, "pfx_n": 0, "run_value": 0.0,
    }


def _new_bvp_bucket():
    return {
        "pitches": 0, "run_value": 0.0,
        "woba_sum": 0.0, "woba_n": 0,
        "total_bases": 0, "ab": 0,
        "swings": 0, "whiffs": 0,
        "out_zone_pitches": 0, "out_zone_swings": 0,
    }


def parse_week(csv_text):
    """Returns four dicts of day-buckets keyed by (player_id, game_date)
    [+ pitch_type for arsenal / bvp]:
      hitter_days, pitcher_days, arsenal_days (pitcher,date,pitch_type),
      bvp_days (batter,date,pitch_type)
    """
    hitter_days = defaultdict(_new_hitter_bucket)
    pitcher_days = defaultdict(_new_pitcher_bucket)
    arsenal_days = defaultdict(_new_arsenal_bucket)
    bvp_days = defaultdict(_new_bvp_bucket)

    reader = csv.DictReader(io.StringIO(csv_text))
    for row in reader:
        gdate_str = row.get("game_date")
        if not gdate_str:
            continue
        gdate = date.fromisoformat(gdate_str)

        batter_id = row.get("batter")
        pitcher_id = row.get("pitcher")
        pitch_type = row.get("pitch_type") or None
        description = row.get("description")
        zone = row.get("zone")
        stand = row.get("stand")  # batter handedness: L / R
        is_swing = description in SWING_DESCRIPTIONS
        is_whiff = description in WHIFF_DESCRIPTIONS
        is_out_zone = zone in OUT_ZONE
        is_pa_end = row.get("woba_denom") == "1"
        launch_speed = row.get("launch_speed")
        launch_angle = row.get("launch_angle")
        is_barrel = row.get("launch_speed_angle") == "6"
        # true batted-ball-event = ball put in play (type == "X"), NOT any pitch
        # with recorded exit velo -- fouls carry launch_speed too and must be excluded
        is_bbe = row.get("type") == "X" and bool(launch_speed)
        xwoba = row.get("estimated_woba_using_speedangle")
        xba = row.get("estimated_ba_using_speedangle")
        xslg = row.get("estimated_slg_using_speedangle")
        delta_run_exp = row.get("delta_run_exp")
        events = row.get("events")

        # ---------------- pitcher-side: velo/csw (Tier A) + allowed/repertoire (Tier B/C) ----------------
        if pitcher_id:
            pid = int(pitcher_id)
            pd = pitcher_days[(pid, gdate)]
            pd["pitches"] += 1
            if description in STRIKE_DESCRIPTIONS:
                pd["strikes"] += 1
            if pitch_type in FASTBALL_TYPES and row.get("release_speed"):
                pd["velo_sum"] += float(row["release_speed"])
                pd["velo_n"] += 1
            if row.get("release_extension"):
                pd["ext_sum"] += float(row["release_extension"]); pd["ext_n"] += 1
            if row.get("release_pos_z"):
                pd["relz_sum"] += float(row["release_pos_z"])
            if row.get("release_pos_x"):
                pd["relx_sum"] += float(row["release_pos_x"])
            if row.get("release_spin_rate"):
                pd["spin_sum"] += float(row["release_spin_rate"]); pd["spin_n"] += 1
            if row.get("pfx_x") and row.get("pfx_z"):
                pd["pfxx_sum"] += float(row["pfx_x"]); pd["pfxz_sum"] += float(row["pfx_z"]); pd["pfx_n"] += 1

            if is_pa_end:
                pd["woba_n"] += 1
                if xwoba:
                    pd["woba_sum"] += float(xwoba)
                if xba:
                    pd["xba_sum"] += float(xba); pd["xba_n"] += 1
                if xslg:
                    pd["xslg_sum"] += float(xslg); pd["xslg_n"] += 1
                if stand == "L":
                    pd["woba_l_n"] += 1
                    if xwoba:
                        pd["woba_l_sum"] += float(xwoba)
                elif stand == "R":
                    pd["woba_r_n"] += 1
                    if xwoba:
                        pd["woba_r_sum"] += float(xwoba)
            if is_bbe:
                pd["bbe"] += 1
                pd["ev_sum"] += float(launch_speed); pd["ev_n"] += 1
                hh = float(launch_speed) >= 95
                if hh:
                    pd["hh"] += 1
                if is_barrel:
                    pd["barrels"] += 1
                if stand == "L":
                    pd["bbe_l"] += 1
                    if is_barrel:
                        pd["barrels_l"] += 1
                elif stand == "R":
                    pd["bbe_r"] += 1
                    if is_barrel:
                        pd["barrels_r"] += 1

            # arsenal: per (pitcher, date, pitch_type)
            if pitch_type:
                ad = arsenal_days[(pid, gdate, pitch_type)]
                ad["pitches"] += 1
                if row.get("release_speed"):
                    ad["velo_sum"] += float(row["release_speed"]); ad["velo_n"] += 1
                if row.get("release_spin_rate"):
                    ad["spin_sum"] += float(row["release_spin_rate"]); ad["spin_n"] += 1
                if row.get("pfx_x") and row.get("pfx_z"):
                    ad["pfxx_sum"] += float(row["pfx_x"]); ad["pfxz_sum"] += float(row["pfx_z"]); ad["pfx_n"] += 1
                if delta_run_exp:
                    ad["run_value"] += -float(delta_run_exp)  # pitcher perspective

        # ---------------- hitter-side: Tier A + Tier B plate discipline ----------------
        if batter_id:
            bid = int(batter_id)
            hd = hitter_days[(bid, gdate)]
            hd["pitches"] += 1
            if is_swing:
                hd["swings"] += 1
                if is_whiff:
                    hd["whiffs"] += 1
            if is_out_zone:
                hd["out_zone_pitches"] += 1
                if is_swing:
                    hd["out_zone_swings"] += 1

            if is_pa_end:
                hd["woba_n"] += 1
                if xwoba:
                    hd["woba_sum"] += float(xwoba)
                if xba:
                    hd["xba_sum"] += float(xba); hd["xba_n"] += 1
                if xslg:
                    hd["xslg_sum"] += float(xslg); hd["xslg_n"] += 1
            if is_bbe:
                hd["bbe"] += 1
                hd["ev_sum"] += float(launch_speed)
                if launch_angle:
                    hd["la_sum"] += float(launch_angle)
                    la = float(launch_angle)
                    if 8 <= la <= 32:
                        hd["sweet_spot"] += 1
                if float(launch_speed) >= 95:
                    hd["hh"] += 1
                if is_barrel:
                    hd["barrels"] += 1

            # batter-vs-pitchtype
            if pitch_type:
                bvd = bvp_days[(bid, gdate, pitch_type)]
                bvd["pitches"] += 1
                if delta_run_exp:
                    bvd["run_value"] += float(delta_run_exp)  # batter perspective
                if is_swing:
                    bvd["swings"] += 1
                    if is_whiff:
                        bvd["whiffs"] += 1
                if is_out_zone:
                    bvd["out_zone_pitches"] += 1
                    if is_swing:
                        bvd["out_zone_swings"] += 1
                if is_pa_end:
                    bvd["woba_n"] += 1
                    if xwoba:
                        bvd["woba_sum"] += float(xwoba)
                if events not in AB_EVENTS_EXCLUDE:
                    bvd["ab"] += 1
                    bvd["total_bases"] += HIT_EVENT_BASES.get(events, 0)

    return hitter_days, pitcher_days, arsenal_days, bvp_days


def _sorted_by_player(day_buckets):
    """{(pid, date): bucket} -> {pid: [(date, bucket), ...]} sorted by date."""
    grouped = defaultdict(list)
    for (pid, d), bucket in day_buckets.items():
        grouped[pid].append((d, bucket))
    for pid in grouped:
        grouped[pid].sort(key=lambda t: t[0])
    return grouped


def _sorted_by_player_multitype(day_buckets):
    """{(pid, date, extra): bucket} -> {pid: [(date, extra, bucket), ...]} sorted by date."""
    grouped = defaultdict(list)
    for (pid, d, extra), bucket in day_buckets.items():
        grouped[pid].append((d, extra, bucket))
    for pid in grouped:
        grouped[pid].sort(key=lambda t: t[0])
    return grouped


def _targets_by_player(targets):
    grouped = defaultdict(list)
    for pid, d in targets:
        grouped[pid].append(d)
    for pid in grouped:
        grouped[pid].sort()
    return grouped


def cumulative_simple(day_buckets, targets, new_bucket_fn):
    """Linear merge-join: for each (player, date) target, the cumulative sum
    of every bucket for that player with date <= target date. O(buckets +
    targets) per player, instead of re-scanning the whole dict per target."""
    by_player_buckets = _sorted_by_player(day_buckets)
    by_player_targets = _targets_by_player(targets)

    result = {}
    for pid, dates in by_player_targets.items():
        buckets = by_player_buckets.get(pid, [])
        cum = new_bucket_fn()
        seen_any = False
        bi = 0
        for d in dates:
            while bi < len(buckets) and buckets[bi][0] <= d:
                b = buckets[bi][1]
                for f in cum:
                    cum[f] += b[f]
                seen_any = True
                bi += 1
            result[(pid, d)] = dict(cum) if seen_any else None
    return result


def cumulative_multitype(day_buckets, targets, new_bucket_fn):
    """Same merge-join, but each player's buckets carry an extra `pitch_type`
    key -- returns {(pid, date): {pitch_type: cumulative_bucket, ...}}."""
    by_player_buckets = _sorted_by_player_multitype(day_buckets)
    by_player_targets = _targets_by_player(targets)

    result = {}
    for pid, dates in by_player_targets.items():
        buckets = by_player_buckets.get(pid, [])
        cum_by_type = defaultdict(new_bucket_fn)
        bi = 0
        for d in dates:
            while bi < len(buckets) and buckets[bi][0] <= d:
                _, extra, b = buckets[bi]
                agg = cum_by_type[extra]
                for f in agg:
                    agg[f] += b[f]
                bi += 1
            result[(pid, d)] = {t: dict(v) for t, v in cum_by_type.items()}
    return result


def build_hitter_row(agg):
    if agg is None:
        return None
    xwoba = round(agg["woba_sum"] / agg["woba_n"], 3) if agg["woba_n"] else None
    barrel_pct = round(100.0 * agg["barrels"] / agg["bbe"], 2) if agg["bbe"] else None
    hardhit_pct = round(100.0 * agg["hh"] / agg["bbe"], 2) if agg["bbe"] else None
    xba = round(agg["xba_sum"] / agg["xba_n"], 3) if agg["xba_n"] else None
    xslg = round(agg["xslg_sum"] / agg["xslg_n"], 3) if agg["xslg_n"] else None
    avg_exit_velo = round(agg["ev_sum"] / agg["bbe"], 2) if agg["bbe"] else None
    launch_angle = round(agg["la_sum"] / agg["bbe"], 2) if agg["bbe"] else None
    sweet_spot_pct = round(100.0 * agg["sweet_spot"] / agg["bbe"], 2) if agg["bbe"] else None
    chase_pct = round(100.0 * agg["out_zone_swings"] / agg["out_zone_pitches"], 2) if agg["out_zone_pitches"] else None
    whiff_pct = round(100.0 * agg["whiffs"] / agg["swings"], 2) if agg["swings"] else None
    swing_pct = round(100.0 * agg["swings"] / agg["pitches"], 2) if agg["pitches"] else None
    contact_pct = round(100.0 * (agg["swings"] - agg["whiffs"]) / agg["swings"], 2) if agg["swings"] else None

    return {
        "xwoba": xwoba, "barrel_pct": barrel_pct, "hardhit_pct": hardhit_pct,
        "xba": xba, "xslg": xslg, "avg_exit_velo": avg_exit_velo,
        "launch_angle": launch_angle, "sweet_spot_pct": sweet_spot_pct,
        "chase_pct": chase_pct, "whiff_pct": whiff_pct, "swing_pct": swing_pct,
        "contact_pct": contact_pct,
    }


def build_pitcher_row(agg):
    if agg is None:
        return None
    velocity = round(agg["velo_sum"] / agg["velo_n"], 2) if agg["velo_n"] else None
    csw_pct = round(100.0 * agg["strikes"] / agg["pitches"], 2) if agg["pitches"] else None
    xwoba_allowed = round(agg["woba_sum"] / agg["woba_n"], 3) if agg["woba_n"] else None
    xba_allowed = round(agg["xba_sum"] / agg["xba_n"], 3) if agg["xba_n"] else None
    xslg_allowed = round(agg["xslg_sum"] / agg["xslg_n"], 3) if agg["xslg_n"] else None
    barrel_pct_allowed = round(100.0 * agg["barrels"] / agg["bbe"], 2) if agg["bbe"] else None
    hardhit_pct_allowed = round(100.0 * agg["hh"] / agg["bbe"], 2) if agg["bbe"] else None
    avg_exit_velo_allowed = round(agg["ev_sum"] / agg["ev_n"], 2) if agg["ev_n"] else None
    extension = round(agg["ext_sum"] / agg["ext_n"], 2) if agg["ext_n"] else None
    release_height = round(agg["relz_sum"] / agg["pitches"], 2) if agg["pitches"] else None
    release_side = round(agg["relx_sum"] / agg["pitches"], 2) if agg["pitches"] else None
    avg_spin = round(agg["spin_sum"] / agg["spin_n"], 1) if agg["spin_n"] else None
    h_break = round(agg["pfxx_sum"] / agg["pfx_n"], 2) if agg["pfx_n"] else None
    v_break = round(agg["pfxz_sum"] / agg["pfx_n"], 2) if agg["pfx_n"] else None
    xwoba_vs_lhb = round(agg["woba_l_sum"] / agg["woba_l_n"], 3) if agg["woba_l_n"] else None
    xwoba_vs_rhb = round(agg["woba_r_sum"] / agg["woba_r_n"], 3) if agg["woba_r_n"] else None
    barrel_pct_vs_lhb = round(100.0 * agg["barrels_l"] / agg["bbe_l"], 2) if agg["bbe_l"] else None
    barrel_pct_vs_rhb = round(100.0 * agg["barrels_r"] / agg["bbe_r"], 2) if agg["bbe_r"] else None

    return {
        "velocity": velocity, "csw_pct": csw_pct,
        "xba_allowed": xba_allowed, "xslg_allowed": xslg_allowed,
        "xwoba_allowed": xwoba_allowed, "barrel_pct_allowed": barrel_pct_allowed,
        "hardhit_pct_allowed": hardhit_pct_allowed, "avg_exit_velo_allowed": avg_exit_velo_allowed,
        "extension": extension, "release_height": release_height, "release_side": release_side,
        "avg_spin": avg_spin, "h_break": h_break, "v_break": v_break,
        "xwoba_vs_lhb": xwoba_vs_lhb, "xwoba_vs_rhb": xwoba_vs_rhb,
        "barrel_pct_vs_lhb": barrel_pct_vs_lhb, "barrel_pct_vs_rhb": barrel_pct_vs_rhb,
    }


def build_arsenal_rows(pitcher_id, by_type, total_pitches):
    """One row per pitch_type this pitcher has thrown as-of as_of_date.
    by_type: {pitch_type: cumulative_bucket} as returned by cumulative_multitype."""
    rows = []
    for ptype, agg in by_type.items():
        if agg["pitches"] == 0:
            continue
        rows.append({
            "pitcher_id": pitcher_id, "pitch_type": ptype,
            "usage_pct": round(100.0 * agg["pitches"] / total_pitches, 2) if total_pitches else None,
            "velocity": round(agg["velo_sum"] / agg["velo_n"], 2) if agg["velo_n"] else None,
            "spin": round(agg["spin_sum"] / agg["spin_n"], 1) if agg["spin_n"] else None,
            "h_break": round(agg["pfxx_sum"] / agg["pfx_n"], 2) if agg["pfx_n"] else None,
            "v_break": round(agg["pfxz_sum"] / agg["pfx_n"], 2) if agg["pfx_n"] else None,
            "run_value": round(agg["run_value"], 2),
            "pitches": agg["pitches"],
        })
    return rows


def build_bvp_rows(batter_id, by_type):
    """One row per pitch_type this batter has faced as-of as_of_date.
    by_type: {pitch_type: cumulative_bucket} as returned by cumulative_multitype."""
    rows = []
    for ptype, agg in by_type.items():
        if agg["pitches"] == 0:
            continue
        xwoba = round(agg["woba_sum"] / agg["woba_n"], 3) if agg["woba_n"] else None
        slg = round(agg["total_bases"] / agg["ab"], 3) if agg["ab"] else None
        whiff_pct = round(100.0 * agg["whiffs"] / agg["swings"], 2) if agg["swings"] else None
        chase_pct = round(100.0 * agg["out_zone_swings"] / agg["out_zone_pitches"], 2) if agg["out_zone_pitches"] else None
        rows.append({
            "batter_id": batter_id, "pitch_type": ptype,
            "run_value": round(agg["run_value"], 2),
            "xwoba": xwoba, "slg": slg, "whiff_pct": whiff_pct, "chase_pct": chase_pct,
            "pitches": agg["pitches"],
        })
    return rows


HITTER_UPDATE = """
UPDATE hitter_stats_daily
SET xwoba = %(xwoba)s, barrel_pct = %(barrel_pct)s, hardhit_pct = %(hardhit_pct)s,
    xba = %(xba)s, xslg = %(xslg)s, avg_exit_velo = %(avg_exit_velo)s,
    launch_angle = %(launch_angle)s, sweet_spot_pct = %(sweet_spot_pct)s,
    chase_pct = %(chase_pct)s, whiff_pct = %(whiff_pct)s, swing_pct = %(swing_pct)s,
    contact_pct = %(contact_pct)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""

PITCHER_UPDATE = """
UPDATE pitcher_stats_daily
SET velocity = %(velocity)s, csw_pct = %(csw_pct)s,
    xba_allowed = %(xba_allowed)s, xslg_allowed = %(xslg_allowed)s,
    xwoba_allowed = %(xwoba_allowed)s, barrel_pct_allowed = %(barrel_pct_allowed)s,
    hardhit_pct_allowed = %(hardhit_pct_allowed)s, avg_exit_velo_allowed = %(avg_exit_velo_allowed)s,
    extension = %(extension)s, release_height = %(release_height)s, release_side = %(release_side)s,
    avg_spin = %(avg_spin)s, h_break = %(h_break)s, v_break = %(v_break)s,
    xwoba_vs_lhb = %(xwoba_vs_lhb)s, xwoba_vs_rhb = %(xwoba_vs_rhb)s,
    barrel_pct_vs_lhb = %(barrel_pct_vs_lhb)s, barrel_pct_vs_rhb = %(barrel_pct_vs_rhb)s
WHERE player_id = %(player_id)s AND stat_date = %(stat_date)s;
"""

ARSENAL_UPSERT = """
INSERT INTO pitch_arsenal_daily (
    pitcher_id, stat_date, pitch_type, usage_pct, velocity, spin, h_break, v_break, run_value, pitches
) VALUES (
    %(pitcher_id)s, %(stat_date)s, %(pitch_type)s, %(usage_pct)s, %(velocity)s, %(spin)s,
    %(h_break)s, %(v_break)s, %(run_value)s, %(pitches)s
)
ON CONFLICT (pitcher_id, stat_date, pitch_type) DO UPDATE SET
    usage_pct = EXCLUDED.usage_pct, velocity = EXCLUDED.velocity, spin = EXCLUDED.spin,
    h_break = EXCLUDED.h_break, v_break = EXCLUDED.v_break, run_value = EXCLUDED.run_value,
    pitches = EXCLUDED.pitches;
"""

BVP_UPSERT = """
INSERT INTO batter_vs_pitchtype_daily (
    batter_id, stat_date, pitch_type, run_value, xwoba, slg, whiff_pct, chase_pct, pitches
) VALUES (
    %(batter_id)s, %(stat_date)s, %(pitch_type)s, %(run_value)s, %(xwoba)s, %(slg)s,
    %(whiff_pct)s, %(chase_pct)s, %(pitches)s
)
ON CONFLICT (batter_id, stat_date, pitch_type) DO UPDATE SET
    run_value = EXCLUDED.run_value, xwoba = EXCLUDED.xwoba, slg = EXCLUDED.slg,
    whiff_pct = EXCLUDED.whiff_pct, chase_pct = EXCLUDED.chase_pct, pitches = EXCLUDED.pitches;
"""


def main():
    ap = argparse.ArgumentParser(description="Fill Statcast Tier A/B/C in Postgres.")
    ap.add_argument("--season", type=int, help="e.g. 2024 (uses Mar 1 - Nov 15)")
    ap.add_argument("--start", type=str, help="YYYY-MM-DD override")
    ap.add_argument("--end", type=str, help="YYYY-MM-DD override")
    args = ap.parse_args()

    if args.start and args.end:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    elif args.season:
        start, end = date(args.season, 3, 1), date(args.season, 11, 15)
    else:
        ap.error("must pass --season or --start/--end")

    db_url = os.environ.get("DATABASE_URL", DEFAULT_DB)
    print(f"[load_statcast_daily] {start} .. {end}  ->  {db_url.rsplit('@',1)[-1]}")

    conn = psycopg2.connect(db_url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT player_id, stat_date FROM hitter_stats_daily "
                "WHERE stat_date BETWEEN %s AND %s",
                (start, end),
            )
            hitter_targets = cur.fetchall()
            cur.execute(
                "SELECT player_id, stat_date FROM pitcher_stats_daily "
                "WHERE stat_date BETWEEN %s AND %s",
                (start, end),
            )
            pitcher_targets = cur.fetchall()
        print(f"[load_statcast_daily] {len(hitter_targets)} hitter rows, "
              f"{len(pitcher_targets)} pitcher rows in range to update")

        hitter_days = defaultdict(_new_hitter_bucket)
        pitcher_days = defaultdict(_new_pitcher_bucket)
        arsenal_days = defaultdict(_new_arsenal_bucket)
        bvp_days = defaultdict(_new_bvp_bucket)

        weeks = list(week_ranges(start, end))
        for i, (wstart, wend) in enumerate(weeks, 1):
            print(f"[load_statcast_daily] fetching week {i}/{len(weeks)}: {wstart}..{wend}")
            csv_text = fetch_week_csv(wstart, wend)
            hd, pd_, ad, bvd = parse_week(csv_text)
            for k, v in hd.items():
                for field in v:
                    hitter_days[k][field] += v[field]
            for k, v in pd_.items():
                for field in v:
                    pitcher_days[k][field] += v[field]
            for k, v in ad.items():
                for field in v:
                    arsenal_days[k][field] += v[field]
            for k, v in bvd.items():
                for field in v:
                    bvp_days[k][field] += v[field]
            time.sleep(3)  # politer than the Stats API -- rate-limit per week, not per player

        print("[load_statcast_daily] computing cumulative as-of aggregates (linear merge-join)...")
        hitter_cum = cumulative_simple(hitter_days, hitter_targets, _new_hitter_bucket)
        pitcher_cum = cumulative_simple(pitcher_days, pitcher_targets, _new_pitcher_bucket)
        arsenal_cum = cumulative_multitype(arsenal_days, pitcher_targets, _new_arsenal_bucket)
        bvp_cum = cumulative_multitype(bvp_days, hitter_targets, _new_bvp_bucket)

        # ---- Tier A + B: hitter_stats_daily / pitcher_stats_daily ----
        h_rows, h_missing = [], 0
        for player_id, stat_date in hitter_targets:
            built = build_hitter_row(hitter_cum.get((player_id, stat_date)))
            if built is None:
                h_missing += 1
                continue
            built["player_id"] = player_id
            built["stat_date"] = stat_date
            h_rows.append(built)

        p_rows, p_missing = [], 0
        pitcher_total_pitches = {}  # (pitcher_id, stat_date) -> total pitches as-of, for arsenal usage_pct
        for player_id, stat_date in pitcher_targets:
            agg = pitcher_cum.get((player_id, stat_date))
            pitcher_total_pitches[(player_id, stat_date)] = agg["pitches"] if agg else 0
            built = build_pitcher_row(agg)
            if built is None:
                p_missing += 1
                continue
            built["player_id"] = player_id
            built["stat_date"] = stat_date
            p_rows.append(built)

        with conn, conn.cursor() as cur:
            execute_batch(cur, HITTER_UPDATE, h_rows, page_size=500)
            execute_batch(cur, PITCHER_UPDATE, p_rows, page_size=500)

        print(f"[load_statcast_daily] Tier A/B: updated {len(h_rows)} hitter rows "
              f"({h_missing} had no Statcast events as-of, left NULL)")
        print(f"[load_statcast_daily] Tier A/B: updated {len(p_rows)} pitcher rows "
              f"({p_missing} had no Statcast events as-of, left NULL)")

        # ---- Tier C: pitch_arsenal_daily ----
        arsenal_rows = []
        for player_id, stat_date in pitcher_targets:
            total_pitches = pitcher_total_pitches.get((player_id, stat_date), 0)
            if total_pitches == 0:
                continue
            by_type = arsenal_cum.get((player_id, stat_date), {})
            for row in build_arsenal_rows(player_id, by_type, total_pitches):
                row["stat_date"] = stat_date
                arsenal_rows.append(row)
        with conn, conn.cursor() as cur:
            execute_batch(cur, ARSENAL_UPSERT, arsenal_rows, page_size=500)
        print(f"[load_statcast_daily] Tier C: upserted {len(arsenal_rows)} pitch_arsenal_daily rows")

        # ---- Tier C: batter_vs_pitchtype_daily ----
        bvp_rows = []
        for player_id, stat_date in hitter_targets:
            by_type = bvp_cum.get((player_id, stat_date), {})
            for row in build_bvp_rows(player_id, by_type):
                row["stat_date"] = stat_date
                bvp_rows.append(row)
        with conn, conn.cursor() as cur:
            execute_batch(cur, BVP_UPSERT, bvp_rows, page_size=500)
        print(f"[load_statcast_daily] Tier C: upserted {len(bvp_rows)} batter_vs_pitchtype_daily rows")

    finally:
        conn.close()


if __name__ == "__main__":
    main()
