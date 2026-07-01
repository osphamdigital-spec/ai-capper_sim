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
# Model roster  (8 models, all API-accessed, no historical records from v2)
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
