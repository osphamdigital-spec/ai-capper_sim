"""
scripts/config.py

Central configuration for the AI Capper Sim backtest + pipeline-debug harness.
All secrets come from environment variables — never hardcode API keys here.

Usage from any script:
    from scripts.config import SDIO_API_KEY, DATA_DIR, MODEL_ROSTER, ...
Or if running scripts directly from the project root:
    import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
    from scripts.config import ...
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# SportsData.io
# ---------------------------------------------------------------------------

# Set this in your shell before running any fetch script:
#   Windows PowerShell:  $env:SDIO_API_KEY = "your_key_here"
#   Bash/zsh:            export SDIO_API_KEY="your_key_here"
SDIO_API_KEY: str | None = os.environ.get("SDIO_API_KEY")

# Base URL for SportsData.io MLB v3 endpoints.
# Every fetch script appends its own path segment — do NOT add a trailing slash.
SDIO_BASE_URL = "https://api.sportsdata.io/v3/mlb"

# ---------------------------------------------------------------------------
# Sport / season defaults  (always override via CLI args — never hardcode)
# ---------------------------------------------------------------------------

SPORT = "mlb"
SEASON = "2024"   # default season; pass --season on CLI to override

# ---------------------------------------------------------------------------
# Filesystem layout (all relative to the project root)
# ---------------------------------------------------------------------------

# Project root = one level above this file (ai-capper_sim/)
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Raw API responses — partitioned by season/date
DATA_DIR = PROJECT_ROOT / "data"
HISTORICAL_DIR = DATA_DIR / "historical"   # data/historical/{season}/{date}/
PROCESSED_DIR  = DATA_DIR / "processed"    # data/processed/  (join-ready records)

# One-time static files (e.g. stadiums) live directly under data/
STADIUMS_FILE = DATA_DIR / "stadiums.json"

# Backtest + analysis output
RESULTS_DIR          = PROJECT_ROOT / "results"
BACKTEST_DIR         = RESULTS_DIR / "backtest"         # per-model JSONL
PIPELINE_ERRORS_DIR  = RESULTS_DIR / "pipeline_errors"  # parser failure logs

# ---------------------------------------------------------------------------
# Model roster  (7 models). Method 1 flipped to v2 (feature_engine + Layer 3
# calibrator) 2026-07-13 for all 7, including glm -- glm is HELD only for
# live Method 2 API dispatch (no docs/api_model_settings.json entry yet), its
# M1 leg runs locally like the others. Method 2 is still v1 pending its own
# cut-over. See docs/OPEN_ITEMS.md.
# ---------------------------------------------------------------------------

MODEL_ROSTER = [
    "kimi",
    "chatgpt",
    "opus",
    "gemini",
    "deepseek",
    "qwen",
    "glm",        # GLM 5.2 — replaced deprecated sonnet
]

# ---------------------------------------------------------------------------
# HTTP retry settings  (used by every fetch script)
# ---------------------------------------------------------------------------

RETRY_ATTEMPTS   = 4       # total attempts (1 original + 3 retries)
RETRY_BACKOFF_S  = [2, 4, 8]  # wait seconds between attempts 1→2, 2→3, 3→4
HTTP_TIMEOUT_S   = 20      # seconds before a single request is aborted

# ---------------------------------------------------------------------------
# Consensus layer (layer 3) -- gates on model_p / mean_total / total_sd, the
# three fields both predictors produce on a uniform scale. Never gates on
# confidence (scale differs per model, e.g. chatgpt 0-100 vs others 0-1) and
# never uses dispersion_verdict as a scaled threshold (each doc's own CAP/PASS
# buckets are calibrated differently) -- see scripts/consensus.py.
# ---------------------------------------------------------------------------

ML_BAND          = 0.04   # max |model_p1 - model_p2| (0-1 scale) to call ML agreement
TOTAL_BAND       = 1.0    # max |mean_total1 - mean_total2| (runs) to call totals agreement
TOTAL_SD_CEILING = 2.5    # totals leg only: either predictor's total_sd above this -> auto PASS

# ---------------------------------------------------------------------------
# Method 2 Option A dispatch concurrency (run_lineup_watcher.fire_cluster)
# ---------------------------------------------------------------------------

M2_MAX_CONCURRENCY = 8   # bounds simultaneous in-flight Option A API calls
                         # across the whole cluster; raise for faster slates,
                         # lower if a provider rate-limits

# ---------------------------------------------------------------------------
# Method 2 Option A dispatch retry (run_picks.dispatch_model)
# ---------------------------------------------------------------------------

M2_RETRY_ATTEMPTS = 3    # total attempts per dispatch call, including the
                         # first (i.e. up to 2 retries) -- transient failures
                         # only (network/timeout/429/5xx); permanent errors
                         # (401/403/400, our own config ValueErrors) never
                         # consume a retry, they fail on the first attempt
M2_RETRY_BASE_SEC = 2.0  # exponential backoff base between retries (+ small
                         # random jitter): ~2s after attempt 1, ~4s after
                         # attempt 2 -- raise if a provider needs longer cooldowns

# ---------------------------------------------------------------------------
# Leakage safety (docs/INPUT_CONTRACT.md's mandatory hard-fail rule)
#
# Every M1 fetch-and-join step that pulls DATED, per-game records (bullpen
# appearances, team-stat game logs, etc.) must call this before joining into
# context.* -- one shared helper, not duplicated per fetch script. Static,
# multi-year reference tables with no per-game date field (e.g. park factors)
# are exempt by construction (see docs/INPUT_CONTRACT.md's park-factor note:
# "prior season or a fixed multi-year table... never current-season-inclusive"
# -- that rule is enforced by WHICH file is fetched, not a per-record date
# check) and should not call this with a fabricated date field.
# ---------------------------------------------------------------------------

def assert_no_leakage(records: list, stats_through_date: str, date_key: str = "date") -> None:
    """
    Hard-fail (raise ValueError) if any record's date_key value is strictly
    after stats_through_date. Records missing date_key are skipped (nothing
    to check), never treated as a violation.

    stats_through_date / record dates must both be "YYYY-MM-DD" strings --
    that format sorts lexicographically the same as chronologically, so plain
    string comparison is correct and needs no date parsing.
    """
    for r in records:
        d = r.get(date_key)
        if d and d > stats_through_date:
            raise ValueError(
                f"leakage: record dated {d!r} exceeds stats_through_date "
                f"{stats_through_date!r} (key={date_key!r})"
            )

# ---------------------------------------------------------------------------
# MLB innings-pitched notation -- shared, not duplicated per fetch/join script
# ---------------------------------------------------------------------------

def innings_str_to_decimal(s: str) -> float:
    """
    Convert MLB's innings-pitched notation ("2.1" = 2 innings + 1 out = 2.333)
    to real decimal innings. The fractional part is OUTS (0, 1, or 2), not
    tenths -- ".1" = 1/3 inning, ".2" = 2/3 inning, never ".3"+.

    Moved here from fetch_bullpen.py (2026-07-05) so run_method1_local.py can
    reuse it for context.pitcher_away/home.innings_pitched -- that field comes
    back from the MLB Stats API as this same notation as a string (e.g.
    "102.2"), and was previously passed straight into starter.ip uncast,
    which crashed any Method 1 doc doing arithmetic on it (chatgpt's
    starter_share) and would have been numerically wrong even with a naive
    float() cast (102.2 decimal != 102.667 true innings).
    """
    if not s:
        return 0.0
    whole_str, _, frac_str = s.partition(".")
    whole = int(whole_str) if whole_str else 0
    outs = int(frac_str) if frac_str else 0
    return whole + outs / 3.0

# ---------------------------------------------------------------------------
# LLM API / model dispatch settings  (source of truth: docs/api_model_settings.json)
# ---------------------------------------------------------------------------
# The per-model endpoint, model_id, api-key env var and token budget live in
# docs/api_model_settings.json so they can be updated without editing dispatch
# code. run_picks.dispatch_model() reads them via get_model_dispatch() below.
# NOTE: call-shape quirks (streaming, thinking extra_body, Anthropic SDK,
# completion-token param) still live in the dispatch code per model -- this
# loader only supplies the values that were previously hardcoded.

import json as _json

API_MODEL_SETTINGS_FILE = PROJECT_ROOT / "docs" / "api_model_settings.json"


def load_api_model_settings() -> dict:
    """Load and return the full api_model_settings.json document."""
    return _json.loads(API_MODEL_SETTINGS_FILE.read_text(encoding="utf-8"))


def get_model_dispatch(model: str, mode: str = "picks") -> dict | None:
    """
    Resolve the dispatch config for one model + mode ("picks" | "postmortem")
    from docs/api_model_settings.json.

    Returns {model_id, base_url, api_key_env, max_tokens, sdk} or None if the
    model has no entry (e.g. glm -- API not yet configured).

    A per-model environment override (env_model_override, e.g. CHATGPT_MODEL)
    still wins over the JSON default_model_id, preserving prior behavior.
    """
    settings = load_api_model_settings()
    m = settings.get("models", {}).get(model)
    if not m:
        return None

    mode_cfg = m.get(mode, {})
    fallback = settings.get("shared_defaults", {}).get(
        "default_max_output_tokens_fallback", 8000
    )
    # token budget key differs across providers: max_tokens vs max_output_tokens
    max_tokens = mode_cfg.get("max_tokens") or mode_cfg.get("max_output_tokens") or fallback

    override_env = m.get("env_model_override", "")
    model_id = (os.environ.get(override_env) if override_env else None) or m.get("default_model_id")

    return {
        "model_id": model_id,
        "base_url": m.get("base_url"),
        "api_key_env": m.get("api_key_env"),
        "max_tokens": max_tokens,
        "sdk": m.get("sdk", ""),
        # Provider-specific request body (e.g. deepseek/kimi thinking mode,
        # qwen enable_thinking). Sourced from the JSON so thinking config is
        # data, not code. None for models that declare no extra_body.
        "extra_body": mode_cfg.get("extra_body"),
    }
