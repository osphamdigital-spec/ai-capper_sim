"""
build_prompt.py -- JIT single-fire prompt builder for METHOD 2 (live API predictor)

For one confirmed game + one model, assembles the (system_prompt, user_prompt) pair
that gets sent to that model's API at fire time.

Two-predictor pivot note: this builder is Method 2's prompt assembler only. Method 1
is the frozen local baseline (scripts/run_method1_local.py) -- it never calls an API
and never goes through this file. Method 2's Option A models (kimi, chatgpt, opus,
deepseek) are fired via this prompt + dispatch_model(); Method 2's Option B models
(qwen, gemini) run their own code locally (same reuse pattern as Method 1) and never
call build_prompt() either -- their input adapter lives in the M2 local-exec runner,
never in this file or in the frozen docs.

This script does NOT call any API and does NOT compute any math.
It only assembles prompt text from disk data.

Usage (dry-run / test):
    py -3.12 scripts/build_prompt.py --game <game_id> --model <model> --date <YYYY-MM-DD>

Parameters (when imported as a module):
    build_prompt(game_id, model, sport="mlb", slate_date="YYYY-MM-DD")
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Project root -- two levels up from this script (scripts/build_prompt.py)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).parent.parent


# ---------------------------------------------------------------------------
# load_game
# ---------------------------------------------------------------------------
def load_game(game_id, sport, slate_date):
    """
    Load one game object from the date-partitioned games.json.
    Path: data/{sport}/{slate_date}/games.json
    Raises FileNotFoundError if the file is missing, ValueError if game_id not found.
    """
    games_path = ROOT / "data" / sport / slate_date / "games.json"

    if not games_path.exists():
        raise FileNotFoundError(
            f"games.json not found at {games_path}\n"
            f"  Have the fetch scripts been run for {slate_date}?"
        )

    with open(games_path, encoding="utf-8") as fh:
        games = json.load(fh)

    for game in games:
        if game.get("game_id") == game_id:
            return game

    raise ValueError(
        f"game_id '{game_id}' not found in {games_path}\n"
        f"  Available IDs: {[g.get('game_id') for g in games]}"
    )


# ---------------------------------------------------------------------------
# load_model_roster
# ---------------------------------------------------------------------------
def load_model_roster():
    """
    Read active model names from docs/model_roster.md (MLB section).
    Returns a set of lowercase model name strings.
    """
    roster_path = ROOT / "docs" / "model_roster.md"
    if not roster_path.exists():
        raise FileNotFoundError(f"Model roster not found: {roster_path}")

    models = set()
    in_mlb = False
    with open(roster_path, encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped == "## MLB":
                in_mlb = True
                continue
            if in_mlb:
                if stripped.startswith("##"):
                    break
                if stripped and not stripped.startswith("#"):
                    models.add(stripped.lower())
    return models


# ---------------------------------------------------------------------------
# load_system_prompt
# ---------------------------------------------------------------------------
def load_system_prompt():
    """
    Load the system prompt verbatim from docs/SCHEMA_CONTRACT.md.
    Identical bytes for all 8 models every fire -- single source of truth.
    """
    contract_path = ROOT / "docs" / "SCHEMA_CONTRACT.md"
    if not contract_path.exists():
        raise FileNotFoundError(f"Schema contract not found: {contract_path}")
    return contract_path.read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# load_method_doc  -- Method 2's predictor doc (repointed post-pivot)
# ---------------------------------------------------------------------------
def load_method_doc(model):
    """
    Load a model's Method 2 predictor document fresh from disk every fire.
    Path: docs/methods/method2/method2_predictor_{model}_v1.md

    This used to load Method 1's frozen doc (method_{model}_sim_v1.md) back when
    Method 1 fired live. Method 1 now runs locally (run_method1_local.py) and never
    calls this function -- everything that reaches build_prompt() is a Method 2
    fire, so this loads Method 2's doc. A v1->v2 promotion takes effect
    automatically on next fire.
    """
    method_path = (ROOT / "docs" / "methods" / "method2"
                   / f"method2_predictor_{model}_v1.md")
    if not method_path.exists():
        raise FileNotFoundError(
            f"Method 2 predictor document missing for model '{model}': {method_path}\n"
            f"  Run the Method 2 authoring step or check docs/model_roster.md."
        )
    return method_path.read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# safe_get -- never fabricate missing fields
# ---------------------------------------------------------------------------
def safe_get(obj, *keys, default="DATA UNAVAILABLE"):
    """
    Traverse a nested dict safely.
    Returns default string instead of raising or inventing a value.
    """
    val = obj
    for key in keys:
        if isinstance(val, dict):
            val = val.get(key)
        elif isinstance(val, list) and isinstance(key, int):
            val = val[key] if key < len(val) else None
        else:
            val = None
        if val is None:
            return default
    if val == "" or val == []:
        return default
    return val


# ---------------------------------------------------------------------------
# render_lineup
# ---------------------------------------------------------------------------
def render_lineup(order, team_label):
    """
    Render a confirmed batting order as a numbered list.
    order: list of {name, pos, bat_order, bat_hand} dicts.
    bat_hand ("L"/"R"/"S") present after fetch_lineups.py enrichment.
    """
    if not order:
        return f"  {team_label}: DATA UNAVAILABLE"

    sorted_order = sorted(order, key=lambda p: p.get("bat_order", 99))
    lines = [f"  {team_label}:"]
    for player in sorted_order:
        name     = player.get("name", "DATA UNAVAILABLE")
        pos      = player.get("pos",  "DATA UNAVAILABLE")
        slot     = player.get("bat_order", "?")
        bat_hand = player.get("bat_hand")
        hand_str = f" [{bat_hand}]" if bat_hand else ""
        lines.append(f"    {slot}. {name} ({pos}){hand_str}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# render_bullpen
# ---------------------------------------------------------------------------
def render_bullpen(bullpen, team_label):
    """
    Render bullpen state: closer availability + taxed/reduced relievers.
    """
    if not bullpen or bullpen == "DATA UNAVAILABLE":
        return f"  {team_label} BULLPEN: DATA UNAVAILABLE"

    lines = [f"  {team_label} BULLPEN:"]

    closer = bullpen.get("closer", {})
    if closer:
        c_name  = closer.get("name", "DATA UNAVAILABLE")
        c_avail = closer.get("available", None)
        c_str   = "available" if c_avail is True else ("unavailable" if c_avail is False else "DATA UNAVAILABLE")
        lines.append(f"    Closer: {c_name} ({c_str})")

    taxed = bullpen.get("taxed_relievers", [])
    if taxed:
        lines.append("    Taxed/reduced arms:")
        for r in taxed:
            r_name = r.get("name", "DATA UNAVAILABLE")
            r_flag = r.get("flag", "DATA UNAVAILABLE")
            r_yest = r.get("pitches_yesterday")
            pitch_note = f"{r_yest}p yesterday" if r_yest else ""
            detail = r_flag + (f" -- {pitch_note}" if pitch_note else "")
            lines.append(f"      - {r_name}: {detail}")
    else:
        lines.append("    Taxed/reduced arms: none flagged")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# render_pitcher
# ---------------------------------------------------------------------------
def render_pitcher(pitcher, role_label):
    """
    Render a starting pitcher block with key stats and recent starts.
    """
    if not pitcher or pitcher == "DATA UNAVAILABLE":
        return f"  {role_label}: DATA UNAVAILABLE"

    name   = pitcher.get("name",             "DATA UNAVAILABLE")
    hand   = pitcher.get("hand",             "DATA UNAVAILABLE")
    era    = pitcher.get("era",              "DATA UNAVAILABLE")
    whip   = pitcher.get("whip",            "DATA UNAVAILABLE")
    fip    = pitcher.get("fip",             "DATA UNAVAILABLE")
    xera   = pitcher.get("xera",            "DATA UNAVAILABLE")
    k9     = pitcher.get("k_per_9",         "DATA UNAVAILABLE")
    hard   = pitcher.get("hard_hit_pct",    "DATA UNAVAILABLE")
    barrel = pitcher.get("barrel_pct",      "DATA UNAVAILABLE")
    ip     = pitcher.get("innings_pitched", "DATA UNAVAILABLE")
    status = pitcher.get("status",          "DATA UNAVAILABLE")

    lines = [
        f"  {role_label}: {name} ({hand}H) [{status}]",
        f"    ERA {era}  WHIP {whip}  FIP {fip}  xERA {xera}  K/9 {k9}  IP {ip}",
        f"    Hard-hit% {hard}  Barrel% {barrel}",
    ]

    recent = pitcher.get("recent_starts", {})
    starts = recent.get("starts", []) if recent else []
    rolling_era = recent.get("rolling_era") if recent else None

    if starts:
        lines.append("    Recent starts (last 3):")
        for s in starts[-3:]:
            lines.append(
                f"      {s.get('date','?')}: {s.get('ip','?')} IP  "
                f"{s.get('er','?')} ER  {s.get('k','?')} K  {s.get('bb','?')} BB"
            )
        if rolling_era is not None:
            lines.append(f"    Rolling ERA (last 3): {rolling_era}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# render_game_block
# ---------------------------------------------------------------------------
def render_game_block(game, slate_date, fire_ts_utc):
    """
    Render the full GAME DATA BLOCK for the user prompt.
    All values read from the game object. Missing fields -> "DATA UNAVAILABLE".
    """
    ctx = game.get("context", {})

    # Teams
    away_name = safe_get(game, "away", "name")
    away_abbr = safe_get(game, "away", "abbr")
    home_name = safe_get(game, "home", "name")
    home_abbr = safe_get(game, "home", "abbr")
    game_id   = game.get("game_id", "DATA UNAVAILABLE")

    # First pitch time (ET)
    commence_et = game.get("commence_et", "DATA UNAVAILABLE")
    if commence_et != "DATA UNAVAILABLE":
        try:
            dt = datetime.fromisoformat(commence_et)
            fp_display = dt.strftime("%I:%M %p ET").lstrip("0")
        except Exception:
            fp_display = commence_et
    else:
        fp_display = "DATA UNAVAILABLE"

    # Best-available odds
    ba = game.get("odds", {}).get("best_available") or {}
    ml_away_price = safe_get(ba, "moneyline", "away", "price")
    ml_away_book  = safe_get(ba, "moneyline", "away", "book")
    ml_home_price = safe_get(ba, "moneyline", "home", "price")
    ml_home_book  = safe_get(ba, "moneyline", "home", "book")
    ml_book       = ml_away_book if ml_away_book != "DATA UNAVAILABLE" else ml_home_book
    odds_ts       = safe_get(ba, "fetched_at")

    # Total line: prefer current_snapshot for the line number, best_available for price
    total_line   = safe_get(game, "odds", "current_snapshot", "total", "line")
    total_over_p = safe_get(ba, "total", "over",  "price")
    total_over_bk= safe_get(ba, "total", "over",  "book")

    # Format American moneyline with sign
    def fmt_ml(price):
        if price == "DATA UNAVAILABLE":
            return "DATA UNAVAILABLE"
        try:
            p = int(price)
            return f"+{p}" if p > 0 else str(p)
        except (ValueError, TypeError):
            return str(price)

    # Weather
    wx       = ctx.get("weather", {}) or {}
    temp     = safe_get(wx, "temp_f")
    wind_mph = safe_get(wx, "wind_mph")
    wind_dir = safe_get(wx, "wind_dir")
    precip   = safe_get(wx, "precipitation_pct")
    cond     = safe_get(wx, "conditions")
    roof     = safe_get(wx, "roof")
    venue    = safe_get(wx, "venue")

    roof_note = ""
    if roof not in ("DATA UNAVAILABLE", None, ""):
        if "retractable" in str(roof).lower():
            roof_note = " (retractable roof -- open/closed TBD at first pitch)"
        elif "dome" in str(roof).lower():
            roof_note = " (dome -- roof closed)"

    # Umpire — name/status always present; zone stats present after enrichment
    ump        = ctx.get("umpire", {}) or {}
    ump_name   = safe_get(ump, "name")
    ump_status = safe_get(ump, "status")
    ump_cs_z   = ump.get("called_strike_z_score")   # None if not yet enriched
    ump_cs_r   = ump.get("called_strike_rate")

    # Pitchers
    p_away = render_pitcher(ctx.get("pitcher_away"), "AWAY SP (Team A)")
    p_home = render_pitcher(ctx.get("pitcher_home"), "HOME SP (Team B)")

    # Lineups
    lineups     = ctx.get("lineups", {}) or {}
    away_lu     = lineups.get("away", {}) or {}
    home_lu     = lineups.get("home", {}) or {}
    away_lu_blk = render_lineup(away_lu.get("order", []),
                                f"AWAY (Team A) [{away_lu.get('status','unknown')}]")
    home_lu_blk = render_lineup(home_lu.get("order", []),
                                f"HOME (Team B) [{home_lu.get('status','unknown')}]")

    # Bullpen
    bp_away = render_bullpen(ctx.get("bullpen_away"), "AWAY")
    bp_home = render_bullpen(ctx.get("bullpen_home"), "HOME")

    # Team stats
    def team_line(t, label):
        return (
            f"  {label}: {safe_get(t,'wins')}-{safe_get(t,'losses')}  "
            f"RS/G {safe_get(t,'rs_per_game')}  RA/G {safe_get(t,'ra_per_game')}  "
            f"RunDiff {safe_get(t,'run_differential')}  "
            f"Last10 {safe_get(t,'last10_wins')}-{safe_get(t,'last10_losses')}  "
            f"Streak {safe_get(t,'streak')}"
        )

    ta_line = team_line(ctx.get("team_away", {}) or {}, f"{away_abbr} (Team A)")
    th_line = team_line(ctx.get("team_home", {}) or {}, f"{home_abbr} (Team B)")

    block = (
        "=== GAME DATA BLOCK ===\n"
        "\n"
        f"MATCHUP: {away_name} ({away_abbr}) @ {home_name} ({home_abbr})  [{game_id}]\n"
        f"SLATE DATE (ET): {slate_date}\n"
        f"FIRST PITCH (ET): {fp_display}\n"
        "\n"
        "--- STARTING PITCHERS ---\n"
        f"{p_away}\n"
        f"{p_home}\n"
        "\n"
        "--- CONFIRMED LINEUPS ---\n"
        f"{away_lu_blk}\n"
        f"{home_lu_blk}\n"
        "\n"
        "--- BULLPEN STATE ---\n"
        f"{bp_away}\n"
        f"{bp_home}\n"
        "\n"
        "--- MARKET ODDS (best available at fire) ---\n"
        f"  ML: Team A ({away_abbr}) {fmt_ml(ml_away_price)} / "
        f"Team B ({home_abbr}) {fmt_ml(ml_home_price)}  ({ml_book}, {odds_ts})\n"
        f"  O/U: {total_line} (Over {fmt_ml(total_over_p)} @ {total_over_bk})\n"
        "\n"
        "--- TEAM STATS (season) ---\n"
        f"{ta_line}\n"
        f"{th_line}\n"
        "\n"
        "--- WEATHER ---\n"
        f"  Venue: {venue}{roof_note}\n"
        f"  Temp: {temp}F  Wind: {wind_dir} {wind_mph} mph  "
        f"Precip: {precip}%  Conditions: {cond}\n"
        "\n"
        "--- UMPIRE ---\n"
        f"  HP Umpire: {ump_name}  (status: {ump_status})"
        + (f"  CS_rate: {ump_cs_r}  CS_z: {ump_cs_z:+.2f}" if ump_cs_z is not None else "  zone stats: DATA UNAVAILABLE")
        + "\n"
        "\n"
        "=== END GAME DATA BLOCK ==="
    )
    return block


# ---------------------------------------------------------------------------
# build_prompt  (main entry point)
# ---------------------------------------------------------------------------
def build_prompt(game_id, model, sport="mlb", slate_date=None):
    """
    Assemble (system_prompt, user_prompt) for one game + one model.

    Returns:
        {
            "system":      str,
            "user":        str,
            "game_id":     str,
            "model":       str,
            "slate_date":  str,
            "fire_ts_utc": str   # ISO UTC timestamp of assembly
        }

    Also writes an audit copy to:
        daily/{sport}/{slate_date}/{game_id}/{model}_prompt.txt
    """
    if slate_date is None:
        raise ValueError("slate_date is required (format: YYYY-MM-DD, US Eastern)")

    # Validate model against roster
    roster = load_model_roster()
    if model.lower() not in roster:
        raise ValueError(
            f"Model '{model}' not in active roster.\n"
            f"  Active: {sorted(roster)}\n"
            f"  To add it: edit docs/model_roster.md"
        )

    game        = load_game(game_id, sport, slate_date)
    fire_ts_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    system_prompt = load_system_prompt()
    method_doc    = load_method_doc(model)
    game_block    = render_game_block(game, slate_date, fire_ts_utc)

    # User prompt = model's method doc (persistent memory) + game data
    user_prompt = f"{method_doc}\n\n---\n\n{game_block}"

    # Write audit file (UTF-8 -- file writes are safe on Windows)
    audit_dir  = ROOT / "daily" / sport / slate_date / game_id
    audit_dir.mkdir(parents=True, exist_ok=True)
    audit_path = audit_dir / f"{model}_prompt.txt"
    with open(audit_path, "w", encoding="utf-8") as fh:
        fh.write("=== SYSTEM PROMPT ===\n\n")
        fh.write(system_prompt)
        fh.write("\n\n=== USER PROMPT ===\n\n")
        fh.write(user_prompt)
        fh.write(f"\n\n=== ASSEMBLED AT {fire_ts_utc} ===\n")

    return {
        "system":      system_prompt,
        "user":        user_prompt,
        "game_id":     game_id,
        "model":       model,
        "slate_date":  slate_date,
        "fire_ts_utc": fire_ts_utc,
    }


# ---------------------------------------------------------------------------
# CLI dry-run
# ---------------------------------------------------------------------------
def main():
    """
    Dry-run: assemble and print prompt for a given game + model.

    Usage:
        py -3.12 scripts/build_prompt.py --date 2026-06-24 --model kimi
        py -3.12 scripts/build_prompt.py --date 2026-06-24 --model kimi --game <game_id>
    """
    import argparse

    parser = argparse.ArgumentParser(description="JIT prompt builder dry-run")
    parser.add_argument("--game",  help="game_id (omit to auto-pick first game in date)")
    parser.add_argument("--model", default="kimi", help="model name (default: kimi)")
    parser.add_argument("--date",  required=True,  help="slate date YYYY-MM-DD (US Eastern)")
    parser.add_argument("--sport", default="mlb",  help="sport (default: mlb)")
    args = parser.parse_args()

    sport  = args.sport
    model  = args.model.lower()
    slate_date = args.date

    # Auto-resolve game_id if not supplied
    if args.game:
        game_id = args.game
    else:
        games_path = ROOT / "data" / sport / slate_date / "games.json"
        if not games_path.exists():
            # ASCII-only print for Windows cp1252 safety
            print(f"ERROR: No games.json at {games_path}")
            print("  Run fetch scripts first, or pass --game <id>.")
            sys.exit(1)
        with open(games_path, encoding="utf-8") as fh:
            games = json.load(fh)
        if not games:
            print(f"ERROR: games.json is empty at {games_path}")
            sys.exit(1)
        game_id = games[0]["game_id"]
        print(f"[dry-run] No --game specified; using first game: {game_id}")

    print(f"[dry-run] game={game_id}  model={model}  date={slate_date}  sport={sport}")
    print("")

    try:
        result = build_prompt(game_id=game_id, model=model, sport=sport, slate_date=slate_date)
    except Exception as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    sep = "=" * 70

    # ASCII-safe output for Windows cp1252 terminals
    def aprint(text):
        print(text.encode("ascii", "replace").decode("ascii"))

    aprint(sep)
    aprint("SYSTEM PROMPT")
    aprint(sep)
    aprint(result["system"])

    print("")
    aprint(sep)
    aprint("USER PROMPT")
    aprint(sep)
    aprint(result["user"])

    print("")
    aprint(sep)
    print(f"fire_ts_utc : {result['fire_ts_utc']}")
    print(f"audit file  : daily/{sport}/{slate_date}/{game_id}/{model}_prompt.txt")
    aprint(sep)


if __name__ == "__main__":
    main()
