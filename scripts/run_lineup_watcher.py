#!/usr/bin/env python
"""
scripts/run_lineup_watcher.py  --  JIT trigger (build step 4 of 7)

Polls the MLB API for lineup confirmation. When both lineups for a game are
confirmed, the game is grouped into a 40-minute cluster. At T-60 before the
earliest first pitch in a cluster, this script calls build_prompt() for every
confirmed game x every model in the roster, writing the assembled prompt files.

This script does NOT call any model API. That is step 5 (parser/runner).

Usage:
    py -3.12 scripts/run_lineup_watcher.py --date 2026-06-25
    py -3.12 scripts/run_lineup_watcher.py --date 2026-06-25 --dry-run
    py -3.12 scripts/run_lineup_watcher.py --date 2026-06-25 --poll-interval 90

Reads:
    data/{sport}/{date}/games.json          -- built by fetch scripts
    docs/model_roster.md                    -- active model list (read fresh each fire)
    docs/methods/method2/method2_predictor_{model}_v1.md -- loaded inside build_prompt()
                                             (Method 2 is still v1; Method 1 flipped to v2,
                                             see run_m1_local() below and docs/OPEN_ITEMS.md)

Writes:
    data/{sport}/{date}/games.json          -- updated with confirmed lineup data
    daily/{sport}/{date}/_fired.json        -- cluster/game dedup ledger (crash-safe)
    daily/{sport}/{date}/_closing_captured.json  -- closing-odds capture dedup ledger
    daily/{sport}/{date}/{game_id}/{model}_prompt.txt  -- via build_prompt()
    daily/{sport}/{date}/{game_id}/closing_odds.json   -- via fetch_closing_odds(),
                                             captured T-minus CLOSING_CAPTURE_MINS_BEFORE
                                             of that game's first pitch
"""

import argparse
import json
import re
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).parent.parent
SCRIPTS_DIR  = Path(__file__).parent

# Add scripts/ to path so we can import build_prompt and tz_util
sys.path.insert(0, str(SCRIPTS_DIR))

from tz_util      import ET          # US Eastern timezone object (from v2 tz_util.py)
from build_prompt import build_prompt, load_model_roster  # step-3 module (Method 2 prompts)

# Method 1 v2 (four-layer re-authoring, flipped live 2026-07-13) -- feature_engine
# reads Postgres directly (requires scripts/refresh_daily_stats.py to have run for
# today's slate before fire time), Section 9 + per-model adapters, then the frozen
# Layer 3 calibrator, all reused unchanged from run_method1_v2.py -- never rebuilt
# here. See docs/OPEN_ITEMS.md "Phase E finding" -- M1 has no demonstrated
# backtested edge yet; this flip is an engineering cut-over (honest, calibrated,
# maintainable), not a claim of improved ROI.
from run_method1_v2 import load_method1_v2_fn, MODEL_ADAPTERS, apply_calibration
from feature_engine import build_features
from run_picks import (
    validate_contract, layer_b_math, build_pick, read_best_odds,
    dispatch_model, extract_scenario_json,
)
from config import M2_MAX_CONCURRENCY   # tunable, never hardcoded -- see config.py
from author_method2 import FENCE_RE   # reused, not rebuilt -- same fence regex as authoring
from consensus import build_consensus_record   # layer 3 -- standalone, never fed back into M1/M2
from fetch_closing_odds import fetch_closing_odds   # per-game closing-line capture (CLV)

# ---------------------------------------------------------------------------
# Constants (all overridable via command-line args)
# ---------------------------------------------------------------------------
MLB_API_BASE        = "https://statsapi.mlb.com/api/v1"
CLUSTER_WINDOW_MINS = 40    # games within 40 min of each other -> same cluster
FIRE_BEFORE_MINS    = 60    # fire cluster at T-60 before earliest first pitch

# Closing-line capture window: open it CLOSING_CAPTURE_MINS_BEFORE minutes
# before a game's first pitch, close it CLOSING_CAPTURE_GRACE_MINS after --
# a bounded window, not "due forever". A game already inside this window when
# the watcher restarts (or a poll tick is late) is still captured on the next
# tick; a game whose window has already closed without a successful capture
# is marked unavailable (never retried -- see mark_closing_unavailable) rather
# than retried every tick until the watcher exits (unbounded API-credit burn
# for a game that will never yield a real closing line once first pitch has
# passed by more than a few minutes).
CLOSING_CAPTURE_MINS_BEFORE = 5
CLOSING_CAPTURE_GRACE_MINS  = 3

# Machine-specific Python path -- used only if subprocess calls are ever needed.
# All internal calls use direct imports, not subprocess.
PYTHON = r"C:\Users\marko\AppData\Local\Programs\Python\Python312\python.exe"


# ---------------------------------------------------------------------------
# MLB API helpers
# ---------------------------------------------------------------------------

def api_get(url: str, params: dict = None) -> dict | None:
    """
    HTTP GET via stdlib urllib (no third-party libs needed).
    Returns parsed JSON dict or None on any error.
    Always fails silently -- a bad poll should never crash the watcher.
    """
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    try:
        # Set a User-Agent header -- some MLB API endpoints reject default Python UA
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"  [API] HTTP {e.code} -- {url}")
        return None
    except urllib.error.URLError as e:
        print(f"  [API] connection error -- {e.reason}")
        return None
    except Exception as e:
        print(f"  [API] unexpected error -- {e}")
        return None


def fetch_confirmed_lineups(date: str) -> dict:
    """
    One MLB API call for the full slate -- returns all games that have both
    home and away batting orders posted.

    Returns: {gamePk (int): {"awayPlayers": [...], "homePlayers": [...]}}

    Only includes games where BOTH sides have non-empty player lists.
    A game with only one side posted is not yet fully confirmed.
    """
    data = api_get(f"{MLB_API_BASE}/schedule", {
        "sportId": 1,
        "date":    date,
        "hydrate": "lineups,probablePitcher,weather,broadcasts",
    })
    if not data:
        return {}

    confirmed = {}
    for date_block in data.get("dates", []):
        for game in date_block.get("games", []):
            pk      = game.get("gamePk")
            lineups = game.get("lineups") or {}
            away_pl = lineups.get("awayPlayers") or []
            home_pl = lineups.get("homePlayers") or []
            # Both sides must have batting orders to count as confirmed
            if pk and away_pl and home_pl:
                confirmed[pk] = lineups

    return confirmed


def parse_batting_order(players: list) -> list:
    """
    Convert a raw awayPlayers/homePlayers list into batting-order dicts.
    Includes bat_hand ("L"/"R"/"S") from batSide.code when available.
    List is already in batting order as returned by the API.
    """
    order = []
    for i, player in enumerate(players, start=1):
        name     = player.get("fullName", "Unknown")
        pos      = player.get("primaryPosition", {}).get("abbreviation", "")
        bat_hand = player.get("batSide", {}).get("code")  # "L", "R", or "S"
        entry    = {"name": name, "pos": pos, "bat_order": i}
        if bat_hand:
            entry["bat_hand"] = bat_hand
        order.append(entry)
    return order


# ---------------------------------------------------------------------------
# Atomic file I/O -- write to .tmp then rename, so a crash never corrupts
# ---------------------------------------------------------------------------

def save_json(path: Path, doc) -> None:
    """Write JSON atomically: temp file -> rename. Crash-safe."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    print(f"  [SAVE] {path.name}")


# ---------------------------------------------------------------------------
# _fired.json -- cluster/game dedup ledger
# ---------------------------------------------------------------------------

def load_fired(path: Path) -> dict:
    """
    Load _fired.json. Returns empty structure if file doesn't exist yet.
    Schema:
      {
        "fired_clusters": ["HH:MM", ...],  -- ET time strings of already-fired clusters
        "fired_games":    ["game_id", ...]  -- individual game_ids whose prompts were built
      }
    """
    if not path.exists():
        return {"fired_clusters": [], "fired_games": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        # Corrupted file -- start fresh (better than crashing)
        return {"fired_clusters": [], "fired_games": []}


def cluster_key(cluster: list) -> str:
    """
    Stable string key for a cluster: HH:MM (ET) of the earliest first pitch.
    Used as the dedup key in _fired.json["fired_clusters"].
    """
    earliest = min(parse_game_dt(g) for g in cluster)
    return earliest.astimezone(ET).strftime("%H:%M")


def mark_cluster_fired(fired_path: Path, fired_doc: dict,
                       key: str, game_ids: list) -> None:
    """
    Record a cluster as fired and save atomically.
    Adds the cluster key and all game_ids to the ledger.
    """
    if key not in fired_doc["fired_clusters"]:
        fired_doc["fired_clusters"].append(key)
    for gid in game_ids:
        if gid not in fired_doc["fired_games"]:
            fired_doc["fired_games"].append(gid)
    save_json(fired_path, fired_doc)


# ---------------------------------------------------------------------------
# _closing_captured.json -- closing-odds capture dedup ledger (per game, not
# per model -- CLV is one line per game, shared across every model's picks).
# Separate file from _fired.json/_processed.json: a distinct concern (market
# data capture, not prediction pipeline stage resolution) with its own
# timing (opens near first pitch, independent of cluster fire/lineup confirm).
# ---------------------------------------------------------------------------

def load_closing_ledger(path: Path) -> dict:
    """
    Load _closing_captured.json. Corrupt/missing file -> start fresh.
    "captured_games" -- a real closing_odds.json was written for this game_id.
    "unavailable_games" -- the capture window closed (T+CLOSING_CAPTURE_GRACE_MINS
    past first pitch) without a successful capture; permanently not retried.
    Grading must treat these two differently: captured -> compute CLV,
    unavailable -> report CLV as unavailable, never fabricated/approximated.
    """
    if not path.exists():
        return {"captured_games": [], "unavailable_games": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.setdefault("captured_games", [])
        doc.setdefault("unavailable_games", [])
        return doc
    except Exception:
        return {"captured_games": [], "unavailable_games": []}


def mark_closing_captured(path: Path, doc: dict, game_ids: list) -> None:
    """Record game_ids as closing-captured (real closing_odds.json written) and save atomically."""
    changed = False
    for gid in game_ids:
        if gid not in doc["captured_games"]:
            doc["captured_games"].append(gid)
            changed = True
    if changed:
        save_json(path, doc)


def mark_closing_unavailable(path: Path, doc: dict, game_ids: list) -> None:
    """
    Record game_ids as closing-unavailable (capture window closed without a
    successful capture) and save atomically. Distinct from captured_games --
    never a real line, so grading must report CLV as unavailable for these,
    not silently skip or approximate.
    """
    changed = False
    for gid in game_ids:
        if gid not in doc["unavailable_games"]:
            doc["unavailable_games"].append(gid)
            changed = True
    if changed:
        save_json(path, doc)


# ---------------------------------------------------------------------------
# Cluster logic (ported from v2, cluster_window and fire_before are constants)
# ---------------------------------------------------------------------------

def parse_game_dt(game: dict) -> datetime:
    """
    Parse commence_et from a games.json game object.
    Falls back to a far-future sentinel if the field is missing or malformed,
    so the game sorts last and is never accidentally fired early.
    """
    try:
        return datetime.fromisoformat(game["commence_et"])
    except Exception:
        # Use a far-future datetime as a safe sentinel
        return datetime(9999, 12, 31, tzinfo=timezone.utc)


def cluster_games(games: list) -> list:
    """
    Group a list of game dicts into time clusters.

    Algorithm: greedy left-anchored merge.
      - Sort games by first-pitch time.
      - Walk left to right: add a game to the current cluster if it starts
        within CLUSTER_WINDOW_MINS of the cluster's EARLIEST game.
      - When the gap exceeds the window, start a new cluster.

    Returns: list of clusters, each cluster is a list of game dicts.
    """
    if not games:
        return []

    sorted_games = sorted(games, key=parse_game_dt)
    clusters     = []
    current      = [sorted_games[0]]
    anchor_dt    = parse_game_dt(sorted_games[0])

    for game in sorted_games[1:]:
        dt  = parse_game_dt(game)
        gap = (dt - anchor_dt).total_seconds()
        if gap <= CLUSTER_WINDOW_MINS * 60:
            current.append(game)
        else:
            clusters.append(current)
            current   = [game]
            anchor_dt = dt

    clusters.append(current)
    return clusters


def fire_time(cluster: list) -> datetime:
    """
    The time this cluster should fire: T-FIRE_BEFORE_MINS before the earliest
    first pitch in the cluster.
    """
    earliest = min(parse_game_dt(g) for g in cluster)
    return earliest - timedelta(minutes=FIRE_BEFORE_MINS)


# ---------------------------------------------------------------------------
# Prompt fire -- calls build_prompt() for every game x model in a cluster
# ---------------------------------------------------------------------------

def run_m1_local(game: dict, model: str, sport: str, date: str,
                 m1_scratch: Path) -> None:
    """
    Method 1 v2 for one game x model: build the Layer 1 feature vector from
    Postgres (feature_engine.build_features -- requires today's slate's games
    row + stat tables to already be refreshed, see scripts/refresh_daily_stats.py
    and docs/RUNBOOK.md), adapt to that model's own Section 9 key names
    (MODEL_ADAPTERS, run_method1_v2.py), run Layer 2, apply the frozen Layer 3
    calibrator (apply_calibration), then the EXISTING Layer B path
    (validate_contract -> layer_b_math -> build_pick) on the CALIBRATED
    model_p/mean_total -- so downstream consensus (scripts/consensus.py)
    compares calibrated, honest predictions. Never calls apply_method2 -- see
    run_method1_local.py's original independence guardrail; that discipline is
    preserved here (M2 is a fully separate call, still v1, until its own
    cut-over -- see docs/OPEN_ITEMS.md).

    No API, no web, no market data reaches the predictor's function -- only
    the DB-backed feature vector, exactly as Method 1's backtest path builds it.

    Writes (UTF-8, atomic):
        daily/{sport}/{date}/{game_id}/{model}_m1_table.json
        daily/{sport}/{date}/{game_id}/{model}_m1_pick.json

    Raises on any failure -- caller wraps this in its own try/except so one
    model's M1 failure never blocks that same game's M2 fire or other models.
    """
    gid = game["game_id"]
    fn = load_method1_v2_fn(model, m1_scratch)
    if fn is None:
        raise RuntimeError(f"no Method 1 v2 Section 9 function loaded for '{model}'")

    vec = build_features(gid, "m1_baseline")
    adapted = MODEL_ADAPTERS[model](vec)
    adapted = {k: v for k, v in adapted.items() if v is not None}
    obj = fn(adapted)
    scenarios, warnings = validate_contract(obj, gid)
    for w in warnings:
        print(f"  [M1 WARN] {model} {gid} -- {w}")
    math_out = layer_b_math(scenarios)

    calibrated = apply_calibration(model, math_out["model_p"], math_out["mean_total"])
    math_out_calibrated = dict(
        math_out,
        model_p=calibrated["model_p_calibrated"],
        mean_total=calibrated["mean_total_calibrated"],
    )

    odds = read_best_odds(game)
    pick = build_pick(game, model, scenarios, obj["dispersion_verdict"], math_out_calibrated, odds)
    pick["model_p_raw"] = math_out["model_p"]
    pick["mean_total_raw"] = math_out["mean_total"]
    pick["calibrator_version"] = calibrated["calibrator_version"]
    # --- STOP here. apply_method2() is intentionally never called (independence). ---

    out_dir = PROJECT_ROOT / "daily" / sport / date / gid
    out_dir.mkdir(parents=True, exist_ok=True)
    save_json(out_dir / f"{model}_m1_table.json", obj)
    save_json(out_dir / f"{model}_m1_pick.json", pick)

    print(f"  [M1 OK]    {model} {gid} -- model_p={pick['model_p']:.4f} "
          f"(raw {pick['model_p_raw']:.4f}) mean_total={pick['mean_total']:.3f} "
          f"ml_units={pick['ml_units']} calibrator={pick['calibrator_version']}")


# ---------------------------------------------------------------------------
# Method 2 execution -- Option A (live API) vs Option B (local exec)
#
# Per owner sign-off (2026-07-02): Option B models (qwen, gemini) run their own
# Section 8 / Execution Declaration code locally, same as Method 1 -- no API
# call, byte-exact on fire-time inputs, cheaper. Only Option A models (kimi,
# chatgpt, opus, deepseek) hit the live API.
# ---------------------------------------------------------------------------

M2_OPTION_A_MODELS = {"kimi", "chatgpt", "opus", "deepseek"}
M2_OPTION_B_MODELS = {"qwen", "gemini"}


def _gemini_input_adapter(fire_payload: dict, game_id: str) -> dict:
    """
    Translate the shared team-level fire_payload into gemini's OWN declared flat
    input keys. Lives HERE (the M2 runner), never inside the frozen doc -- see
    docs/OPEN_ITEMS.md item 2. away_starter_siera/home_starter_siera are a
    documented substitution: gemini's manifest declared SIERA, the contract only
    carries fip -- flagged, not a silent swap.
    """
    ta, tb, park = fire_payload["team_a"], fire_payload["team_b"], fire_payload["park"]
    return {
        "game_id":            game_id,
        "away_lineup_wrc":    ta["offense"]["wrc_plus"],
        "home_lineup_wrc":    tb["offense"]["wrc_plus"],
        "away_starter_siera": ta["starter"]["fip"],   # SIERA<-fip substitution, documented
        "home_starter_siera": tb["starter"]["fip"],
        "park_factor":        park["park_factor_runs"],
        "away_bp_fatigue_ip": ta["bullpen"].get("bullpen_ip_last_3d", 0.0),
        "home_bp_fatigue_ip": tb["bullpen"].get("bullpen_ip_last_3d", 0.0),
    }


# qwen already matches the shared team_a/team_b/park/weather shape -- no adapter.
M2_OPTION_B_ADAPTERS = {
    "qwen":   lambda payload, game_id: payload,
    "gemini": _gemini_input_adapter,
}


def _extract_code_after_execution_declaration(doc_text: str) -> str:
    """
    Method 2 docs use inconsistent heading conventions for their code fence
    ("SECTION 8 -- EXECUTION DECLARATION" for qwen, "## 8. Execution
    Declaration" for gemini) -- unlike Method 1's uniform "SECTION 8", so this
    anchors on the phrase both share instead. Reuses FENCE_RE (author_method2.py)
    for the actual fence match -- not a new parser, just a different anchor.
    """
    m = re.search(r"Execution Declaration", doc_text, re.IGNORECASE)
    if not m:
        raise ValueError("no 'Execution Declaration' heading found in Method 2 doc")
    tail = doc_text[m.start():]
    for lang, body in FENCE_RE.findall(tail):
        if lang.lower() == "python":
            return body.strip()
    raise ValueError("no ```python fence found after Execution Declaration heading")


# Option B call convention differs per doc (qwen: bare function; gemini: class
# instantiate-then-method) -- looked up explicitly, never guessed.
def _call_qwen_m2(ns: dict, payload: dict) -> dict:
    return ns["generate_scenarios"](payload)


def _call_gemini_m2(ns: dict, payload: dict) -> dict:
    engine = ns["MLBPredictionEngineM2"]()
    return engine.run_prediction(payload)


M2_OPTION_B_CALLERS = {"qwen": _call_qwen_m2, "gemini": _call_gemini_m2}


def load_method2_local_fn(model: str, scratch_dir: Path):
    """
    Extract + exec one Option B model's Method 2 doc, same isolation pattern as
    run_method1_local.load_method1_fn (unique temp filename, never
    sys.modules-registered, deleted after exec). Returns the doc's exec'd
    namespace (dict) so the caller can invoke via M2_OPTION_B_CALLERS, or None
    on any failure (caller logs and continues -- never crashes the cluster).
    """
    doc_path = (PROJECT_ROOT / "docs" / "methods" / "method2"
                / f"method2_predictor_{model}_v1.md")
    if not doc_path.exists():
        print(f"  [M2 SKIP]  {model} -- no Method 2 predictor doc")
        return None
    try:
        code = _extract_code_after_execution_declaration(
            doc_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"  [M2 WARN]  {model} -- fence extraction failed: {exc}")
        return None

    tmp_path = scratch_dir / f"_m2_{model}_{uuid.uuid4().hex[:8]}.py"
    try:
        tmp_path.write_text(code, encoding="utf-8")
        ns: dict = {}
        exec(compile(code, str(tmp_path), "exec"), ns)
        return ns
    except Exception as exc:
        print(f"  [M2 WARN]  {model} -- exec failed: {exc}")
        return None
    finally:
        tmp_path.unlink(missing_ok=True)


def _dispatch_m2_option_a(model: str, prompt_result: dict) -> str:
    """
    THE ONLY piece of Method 2 that ever runs inside a worker thread (see
    fire_cluster's concurrent Option A dispatch, below). Just the blocking
    HTTP call -- no file I/O, no ledger, no Layer B, nothing that touches
    shared/on-disk state. Returns raw_text, or lets its exception propagate
    to the caller's Future (future.result() re-raises it on the main thread).

    Threads are correct here (not multiprocessing) because dispatch_model()
    is I/O-bound: it blocks on a slow HTTP call, not CPU work.
    """
    return dispatch_model(model, prompt_result["system"], prompt_result["user"])


def _m2_get_raw_and_obj(game: dict, model: str, date: str,
                        prompt_result: dict, m2_scratch: Path,
                        mock_api: bool) -> tuple[str, dict]:
    """
    Produce (raw_text, obj) for one game x model -- Option B via local exec,
    Option A via mock or (serial-path only) a direct, blocking API dispatch.
    No Layer B, no file writes, no ledger -- see _m2_finish for that.

    Only called directly by run_m2 (the serial path: Option B, glm/unsupported,
    mock Option A, or a prompt-failed Option A that must fail immediately).
    A REAL Option A dispatch from fire_cluster's concurrent path instead calls
    _dispatch_m2_option_a() in a worker thread and reaches this function's
    obj = extract_scenario_json(raw_text) step separately, on the main thread,
    once the future resolves -- see fire_cluster.
    """
    gid = game["game_id"]

    if model in M2_OPTION_B_MODELS:
        ns = load_method2_local_fn(model, m2_scratch)
        if ns is None:
            raise RuntimeError(f"no Method 2 Option B code loaded for '{model}'")
        payload = build_fire_payload(game, date)          # same team-level translator as M1
        adapted = M2_OPTION_B_ADAPTERS[model](payload, gid)
        obj = M2_OPTION_B_CALLERS[model](ns, adapted)
        raw_text = "LOCAL_EXEC\n" + json.dumps(obj, indent=2, ensure_ascii=False)
    elif model in M2_OPTION_A_MODELS:
        if mock_api:
            raw_text = _mock_m2_response(gid)
        else:
            raw_text = _dispatch_m2_option_a(model, prompt_result)
        obj = extract_scenario_json(raw_text)
    else:
        # Not in EITHER set -- e.g. glm (no api_model_settings.json entry, no
        # Method 2 doc). Must fail explicitly here, not silently fall into the
        # API/mock branch above just because it isn't Option B.
        raise RuntimeError(
            f"'{model}' is not in the Method 2 roster (neither Option A nor "
            f"Option B) -- no API entry and/or no predictor doc"
        )
    return raw_text, obj


def _m2_finish(game: dict, model: str, sport: str, date: str,
              raw_text: str, obj: dict, mock_api: bool) -> None:
    """
    Everything after raw_text/obj already exist: Layer B (validate_contract ->
    layer_b_math -> build_pick) and the two file writes. MAIN THREAD ONLY --
    _fired.json/ledger and these per-game files are not written to be
    thread-safe, so nothing in this function may run inside a worker thread.

    Writes (UTF-8, atomic):
        daily/{sport}/{date}/{game_id}/{model}_m2_raw.txt
        daily/{sport}/{date}/{game_id}/{model}_m2_pick.json

    Raises on failure -- caller wraps this in its own try/except.
    """
    gid = game["game_id"]

    scenarios, warnings = validate_contract(obj, gid)
    for w in warnings:
        print(f"  [M2 WARN] {model} {gid} -- {w}")
    math_out = layer_b_math(scenarios)
    odds = read_best_odds(game)
    pick = build_pick(game, model, scenarios, obj["dispersion_verdict"], math_out, odds)
    # --- STOP here. apply_method2() is intentionally never called (independence). ---

    out_dir = PROJECT_ROOT / "daily" / sport / date / gid
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{model}_m2_raw.txt").write_text(raw_text, encoding="utf-8")
    save_json(out_dir / f"{model}_m2_pick.json", pick)

    exec_kind = "LOCAL" if model in M2_OPTION_B_MODELS else ("MOCK" if mock_api else "API")
    print(f"  [M2 OK {exec_kind:5s}] {model} {gid} -- model_p={pick['model_p']:.4f} "
          f"mean_total={pick['mean_total']:.3f} ml_units={pick['ml_units']}")


def run_m2(game: dict, model: str, sport: str, date: str,
          prompt_result: dict, m2_scratch: Path, mock_api: bool) -> None:
    """
    SERIAL Method 2 path for one game x model -- Option B local exec, mock
    Option A, glm/unsupported (fails inside _m2_get_raw_and_obj), or a
    prompt-failed Option A (caller raises before ever reaching this function).
    Just _m2_get_raw_and_obj() -> _m2_finish() back to back, single-threaded.

    A REAL (non-mock) Option A dispatch does NOT go through this function from
    fire_cluster's concurrent path -- see _dispatch_m2_option_a() (threaded)
    and _m2_finish() (main-thread continuation), called separately there so
    only the blocking HTTP call itself runs off the main thread.

    prompt_result is the dict build_prompt() already returned for this game x
    model in the caller (fire_cluster) -- reused so the (system, user) prompt
    is assembled exactly once, not rebuilt here.

    Raises on failure -- caller wraps this in its own try/except.
    """
    raw_text, obj = _m2_get_raw_and_obj(game, model, date, prompt_result, m2_scratch, mock_api)
    _m2_finish(game, model, sport, date, raw_text, obj, mock_api)


def _mock_m2_response(game_id: str) -> str:
    """
    Canned, valid SCHEMA_CONTRACT response for money-safe dry runs -- no API
    call, no cost. Weights sum to 1.0, no ties, sequential scenario_id,
    total_runs consistent. Used only when mock_api=True (never in a real fire).
    """
    scenarios = [
        {"scenario_id": 1, "title": "Mock Median Game", "weight": 0.40,
         "team_a_runs": 4.50, "team_b_runs": 3.80, "total_runs": 8.30, "winner_flag_team_a": 1},
        {"scenario_id": 2, "title": "Mock Pitchers Duel", "weight": 0.30,
         "team_a_runs": 2.80, "team_b_runs": 3.20, "total_runs": 6.00, "winner_flag_team_a": 0},
        {"scenario_id": 3, "title": "Mock Blowout Path", "weight": 0.30,
         "team_a_runs": 6.10, "team_b_runs": 2.40, "total_runs": 8.50, "winner_flag_team_a": 1},
    ]
    obj = {"game_id": game_id, "dispersion_verdict": "OK", "scenarios": scenarios}
    return "```json\n" + json.dumps(obj, indent=2) + "\n```"


# ---------------------------------------------------------------------------
# Consensus (layer 3) -- fed by the two Layer B pick dicts M1/M2 just wrote
# ---------------------------------------------------------------------------

def run_consensus(game: dict, model: str, sport: str, date: str) -> None:
    """
    Read {model}_m1_pick.json and {model}_m2_pick.json (just written by
    run_m1_local / run_m2 above) and feed them into
    consensus.build_consensus_record(). If either is missing (e.g. glm's M2
    failed, or M1 itself failed), pass {} for that side -- build_consensus_record
    and its consensus_ml/consensus_totals helpers already treat a missing
    model_p/mean_total/side as "cannot compare" and log both legs as a PASS
    with an explicit reason (see consensus.py); this never needs special-casing
    here and never raises just because a leg is absent.

    Neither predictor sees the other's raw output through this step -- only
    their already-finished Layer B pick dicts are compared, read-only.

    Writes: daily/{sport}/{date}/{game_id}/{model}_consensus.json
    Raises only on a genuine consensus-module failure -- caller wraps this in
    its own try/except.
    """
    gid = game["game_id"]
    out_dir = PROJECT_ROOT / "daily" / sport / date / gid

    m1_path = out_dir / f"{model}_m1_pick.json"
    m2_path = out_dir / f"{model}_m2_pick.json"
    pick1 = json.loads(m1_path.read_text(encoding="utf-8")) if m1_path.exists() else {}
    pick2 = json.loads(m2_path.read_text(encoding="utf-8")) if m2_path.exists() else {}

    if not pick1 and not pick2:
        print(f"  [CONSENSUS SKIP] {model} {gid} -- neither M1 nor M2 pick available")

    record = build_consensus_record(gid, pick1, pick2)
    out_dir.mkdir(parents=True, exist_ok=True)
    save_json(out_dir / f"{model}_consensus.json", record)

    print(f"  [CONSENSUS OK] {model} {gid} -- "
          f"ML agree={record['ml']['agree']} final={record['ml']['final_unit']} | "
          f"TOTALS agree={record['totals']['agree']} final={record['totals']['final_unit']}")


# ---------------------------------------------------------------------------
# Unified ledger -- daily/{sport}/{date}/_processed.json
#
# Retires _processed_m1.json (run_method1_local.py's own fixture-CLI ledger --
# a different, still-valid standalone use case, untouched by this file) and the
# old run_picks.py poll-loop ledger SHAPE ({"processed":[...], "failed":[...]}).
# NOTE: this integrated watcher and a manually-started run_picks.py poll loop
# must not be run concurrently against the same sport/date -- they would both
# write daily/{sport}/{date}/_processed.json with incompatible shapes. Logged
# in docs/OPEN_ITEMS.md; run_picks.py itself is not modified here.
#
# Schema: {"game_id:model": {"m1": "ok"|"failed", "m2": "ok"|"failed",
#                            "consensus": "ok"|"failed"}}
# A game x model is "done" only once all three stages have a status (success
# OR legible failure both count as resolved -- resume never recomputes either).
# ---------------------------------------------------------------------------

LEDGER_STAGES = ("m1", "m2", "consensus")


def load_ledger(path: Path) -> dict:
    """Load the unified ledger. Corrupt/missing file -> start fresh, never crash."""
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def ledger_key(game_id: str, model: str) -> str:
    return f"{game_id}:{model}"


def stage_status(ledger: dict, game_id: str, model: str, stage: str):
    """Return 'ok' | 'failed' | None (None = not yet resolved)."""
    return ledger.get(ledger_key(game_id, model), {}).get(stage)


def mark_stage(path: Path, ledger: dict, game_id: str, model: str,
              stage: str, status: str) -> None:
    """Record one stage's resolution and persist the ledger atomically."""
    key = ledger.setdefault(ledger_key(game_id, model), {})
    key[stage] = status
    save_json(path, ledger)


def game_model_done(ledger: dict, game_id: str, model: str) -> bool:
    """True only once ALL THREE stages are resolved (success or failure)."""
    entry = ledger.get(ledger_key(game_id, model), {})
    return all(s in entry for s in LEDGER_STAGES)


def fire_cluster(cluster: list, sport: str, date: str,
                 fired_path: Path, fired_doc: dict,
                 dry_run: bool, ckey: str, ft_et: str,
                 ledger_path: Path, ledger: dict,
                 mock_api: bool = False) -> None:
    """
    For every game in the (already game-level-deduped) cluster x every model,
    THREE independently ledgered stages (m1, m2, consensus):
      1. Call build_prompt() -- assembles and writes the Method 2 prompt file
         (not itself a ledgered stage -- a prerequisite input to the m2 stage)
      2. m1: Method 1 locally (build_fire_payload -> Section 8 fn -> Layer B ->
         record table + pick) -- independent of step 1/3
      3. m2: Option A models dispatch the live API (or a canned mock response
         if mock_api=True); Option B models exec their own code locally via an
         input adapter. Independent of step 2, same Layer B path, never
         apply_method2.
      4. consensus: read the m1/m2 pick dicts just written, feed both into
         consensus.build_consensus_record(), record the result. A missing leg
         (e.g. glm's m2) is handled by the consensus module itself -- see
         run_consensus().
      5. Mark each game as fired in _fired.json (separate from the ledger --
         _fired.json is cluster/game-level dedup for the watcher's own trigger
         logic; the ledger below is per-stage per-game-model resolution)

    Each of the three stages is gated on the unified ledger: if already
    resolved (success OR legible failure) for this game x model, it is SKIPPED,
    not recomputed -- this is what makes a mid-slate crash/restart safe.

    ckey/ft_et are passed by the caller from the FULL cluster, so the dedup
    key stays stable even when this is a filtered subset of late-confirming
    games joining an already-fired cluster.

    On error per game/model/stage: log, mark that stage 'failed' in the
    ledger, and continue -- never halt the cluster.
    """
    now_et     = datetime.now(ET).strftime("%Y-%m-%dT%H:%M:%S ET")
    matchups   = ", ".join(
        f"{g['away']['abbr']}@{g['home']['abbr']}" for g in cluster
    )

    print(f"\n[CLUSTER] {ckey} -- {len(cluster)} game(s): {matchups}")
    print(f"  Fire time: {ft_et}  |  Triggered at: {now_et}")

    # Read roster fresh from disk -- so a model added/removed takes effect immediately
    try:
        roster = sorted(load_model_roster())
    except Exception as e:
        print(f"  [ERROR] Could not load model roster: {e}")
        return

    print(f"  Models: {roster}\n")

    # Method 1 loads a fresh temp module per model per call (see
    # run_method1_local.load_method1_fn) -- one scratch dir shared across this
    # whole watcher process, unique filenames per call, never sys.modules-
    # registered, so no cross-model/cross-game leakage across the cluster loop.
    m1_scratch = PROJECT_ROOT / "scripts" / "_m1_scratch"
    m1_scratch.mkdir(parents=True, exist_ok=True)
    m2_scratch = PROJECT_ROOT / "scripts" / "_m2_scratch"
    m2_scratch.mkdir(parents=True, exist_ok=True)

    game_ids_fired = []

    # Pending REAL Option A dispatches for this whole cluster (across every
    # game in it) -- (future -> (game, model, tag)). Populated during the Pass
    # 1 loop below, drained in Pass 2 after the loop. Never populated at all
    # when mock_api=True (mock responses stay on the fully serial run_m2 path,
    # same as today -- no real network call to parallelize, no point wrapping
    # it in a Future).
    pending_m2: dict = {}

    # Pre-scan (ledger-only, cheap) so the pool is sized to what this cluster
    # will actually submit -- never more than M2_MAX_CONCURRENCY, never idle
    # workers for a small cluster. A prompt that later fails for one of these
    # pairs just means that one slot finishes instantly (falls back to the
    # immediate-failure path inside the Pass 1 loop, never reaches the pool) --
    # a harmless slight over-count, not an under-count.
    n_option_a_pending = 0
    if not dry_run and not mock_api:
        for game in cluster:
            gid = game["game_id"]
            for model in roster:
                if (model in M2_OPTION_A_MODELS
                        and not game_model_done(ledger, gid, model)
                        and stage_status(ledger, gid, model, "m2") is None):
                    n_option_a_pending += 1
    pool_size = min(M2_MAX_CONCURRENCY, n_option_a_pending) if n_option_a_pending else 0
    executor = ThreadPoolExecutor(max_workers=pool_size) if pool_size else None

    # Pass 1: build_prompt + m1 (serial, per game x model, unchanged order).
    # m2: Option B/glm/mock/prompt-failed run serially + consensus immediately
    # (unchanged); a REAL Option A dispatch is submitted to the shared pool
    # instead, and its consensus is deferred to Pass 2 below.
    for game in cluster:
        gid     = game["game_id"]
        away    = game["away"]["abbr"]
        home    = game["home"]["abbr"]
        matchup = f"{away}@{home}"

        for model in roster:
            tag = f"[FIRE] {date} cluster={ckey} game={gid} model={model}"

            if dry_run:
                # Dry-run: log what would fire without actually doing either step
                print(f"  [DRY-RUN] {tag} -> would call build_prompt() + run_m1_local() + run_m2() + consensus")
                continue

            if game_model_done(ledger, gid, model):
                print(f"  [SKIP]     {tag} -- all stages already resolved "
                      f"({ledger.get(ledger_key(gid, model))})")
                continue

            # --- Method 2 prompt (independent of Method 1 below) -----------
            # Not itself a ledgered stage -- a prerequisite input to m2 below.
            # result stays None if build_prompt() raises -- Option A M2 dispatch
            # below checks for that explicitly rather than crashing on a missing
            # key. Option B models don't need a prompt at all.
            result = None
            try:
                result = build_prompt(
                    game_id    = gid,
                    model      = model,
                    sport      = sport,
                    slate_date = date,
                )
                audit = f"daily/{sport}/{date}/{gid}/{model}_prompt.txt"
                print(f"  {tag} -> prompt ready ({audit})")

            except Exception as e:
                # Log full traceback so the error is diagnosable, then continue
                print(f"  [ERROR] {tag}")
                print(f"    {e}")
                traceback.print_exc()

            # --- m1: Method 1 local (independent of m2 below) ---------------
            if stage_status(ledger, gid, model, "m1") is not None:
                print(f"  [SKIP]     m1 {model} {gid} -- already resolved "
                      f"({stage_status(ledger, gid, model, 'm1')})")
            else:
                try:
                    run_m1_local(game, model, sport, date, m1_scratch)
                    mark_stage(ledger_path, ledger, gid, model, "m1", "ok")
                except Exception as e:
                    print(f"  [M1 ERROR] {tag}")
                    print(f"    {e}")
                    traceback.print_exc()
                    mark_stage(ledger_path, ledger, gid, model, "m1", "failed")

            # --- m2: Method 2 execution (independent of m1 above) -----------
            # A REAL (non-mock) Option A dispatch with a valid prompt is
            # submitted to the shared pool and its consensus deferred to Pass
            # 2 below -- everything else (Option B, glm/unsupported, mock
            # Option A, or a prompt-failed Option A) runs the existing serial
            # m2 + consensus inline, unchanged.
            defer_to_pool = (
                executor is not None
                and model in M2_OPTION_A_MODELS
                and result is not None
                and stage_status(ledger, gid, model, "m2") is None
            )

            if defer_to_pool:
                future = executor.submit(_dispatch_m2_option_a, model, result)
                pending_m2[future] = (game, model, tag)
                continue   # consensus for this pair runs in Pass 2, not here

            if stage_status(ledger, gid, model, "m2") is not None:
                print(f"  [SKIP]     m2 {model} {gid} -- already resolved "
                      f"({stage_status(ledger, gid, model, 'm2')})")
            else:
                try:
                    if model in M2_OPTION_A_MODELS and result is None:
                        raise RuntimeError(
                            "no prompt available (build_prompt() failed above) -- "
                            "cannot fire Option A API dispatch without it"
                        )
                    run_m2(game, model, sport, date, result, m2_scratch, mock_api)
                    mark_stage(ledger_path, ledger, gid, model, "m2", "ok")
                except Exception as e:
                    print(f"  [M2 ERROR] {tag}")
                    print(f"    {e}")
                    traceback.print_exc()
                    mark_stage(ledger_path, ledger, gid, model, "m2", "failed")

            # --- consensus: reads m1/m2 pick dicts, never blocks on either --
            if stage_status(ledger, gid, model, "consensus") is not None:
                print(f"  [SKIP]     consensus {model} {gid} -- already resolved "
                      f"({stage_status(ledger, gid, model, 'consensus')})")
            else:
                try:
                    run_consensus(game, model, sport, date)
                    mark_stage(ledger_path, ledger, gid, model, "consensus", "ok")
                except Exception as e:
                    print(f"  [CONSENSUS ERROR] {tag}")
                    print(f"    {e}")
                    traceback.print_exc()
                    mark_stage(ledger_path, ledger, gid, model, "consensus", "failed")

        game_ids_fired.append(gid)

    # Pass 2: drain the shared pool as each Option A dispatch completes, main
    # thread only. Each future is processed inside its own try/except so one
    # model's exception can never affect another's -- same fault-isolation
    # discipline as the serial m2/consensus blocks in Pass 1. Order here is
    # completion order, not submission order -- fine, since every pair's m1
    # already finished in Pass 1 and nothing here depends on cross-pair order.
    if executor is not None:
        for future in as_completed(pending_m2):
            game, model, tag = pending_m2[future]
            gid = game["game_id"]

            try:
                raw_text = future.result()          # re-raises the worker's exception, if any
                obj = extract_scenario_json(raw_text)
                _m2_finish(game, model, sport, date, raw_text, obj, mock_api)
                mark_stage(ledger_path, ledger, gid, model, "m2", "ok")
            except Exception as e:
                print(f"  [M2 ERROR] {tag}")
                print(f"    {e}")
                traceback.print_exc()
                mark_stage(ledger_path, ledger, gid, model, "m2", "failed")

            try:
                run_consensus(game, model, sport, date)
                mark_stage(ledger_path, ledger, gid, model, "consensus", "ok")
            except Exception as e:
                print(f"  [CONSENSUS ERROR] {tag}")
                print(f"    {e}")
                traceback.print_exc()
                mark_stage(ledger_path, ledger, gid, model, "consensus", "failed")
        executor.shutdown(wait=True)

    # Mark the whole cluster as fired (even in dry-run, so re-runs are idempotent)
    if not dry_run:
        mark_cluster_fired(fired_path, fired_doc, ckey, game_ids_fired)
        print(f"  [FIRED] cluster={ckey} -- {len(game_ids_fired)} game(s) marked in _fired.json")
    else:
        print(f"  [DRY-RUN] cluster={ckey} -- would mark {len(game_ids_fired)} game(s) fired")


# ---------------------------------------------------------------------------
# games.json helpers
# ---------------------------------------------------------------------------

def load_games(games_path: Path) -> list:
    """Load games.json. Returns empty list if file missing (watcher keeps polling)."""
    if not games_path.exists():
        return []
    try:
        return json.loads(games_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"  [WARN] Could not parse games.json: {e}")
        return []


def update_lineups_in_games(games: list, confirmed_by_pk: dict,
                             now_utc: str, season: str) -> bool:
    """
    For each game in the list whose mlb_game_pk appears in confirmed_by_pk,
    write the confirmed lineup data into context.lineups (same shape as
    fetch_lineups.py writes, so build_prompt.py reads it correctly).

    Returns True if any game was newly confirmed (so caller knows to save).
    """
    changed = False
    for game in games:
        pk  = game.get("mlb_game_pk")
        raw = confirmed_by_pk.get(pk) if pk else None
        if not raw:
            continue

        ctx = game.get("context") or {}
        lu  = ctx.get("lineups") or {}

        # Skip if both sides already marked confirmed (idempotent)
        if (lu.get("away", {}).get("status") == "confirmed"
                and lu.get("home", {}).get("status") == "confirmed"):
            continue

        away_order = parse_batting_order(raw.get("awayPlayers") or [])
        home_order = parse_batting_order(raw.get("homePlayers") or [])

        ctx["lineups"] = {
            "away": {
                "status":      "confirmed",
                "order":       away_order,
                "il_absences": lu.get("away", {}).get("il_absences", []),
            },
            "home": {
                "status":      "confirmed",
                "order":       home_order,
                "il_absences": lu.get("home", {}).get("il_absences", []),
            },
            "fetched_at": now_utc,
        }
        game["context"] = ctx
        changed = True

    return changed


def confirmed_games(games: list) -> list:
    """
    Return only games where both lineups are confirmed.
    These are the candidates for cluster grouping.
    """
    out = []
    for game in games:
        lu = (game.get("context") or {}).get("lineups") or {}
        if (lu.get("away", {}).get("status") == "confirmed"
                and lu.get("home", {}).get("status") == "confirmed"):
            out.append(game)
    return out


def all_first_pitches_passed(games: list) -> bool:
    """
    True if every game on the slate has a first-pitch time that is now in the past.
    Used as an exit condition -- once all games have started, no new confirmations
    can arrive that we would need to act on.
    """
    now = datetime.now(timezone.utc)
    for game in games:
        try:
            dt = datetime.fromisoformat(game["commence_et"])
            if now < dt:
                return False  # at least one game hasn't started yet
        except Exception:
            pass
    return True


# ---------------------------------------------------------------------------
# Main watcher loop
# ---------------------------------------------------------------------------

def run_watcher(sport: str, date: str, poll_secs: int, dry_run: bool,
                mock_api: bool = False) -> None:
    """
    Main loop:
      1. Load games.json (warn if missing; keep polling -- fetch scripts may be running)
      2. Poll MLB API for newly confirmed lineups; update games.json
      3. Group confirmed games into clusters
      4. Fire any clusters whose T-60 has passed and haven't fired yet
      5. Exit when all games on the slate have started (no further action possible)
    """
    # -- Path setup -----------------------------------------------------------
    daily_dir   = PROJECT_ROOT / "daily" / sport / date
    data_dir    = PROJECT_ROOT / "data"  / sport / date
    games_path  = data_dir  / "games.json"
    fired_path  = daily_dir / "_fired.json"
    ledger_path = daily_dir / "_processed.json"   # unified m1/m2/consensus ledger
    closing_path = daily_dir / "_closing_captured.json"   # closing-odds capture ledger

    daily_dir.mkdir(parents=True, exist_ok=True)

    # -- Banner ---------------------------------------------------------------
    mode_tag = "  *** DRY-RUN MODE -- no prompts will be written ***" if dry_run else ""
    print(f"\n{'='*60}")
    print(f"  LINEUP WATCHER  {sport.upper()}  {date}")
    print(f"  Poll: {poll_secs}s  |  Cluster: {CLUSTER_WINDOW_MINS}min  |  Fire: T-{FIRE_BEFORE_MINS}min")
    if mode_tag:
        print(mode_tag)
    print(f"{'='*60}\n")

    # -- Load prior fired state + unified ledger (both survive crash/restart) --
    fired_doc = load_fired(fired_path)
    ledger    = load_ledger(ledger_path)
    closing_doc = load_closing_ledger(closing_path)
    n_resolved = sum(1 for v in ledger.values() if all(s in v for s in LEDGER_STAGES))
    print(f"[STARTUP] Fired clusters already logged: {fired_doc['fired_clusters']}")
    print(f"[STARTUP] Fired games already logged:    {len(fired_doc['fired_games'])}")
    print(f"[STARTUP] Ledger entries: {len(ledger)}  fully resolved: {n_resolved}")
    print(f"[STARTUP] Closing odds already captured: {len(closing_doc['captured_games'])}  "
          f"unavailable: {len(closing_doc['unavailable_games'])}\n")

    tick = 0

    while True:
        tick  += 1
        now_utc_dt = datetime.now(timezone.utc)
        now_utc_s  = now_utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        now_et_s   = now_utc_dt.astimezone(ET).strftime("%H:%M ET")

        # ── Load current games.json ──────────────────────────────────────────
        games = load_games(games_path)
        if not games:
            print(f"[POLL] {now_et_s} -- games.json missing or empty at {games_path}")
            print(f"         Run fetch scripts first. Retrying in {poll_secs}s...")
            time.sleep(poll_secs)
            continue

        # ── Poll MLB API for newly confirmed lineups ─────────────────────────
        confirmed_by_pk = fetch_confirmed_lineups(date)
        n_api_confirmed = len(confirmed_by_pk)

        # Update games.json with any newly confirmed lineups
        changed = update_lineups_in_games(games, confirmed_by_pk, now_utc_s, date[:4])
        if changed:
            save_json(games_path, games)

        # Count confirmed vs pending for poll log
        conf_games    = confirmed_games(games)
        n_confirmed   = len(conf_games)
        n_pending     = len(games) - n_confirmed
        print(f"[POLL] {now_et_s} -- {n_confirmed} confirmed, {n_pending} pending "
              f"(MLB API: {n_api_confirmed} with lineups posted)")

        # ── Cluster fire pass ────────────────────────────────────────────────
        clusters = cluster_games(conf_games)

        for cluster in clusters:
            # Stable key + fire time computed from the FULL cluster, so a late
            # game joining an already-fired cluster keeps the original key.
            ckey  = cluster_key(cluster)
            ft    = fire_time(cluster)
            ft_et = ft.astimezone(ET).strftime("%H:%M ET")

            # Game-level dedup: only act on games whose prompts have not been
            # built yet. This is what makes the late-fire path correct -- we
            # filter by game_id, never skip the whole cluster by its key.
            unfired = [
                g for g in cluster
                if g["game_id"] not in fired_doc["fired_games"]
            ]
            if not unfired:
                continue   # every game in this cluster already fired

            if now_utc_dt < ft:
                # Not yet time to fire -- log how long until fire
                wait_secs = int((ft - now_utc_dt).total_seconds())
                matchups  = ", ".join(
                    f"{g['away']['abbr']}@{g['home']['abbr']}" for g in unfired
                )
                print(f"  [CLUSTER] {ckey} ({matchups}) -- fires at {ft_et} "
                      f"(in {wait_secs}s)")
                continue

            # T-60 has passed. Two distinct late-fire conditions, both logged:
            # (a) this cluster key already fired -> these are late-confirming
            #     games joining it; fire them now rather than dropping silently.
            if ckey in fired_doc["fired_clusters"]:
                late_matchups = ", ".join(
                    f"{g['away']['abbr']}@{g['home']['abbr']}" for g in unfired
                )
                print(f"  [LATE-FIRE] cluster={ckey} -- {len(unfired)} game(s) "
                      f"confirmed after cluster fired ({late_matchups}). Firing now.")

            # (b) first pitch already passed for the earliest unfired game.
            earliest_fp = min(parse_game_dt(g) for g in unfired)
            if now_utc_dt > earliest_fp:
                late_secs = int((now_utc_dt - earliest_fp).total_seconds())
                print(f"  [LATE-FIRE] cluster={ckey} -- earliest first pitch "
                      f"was {late_secs}s ago. Firing now with available data.")

            # Wrapped per the seam-3 hardening note: fire_cluster() now does
            # substantially more work per cluster (M1 exec, M2 dispatch/exec,
            # multi-file recording) than the original prompt-only version, so
            # an unexpected exception here must not end the whole watcher --
            # one cluster's failure must never sink the rest of the slate.
            try:
                fire_cluster(
                    cluster     = unfired,
                    sport       = sport,
                    date        = date,
                    fired_path  = fired_path,
                    fired_doc   = fired_doc,
                    dry_run     = dry_run,
                    ckey        = ckey,
                    ft_et       = ft_et,
                    ledger_path = ledger_path,
                    ledger      = ledger,
                    mock_api    = mock_api,
                )
            except Exception as e:
                print(f"  [CLUSTER ERROR] cluster={ckey} -- unexpected failure: {e}")
                traceback.print_exc()
                print(f"  [CLUSTER ERROR] cluster={ckey} -- continuing to next cluster/tick")

        # ── Closing-odds capture pass ────────────────────────────────────────
        # Independent of clustering/confirmation -- fires per-game once its
        # capture window opens (T-minus CLOSING_CAPTURE_MINS_BEFORE), whether
        # or not that game's lineups ever confirmed. One API call covers the
        # whole day's board, so it's only made when at least one game is due
        # and uncaptured -- never once per due game (TheOddsAPI credits are
        # metered per call, not per game returned). The window is BOUNDED at
        # T-plus-CLOSING_CAPTURE_GRACE_MINS -- a game still uncaptured once
        # its window closes is marked unavailable and never retried again
        # (retrying after first pitch can't yield a valid closing line anyway,
        # and an unbounded retry would burn one API call per tick forever for
        # a game that never appears on the board).
        unresolved = [
            g for g in games
            if g["game_id"] not in closing_doc["captured_games"]
            and g["game_id"] not in closing_doc["unavailable_games"]
        ]
        due_now = [
            g for g in unresolved
            if parse_game_dt(g) - timedelta(minutes=CLOSING_CAPTURE_MINS_BEFORE)
               <= now_utc_dt
               <= parse_game_dt(g) + timedelta(minutes=CLOSING_CAPTURE_GRACE_MINS)
        ]
        expired = [
            g for g in unresolved
            if now_utc_dt > parse_game_dt(g) + timedelta(minutes=CLOSING_CAPTURE_GRACE_MINS)
        ]

        if due_now:
            matchups = ", ".join(
                f"{g['away']['abbr']}@{g['home']['abbr']}" for g in due_now
            )
            print(f"  [CLOSING] {len(due_now)} game(s) due for capture: {matchups}")
            try:
                written_ids = fetch_closing_odds(sport=sport, date=date)
                mark_closing_captured(closing_path, closing_doc, written_ids)
                still_missing = [g["game_id"] for g in due_now
                                  if g["game_id"] not in written_ids]
                if still_missing:
                    print(f"  [CLOSING] {len(still_missing)} due game(s) not on the live "
                          f"board this call -- will retry until window closes "
                          f"(T+{CLOSING_CAPTURE_GRACE_MINS}min): {still_missing}")
            except Exception as e:
                print(f"  [CLOSING ERROR] capture call failed -- {e}")
                print(f"  [CLOSING ERROR] will retry next tick (if still in window), "
                      f"watcher continues")

        if expired:
            expired_ids = [g["game_id"] for g in expired]
            matchups = ", ".join(
                f"{g['away']['abbr']}@{g['home']['abbr']}" for g in expired
            )
            print(f"  [CLOSING] {len(expired)} game(s) window closed uncaptured -- "
                  f"marking unavailable (CLV will report unavailable, never fabricated): "
                  f"{matchups}")
            mark_closing_unavailable(closing_path, closing_doc, expired_ids)

        # ── Exit condition ───────────────────────────────────────────────────
        # Exit when all games have started -- no further lineup confirmations
        # can change anything we need to act on -- AND every confirmed game x
        # model pair has all three ledger stages resolved (success or legible
        # failure). "Fired" alone (cluster-attempted) is not enough -- a crash
        # mid-cluster can leave a game fired-attempted but stages unresolved;
        # the ledger is the real "every model x game pair is resolved" signal.
        if all_first_pitches_passed(games):
            try:
                roster_for_exit = sorted(load_model_roster())
            except Exception:
                roster_for_exit = []

            unresolved = [
                (g["game_id"], model)
                for g in confirmed_games(games)
                for model in roster_for_exit
                if not game_model_done(ledger, g["game_id"], model)
            ]

            if not unresolved:
                print(f"\n{'='*60}")
                print(f"  WATCHER COMPLETE  {sport.upper()}  {date}")
                print(f"  All first pitches passed. Every game x model pair resolved.")
                print(f"  Fired clusters : {fired_doc['fired_clusters']}")
                print(f"  Fired games    : {len(fired_doc['fired_games'])}")
                print(f"  Ledger entries : {len(ledger)}")
                print(f"{'='*60}\n")
                return
            else:
                # Some games confirmed but a stage didn't resolve -- shouldn't
                # happen once fire_cluster() has run, but keep polling briefly
                # rather than exit with unresolved game x model pairs.
                print(f"  [WARN] All pitches passed but {len(unresolved)} game x model "
                      f"pair(s) unresolved: {unresolved[:5]}"
                      f"{' ...' if len(unresolved) > 5 else ''}  One more tick...")

        # ── Sleep until next poll ────────────────────────────────────────────
        print(f"  Sleeping {poll_secs}s...", end="\r", flush=True)
        time.sleep(poll_secs)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="JIT lineup watcher -- polls MLB API, fires build_prompt at T-60"
    )
    parser.add_argument(
        "--date", required=True,
        help="Slate date YYYY-MM-DD (US Eastern). Required.",
    )
    parser.add_argument(
        "--sport", default="mlb",
        help="Sport code (default: mlb)",
    )
    parser.add_argument(
        "--poll-interval", dest="poll_interval", type=int, default=60,
        help="Seconds between MLB API polls (default: 60)",
    )
    parser.add_argument(
        "--dry-run", dest="dry_run", action="store_true",
        help="Assemble prompts but do not call any model API. Logs what would fire.",
    )
    parser.add_argument(
        "--mock-m2-api", dest="mock_api", action="store_true",
        help="Money-safe: Option A Method 2 models get a canned valid SCHEMA_CONTRACT "
             "response instead of a real API call. Option B models (qwen, gemini) still "
             "run their real local code (no API either way). Method 1 is always local.",
    )
    args = parser.parse_args()

    try:
        run_watcher(
            sport      = args.sport,
            date       = args.date,
            poll_secs  = args.poll_interval,
            dry_run    = args.dry_run,
            mock_api   = args.mock_api,
        )
    except KeyboardInterrupt:
        print("\n[SHUTDOWN] Watcher stopped by user. _fired.json is up to date.")
        sys.exit(0)
