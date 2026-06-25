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
    docs/methods/method_{model}_sim_v1.md   -- loaded inside build_prompt()

Writes:
    data/{sport}/{date}/games.json          -- updated with confirmed lineup data
    daily/{sport}/{date}/_fired.json        -- cluster/game dedup ledger (crash-safe)
    daily/{sport}/{date}/{game_id}/{model}_prompt.txt  -- via build_prompt()
"""

import argparse
import json
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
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
from build_prompt import build_prompt, load_model_roster  # step-3 module

# ---------------------------------------------------------------------------
# Constants (all overridable via command-line args)
# ---------------------------------------------------------------------------
MLB_API_BASE        = "https://statsapi.mlb.com/api/v1"
CLUSTER_WINDOW_MINS = 40    # games within 40 min of each other -> same cluster
FIRE_BEFORE_MINS    = 60    # fire cluster at T-60 before earliest first pitch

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

def fire_cluster(cluster: list, sport: str, date: str,
                 fired_path: Path, fired_doc: dict,
                 dry_run: bool, ckey: str, ft_et: str) -> None:
    """
    For every game in the (already game-level-deduped) cluster x every model:
      1. Call build_prompt() -- assembles and writes the prompt file
      2. Log the result
      3. Mark each game as fired in _fired.json

    ckey/ft_et are passed by the caller from the FULL cluster, so the dedup
    key stays stable even when this is a filtered subset of late-confirming
    games joining an already-fired cluster.

    On error per game/model: log and continue -- never halt the cluster.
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

    game_ids_fired = []

    for game in cluster:
        gid     = game["game_id"]
        away    = game["away"]["abbr"]
        home    = game["home"]["abbr"]
        matchup = f"{away}@{home}"

        for model in roster:
            tag = f"[FIRE] {date} cluster={ckey} game={gid} model={model}"

            if dry_run:
                # Dry-run: log what would fire without actually building prompts
                print(f"  [DRY-RUN] {tag} -> would call build_prompt()")
                continue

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

        game_ids_fired.append(gid)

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

def run_watcher(sport: str, date: str, poll_secs: int, dry_run: bool) -> None:
    """
    Main loop:
      1. Load games.json (warn if missing; keep polling -- fetch scripts may be running)
      2. Poll MLB API for newly confirmed lineups; update games.json
      3. Group confirmed games into clusters
      4. Fire any clusters whose T-60 has passed and haven't fired yet
      5. Exit when all games on the slate have started (no further action possible)
    """
    # -- Path setup -----------------------------------------------------------
    daily_dir  = PROJECT_ROOT / "daily" / sport / date
    data_dir   = PROJECT_ROOT / "data"  / sport / date
    games_path = data_dir  / "games.json"
    fired_path = daily_dir / "_fired.json"

    daily_dir.mkdir(parents=True, exist_ok=True)

    # -- Banner ---------------------------------------------------------------
    mode_tag = "  *** DRY-RUN MODE -- no prompts will be written ***" if dry_run else ""
    print(f"\n{'='*60}")
    print(f"  LINEUP WATCHER  {sport.upper()}  {date}")
    print(f"  Poll: {poll_secs}s  |  Cluster: {CLUSTER_WINDOW_MINS}min  |  Fire: T-{FIRE_BEFORE_MINS}min")
    if mode_tag:
        print(mode_tag)
    print(f"{'='*60}\n")

    # -- Load prior fired state (survives crash/restart) ---------------------
    fired_doc = load_fired(fired_path)
    print(f"[STARTUP] Fired clusters already logged: {fired_doc['fired_clusters']}")
    print(f"[STARTUP] Fired games already logged:    {len(fired_doc['fired_games'])}\n")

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

            fire_cluster(
                cluster    = unfired,
                sport      = sport,
                date       = date,
                fired_path = fired_path,
                fired_doc  = fired_doc,
                dry_run    = dry_run,
                ckey       = ckey,
                ft_et      = ft_et,
            )

        # ── Exit condition ───────────────────────────────────────────────────
        # Exit when all games have started -- no further lineup confirmations
        # can change anything we need to act on.
        if all_first_pitches_passed(games):
            # Game-level completion check: every confirmed game has fired.
            all_games_done = all(
                g["game_id"] in fired_doc["fired_games"]
                for g in confirmed_games(games)
            )
            if all_games_done:
                print(f"\n{'='*60}")
                print(f"  WATCHER COMPLETE  {sport.upper()}  {date}")
                print(f"  All first pitches passed. All confirmed clusters fired.")
                print(f"  Fired clusters : {fired_doc['fired_clusters']}")
                print(f"  Fired games    : {len(fired_doc['fired_games'])}")
                print(f"{'='*60}\n")
                return
            else:
                # Some games confirmed but cluster didn't fire -- shouldn't happen
                # but keep polling briefly rather than exit with unfired games
                print(f"  [WARN] All pitches passed but some clusters unfired. "
                      f"One more tick...")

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
    args = parser.parse_args()

    try:
        run_watcher(
            sport      = args.sport,
            date       = args.date,
            poll_secs  = args.poll_interval,
            dry_run    = args.dry_run,
        )
    except KeyboardInterrupt:
        print("\n[SHUTDOWN] Watcher stopped by user. _fired.json is up to date.")
        sys.exit(0)
