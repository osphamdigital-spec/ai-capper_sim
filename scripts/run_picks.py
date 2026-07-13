#!/usr/bin/env python
"""
scripts/run_picks.py  --  parser / runner (build step 5 of 7)

A SEPARATE process from the watcher (Option B architecture). It watches
daily/{sport}/{date}/ for {model}_prompt.txt files the watcher has assembled,
calls each model's API, parses the scenario JSON, runs Layer B math
deterministically, applies the model's own gate (or a fallback), obeys the
model's dispersion_verdict, and appends the resulting pick to picks.json.

This script NEVER modifies the watcher's files (_fired.json, games.json lineups).
It owns its own ledger: daily/{sport}/{date}/_processed.json.

Layer B principle (see docs/CLAUDE.md): the model emits raw scenarios only.
ALL aggregates (model_p, mean_total, total_sd) are computed here in code.
The model never does math in prose.

Usage:
    py -3.12 scripts/run_picks.py --date 2026-06-24
    py -3.12 scripts/run_picks.py --date 2026-06-24 --model kimi
    py -3.12 scripts/run_picks.py --date 2026-06-24 --dry-run
    py -3.12 scripts/run_picks.py --date 2026-06-24 --poll-interval 30

Reads:
    daily/{sport}/{date}/{game_id}/{model}_prompt.txt   (assembled by watcher)
    data/{sport}/{date}/games.json                      (odds for edge math)
    docs/methods/method_{model}_sim_v2.md               (gate thresholds; M1 flipped to v2
                                                         2026-07-13, see docs/OPEN_ITEMS.md)
    docs/SCHEMA_CONTRACT.md                             (validation reference)

Writes:
    picks/{sport}/{date}/picks.json                     (append; atomic)
    daily/{sport}/{date}/{game_id}/{model}_raw.txt      (raw response; always)
    daily/{sport}/{date}/_processed.json                (dedup ledger; atomic)
"""

import argparse
import importlib.util
import json
import math
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Project paths + .env load
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).parent.parent
SCRIPTS_DIR  = Path(__file__).parent
ENV_FILE     = PROJECT_ROOT / ".env"

sys.path.insert(0, str(SCRIPTS_DIR))

# Per-model API/model dispatch config (endpoint, model_id, api-key env, tokens)
# is read from docs/api_model_settings.json via this loader -- not hardcoded here.
from config import (                                                # noqa: E402
    get_model_dispatch, M2_RETRY_ATTEMPTS, M2_RETRY_BASE_SEC,
)

try:
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE)
except Exception:
    # dotenv is only needed for live API calls; dry-run from saved raw works without it
    pass


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Weight-sum tolerance band -- scenarios whose weights sum outside this HARD FAIL.
# Kept at +/-0.01 (not the contract-literal +/-1e-6): legitimate rounding at 4dp can
# drift past 1e-6, so the literal would reject good picks. But the sum is also a cheap
# signal of output discipline -- a table summing to 1.04 is sloppy even if the math
# self-normalizes -- so we stay tight at 1%. Math divides by the real weight_sum anyway.
WEIGHT_SUM_MIN = 0.99
WEIGHT_SUM_MAX = 1.01

# Minimum scenarios per the contract HARD OUTPUT RULES.
MIN_SCENARIOS = 3

# Totals-consistency tolerance: abs(total_runs - (team_a_runs + team_b_runs)) must be <= this.
TOTAL_CONSISTENCY_TOL = 0.01

# Cosmetic caps (WARN only, never fail): decimal precision + title word count.
MAX_RUN_DECIMALS    = 2
MAX_WEIGHT_DECIMALS = 4
TITLE_MIN_WORDS     = 2
TITLE_MAX_WORDS     = 8

# Fallback universal gate (used when a model's prose gate cannot be parsed).
# Keys are lower-bound cutoffs in percentage points (ML) / runs (totals).
FALLBACK_GATE_ML = {
    "3u":   7.0,    # edge >= 7.0  -> 3u
    "1u":   4.0,    # 4.0 - 6.9    -> 1u
    "LEAN": 1.5,    # 1.5 - 3.9    -> LEAN
    # below 1.5     -> PASS
}
FALLBACK_GATE_TOTALS = {
    "3u":   1.5,    # edge >= 1.5  -> 3u
    "1u":   1.0,    # 1.0 - 1.49   -> 1u
    "LEAN": 0.5,    # 0.5 - 0.99   -> LEAN
    # below 0.5     -> PASS
}

# Exit after this many consecutive poll cycles with no unprocessed prompt files.
IDLE_CYCLES_BEFORE_EXIT = 5

# ---------------------------------------------------------------------------
# Method 2 constants
# ---------------------------------------------------------------------------

# Shadow mode: when True, M2 lineup demotion is COMPUTED but NOT applied to the
# live logged tier.  pre_m2_*_units == the actual live tier; post_m2_*_units is the
# hypothetical.  Flip to False ONLY after post-mortem shows CAP/PASS games actually
# lose at a rate that justifies live demotion.
SHADOW_MODE = True

def _env(key, fallback=None):
    """Read an env var (loaded from .env) with an optional fallback default."""
    import os
    return os.getenv(key, fallback)


def now_utc_iso() -> str:
    """Current UTC time as an ISO-8601 'Z' string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Atomic file I/O  (write temp -> rename; same crash-safe pattern as _fired.json)
# ---------------------------------------------------------------------------

def save_json_atomic(path: Path, doc) -> None:
    """Write JSON atomically: temp file then os.replace (atomic on same FS)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------------------
# _processed.json  -- dedup ledger owned by this runner
# ---------------------------------------------------------------------------

def load_processed(path: Path) -> dict:
    """
    Load the processed ledger. Returns:
      {"processed": ["game_id:model", ...], "failed": ["game_id:model", ...]}
    Both lists keep the runner idempotent across restarts.
    """
    if not path.exists():
        return {"processed": [], "failed": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.setdefault("processed", [])
        doc.setdefault("failed", [])
        return doc
    except Exception:
        # Corrupt ledger -> start fresh rather than crash
        return {"processed": [], "failed": []}


def pkey(game_id: str, model: str) -> str:
    """Stable ledger key for one game+model pair."""
    return f"{game_id}:{model}"


def mark_processed(path: Path, doc: dict, game_id: str, model: str) -> None:
    """Record a game+model as successfully processed; persist atomically."""
    k = pkey(game_id, model)
    if k not in doc["processed"]:
        doc["processed"].append(k)
    save_json_atomic(path, doc)


def mark_failed(path: Path, doc: dict, game_id: str, model: str) -> None:
    """Record a game+model as failed (parse/API). Persist atomically.

    A failed entry is NOT retried automatically -- failures here are
    deterministic (malformed JSON, missing odds). Remove it from _processed.json
    by hand to force a retry.
    """
    k = pkey(game_id, model)
    if k not in doc["failed"]:
        doc["failed"].append(k)
    save_json_atomic(path, doc)


def is_done(doc: dict, game_id: str, model: str) -> bool:
    """True if this pair has already succeeded or failed (so we skip it)."""
    k = pkey(game_id, model)
    return k in doc["processed"] or k in doc["failed"]


# ---------------------------------------------------------------------------
# Prompt file parsing -- recover (system, user) from the watcher's audit file
# ---------------------------------------------------------------------------

# build_prompt.py writes the audit file in this exact shape:
#   === SYSTEM PROMPT ===
#   <system>
#   === USER PROMPT ===
#   <user>
#   === ASSEMBLED AT <ts> ===
def read_prompt_file(path: Path) -> tuple:
    """
    Parse a {model}_prompt.txt audit file back into (system_prompt, user_prompt).
    Raises ValueError if the markers are missing.
    """
    text = path.read_text(encoding="utf-8")

    sys_marker  = "=== SYSTEM PROMPT ==="
    user_marker = "=== USER PROMPT ==="
    end_marker  = "=== ASSEMBLED AT"

    if sys_marker not in text or user_marker not in text:
        raise ValueError("prompt file missing SYSTEM/USER markers")

    # Slice out the system block (between sys_marker and user_marker)
    after_sys   = text.split(sys_marker, 1)[1]
    system_part, user_and_rest = after_sys.split(user_marker, 1)

    # Strip the trailing "=== ASSEMBLED AT ... ===" footer from the user block
    user_part = user_and_rest.split(end_marker, 1)[0]

    return system_part.strip(), user_part.strip()


# ---------------------------------------------------------------------------
# Model API dispatch  (mirrors author_methods.py configs, but sends system+user)
# ---------------------------------------------------------------------------
# web search is OFF for all models -- no tools are ever passed.

def _call_openai_compat_su(base_url, api_key_env, model_id, system, user,
                           max_tokens, use_completion_tokens=False, extra_body=None):
    """OpenAI-compatible chat call with separate system + user messages."""
    import os
    from openai import OpenAI
    key = os.getenv(api_key_env)
    if not key:
        raise ValueError(f"Missing env var {api_key_env}")
    client_kwargs = {"api_key": key}
    if base_url:
        client_kwargs["base_url"] = base_url
    client = OpenAI(**client_kwargs)

    kwargs = dict(
        model=model_id,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    )
    if use_completion_tokens:
        kwargs["max_completion_tokens"] = max_tokens
    else:
        kwargs["max_tokens"] = max_tokens
    if extra_body:
        kwargs["extra_body"] = extra_body

    resp = client.chat.completions.create(**kwargs)
    text = resp.choices[0].message.content
    if not text or not text.strip():
        finish = resp.choices[0].finish_reason
        raise ValueError(f"Empty response (finish_reason={finish})")
    return text


def _call_anthropic_su(model_id, system, user, max_tokens):
    """Anthropic call -- system is a top-level param, user is the message."""
    import os
    import anthropic
    key = os.getenv("CLAUDE_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("Missing env var CLAUDE_API_KEY or ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=model_id,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return msg.content[0].text


def _call_kimi_su(system, user, model_id, base_url, api_key_env, max_tokens,
                  extra_body=None):
    """Kimi (Moonshot) streaming call with system + user.
    Endpoint / model_id / token budget / thinking extra_body come from
    api_model_settings.json."""
    import os
    from openai import OpenAI
    key = os.getenv(api_key_env)
    if not key:
        raise ValueError(f"Missing env var {api_key_env}")
    client = OpenAI(api_key=key, base_url=base_url)
    create_kwargs = dict(
        model=model_id,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        max_tokens=max_tokens,
        stream=True,
        stream_options={"include_usage": True},
    )
    if extra_body:
        create_kwargs["extra_body"] = extra_body
    chunks = []
    stream = client.chat.completions.create(**create_kwargs)
    for chunk in stream:
        if chunk.choices:
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None):
                chunks.append(delta.content)
    text = "".join(chunks).strip()
    if not text:
        raise ValueError("Empty content field (reasoning may have consumed budget)")
    return text


def _is_transient_dispatch_error(exc: Exception) -> bool:
    """
    Classify one dispatch attempt's exception as transient (worth retrying)
    or permanent (fail fast, unchanged from pre-retry behavior). Duck-typed
    against the openai/anthropic SDK exception shapes -- both expose
    .status_code on their APIStatusError hierarchy -- so this works
    uniformly across all four Option A providers without importing either
    SDK at module load time (they're already imported lazily inside the
    _call_* functions, per-call).

    Transient: HTTP 429 (rate limit), HTTP 5xx, connection/timeout errors.
    Permanent (never retried): HTTP 400/401/403, and anything without a
    recognizable transient shape -- including our own ValueErrors (missing
    env var, malformed prompt file, empty response, glm-not-configured) and
    the "grok removed" style config errors. These won't resolve on retry, so
    retrying would just waste 2 more slow attempts on the same legible error.
    """
    status = getattr(exc, "status_code", None)
    if status is not None:
        if status == 429 or 500 <= status < 600:
            return True
        if status in (400, 401, 403):
            return False
    cls_name = type(exc).__name__
    if "Timeout" in cls_name or "Connection" in cls_name:
        return True
    return False


def dispatch_model(model: str, system: str, user: str) -> str:
    """
    Retrying entry point for Method 2 Option A dispatch. Calls
    _dispatch_model_attempt() up to config.M2_RETRY_ATTEMPTS total times,
    retrying only on transient failures (see _is_transient_dispatch_error)
    with exponential backoff + jitter (config.M2_RETRY_BASE_SEC) between
    attempts. A permanent error, or the final attempt of a transient one,
    re-raises immediately -- same legible error as before this diff.

    Called from inside a worker thread when dispatched via fire_cluster's
    Option A thread pool (scripts/run_lineup_watcher.py's
    _dispatch_m2_option_a) -- the whole retry loop runs inside that one
    worker, so each game x model pair retries independently; no change is
    needed in the pool/fire_cluster code for this.
    """
    for attempt in range(1, M2_RETRY_ATTEMPTS + 1):
        try:
            return _dispatch_model_attempt(model, system, user)
        except Exception as exc:
            is_last = attempt == M2_RETRY_ATTEMPTS
            if not _is_transient_dispatch_error(exc) or is_last:
                raise
            wait = M2_RETRY_BASE_SEC * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
            print(f"  [M2 RETRY] {model} -- attempt {attempt}/{M2_RETRY_ATTEMPTS} "
                  f"failed ({type(exc).__name__}: {exc}) -- retrying in {wait:.1f}s")
            time.sleep(wait)


def _dispatch_model_attempt(model: str, system: str, user: str) -> str:
    """
    ONE dispatch attempt -- route to the correct API by model name and
    return the raw response text, or raise. Called by dispatch_model()'s
    retry loop above; never call this directly from outside this module
    (dispatch_model() is the retrying public entry point).

    Endpoint / model_id / api-key env / token budget are read from
    docs/api_model_settings.json via config.get_model_dispatch() -- no values
    are hardcoded here. Call-shape quirks (Kimi streaming, qwen thinking
    extra_body, Anthropic SDK, chatgpt completion-token param) stay in code.
    """
    cfg = get_model_dispatch(model, mode="picks")

    # glm: in the active roster, so the watcher DOES fire glm prompts -- but the
    # API is not configured yet (no entry in api_model_settings.json). Fail with a
    # legible message so the _processed.json "failed" entry explains itself.
    if model == "glm" or cfg is None:
        if model == "glm":
            raise ValueError("GLM API not yet configured -- see OPEN_ITEMS.md "
                             "(no entry in docs/api_model_settings.json)")
        raise ValueError(f"No API dispatch configured for model '{model}'")

    if model == "kimi":
        return _call_kimi_su(
            system, user,
            model_id=cfg["model_id"], base_url=cfg["base_url"],
            api_key_env=cfg["api_key_env"], max_tokens=cfg["max_tokens"],
            extra_body=cfg["extra_body"],
        )

    if model == "opus":
        return _call_anthropic_su(
            cfg["model_id"], system, user, max_tokens=cfg["max_tokens"]
        )

    if model == "chatgpt":
        return _call_openai_compat_su(
            base_url=cfg["base_url"], api_key_env=cfg["api_key_env"],
            model_id=cfg["model_id"], system=system, user=user,
            max_tokens=cfg["max_tokens"], use_completion_tokens=True,
        )

    if model == "gemini":
        return _call_openai_compat_su(
            base_url=cfg["base_url"], api_key_env=cfg["api_key_env"],
            model_id=cfg["model_id"], system=system, user=user,
            max_tokens=cfg["max_tokens"],
        )

    if model == "deepseek":
        return _call_openai_compat_su(
            base_url=cfg["base_url"], api_key_env=cfg["api_key_env"],
            model_id=cfg["model_id"], system=system, user=user,
            max_tokens=cfg["max_tokens"], extra_body=cfg["extra_body"],
        )

    if model == "qwen":
        return _call_openai_compat_su(
            base_url=cfg["base_url"], api_key_env=cfg["api_key_env"],
            model_id=cfg["model_id"], system=system, user=user,
            max_tokens=cfg["max_tokens"], extra_body=cfg["extra_body"],
        )

    # grok: DORMANT -- deprecated and removed from the roster, so the watcher
    # never fires grok prompts. Branch kept (not deleted) per the recovery
    # decision; it only runs if a grok prompt is passed in explicitly.
    if model == "grok":
        return _call_openai_compat_su(
            base_url=cfg["base_url"], api_key_env=cfg["api_key_env"],
            model_id=cfg["model_id"], system=system, user=user,
            max_tokens=cfg["max_tokens"],
        )

    raise ValueError(f"No API dispatch configured for model '{model}'")


# ---------------------------------------------------------------------------
# Scenario JSON extraction + contract validation
# ---------------------------------------------------------------------------

def extract_scenario_json(text: str) -> dict:
    """
    Pull the scenario JSON object out of a model response.

    Strategy: prefer the LAST fenced ```json ... ``` block (models are told to
    end with one). Fall back to the last balanced {...} object containing the
    word "scenarios". Raises ValueError if nothing parseable is found.
    """
    # 1) Look for fenced json blocks
    fences = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    candidates = list(fences)

    # 2) Fall back to any top-level object mentioning "scenarios"
    if not candidates:
        # Greedy-ish scan for the outermost brace span containing "scenarios"
        idx = text.rfind("scenarios")
        if idx != -1:
            start = text.rfind("{", 0, idx)
            if start != -1:
                depth = 0
                for j in range(start, len(text)):
                    if text[j] == "{":
                        depth += 1
                    elif text[j] == "}":
                        depth -= 1
                        if depth == 0:
                            candidates.append(text[start:j + 1])
                            break

    if not candidates:
        raise ValueError("no JSON object found in response")

    # Try candidates from last to first (the final block is the intended answer)
    last_err = None
    for cand in reversed(candidates):
        try:
            return json.loads(cand)
        except json.JSONDecodeError as e:
            last_err = e
            continue
    raise ValueError(f"JSON decode failed: {last_err}")


def _decimals(x) -> int:
    """Count decimal places in a number's plain string form (for precision warnings)."""
    s = repr(float(x))
    if "e" in s or "E" in s:      # scientific notation -> treat as within caps
        return 0
    return len(s.split(".", 1)[1]) if "." in s else 0


def validate_contract(obj: dict, expected_game_id: str) -> tuple:
    """
    Validate the parsed object against SCHEMA_CONTRACT.md (HARD OUTPUT RULES).

    Three tiers (money-safe model):
      HARD FAIL   -> raise ValueError; the pick is rejected whole. Reserved for
                     math-integrity rules: a violation means the numbers can't be
                     trusted.
      NORMALIZE   -> mutate the table (re-sort by descending weight, renumber
                     scenario_id 1..N) and record a warning. A well-formed table
                     in the wrong cosmetic order is still a good pick.
      WARN        -> record a warning, change nothing. Cosmetic only (title word
                     count, decimal precision, exact-duplicate rows, game_id echo).

    Returns (scenarios, warnings). Never fabricates a value. Math is unaffected by
    NORMALIZE because layer_b_math is a weight-sum (order-independent).
    """
    warnings: list[str] = []

    # ---- HARD FAIL: top-level structure -----------------------------------
    if not isinstance(obj, dict):
        raise ValueError("top level is not an object")

    for key in ("game_id", "dispersion_verdict", "scenarios"):
        if key not in obj:
            raise ValueError(f"missing top-level key '{key}'")

    verdict = obj["dispersion_verdict"]
    if verdict not in ("OK", "CAP", "PASS"):
        raise ValueError(f"dispersion_verdict '{verdict}' not in OK/CAP/PASS")

    scenarios = obj["scenarios"]
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError("scenarios is empty or not a list")

    # ---- HARD FAIL: minimum count (contract requires >= 3) ----------------
    if len(scenarios) < MIN_SCENARIOS:
        raise ValueError(f"{len(scenarios)} scenarios, contract requires >= {MIN_SCENARIOS}")

    required = ("scenario_id", "title", "weight",
                "team_a_runs", "team_b_runs", "total_runs", "winner_flag_team_a")

    weight_sum = 0.0
    for i, s in enumerate(scenarios):
        if not isinstance(s, dict):
            raise ValueError(f"scenario {i} is not an object")
        for key in required:
            if key not in s:
                raise ValueError(f"scenario {i} missing key '{key}'")

        # numeric fields must be numbers
        for nk in ("weight", "team_a_runs", "team_b_runs", "total_runs"):
            if not isinstance(s[nk], (int, float)):
                raise ValueError(f"scenario {i} {nk} not numeric")

        a   = float(s["team_a_runs"])
        b   = float(s["team_b_runs"])
        tot = float(s["total_runs"])
        flag = s["winner_flag_team_a"]

        # HARD FAIL: winner_flag domain
        if flag not in (0, 1):
            raise ValueError(f"scenario {i} winner_flag_team_a={flag} not 0/1")

        # HARD FAIL: non-negative runs
        if a < 0 or b < 0 or tot < 0:
            raise ValueError(f"scenario {i} has a negative run value "
                             f"(a={a}, b={b}, total={tot})")

        # HARD FAIL: no ties -- checked FIRST so the consistency check below can
        # rely on a strict inequality (a == b is impossible past this point).
        if a == b:
            raise ValueError(f"scenario {i} is a tie (team_a_runs == team_b_runs == {a})")

        # HARD FAIL: winner_flag must agree with the runs (no epsilon -- ties are
        # already excluded and runs are capped at 2dp, so == comparison is exact).
        if (a > b) != (flag == 1):
            raise ValueError(f"scenario {i} winner_flag={flag} inconsistent with "
                             f"runs (a={a}, b={b})")

        # HARD FAIL: total must equal the two team scores (within tolerance)
        if abs(tot - (a + b)) > TOTAL_CONSISTENCY_TOL:
            raise ValueError(f"scenario {i} total_runs={tot} != team_a+team_b={a + b:.2f} "
                             f"(tol {TOTAL_CONSISTENCY_TOL})")

        # WARN: decimal precision caps (cosmetic)
        if _decimals(s["team_a_runs"]) > MAX_RUN_DECIMALS or \
           _decimals(s["team_b_runs"]) > MAX_RUN_DECIMALS or \
           _decimals(s["total_runs"]) > MAX_RUN_DECIMALS:
            warnings.append(f"scenario {i} run value exceeds {MAX_RUN_DECIMALS} decimals")
        if _decimals(s["weight"]) > MAX_WEIGHT_DECIMALS:
            warnings.append(f"scenario {i} weight exceeds {MAX_WEIGHT_DECIMALS} decimals")

        # WARN: title word count (cosmetic)
        nwords = len(str(s["title"]).split())
        if not (TITLE_MIN_WORDS <= nwords <= TITLE_MAX_WORDS):
            warnings.append(f"scenario {i} title has {nwords} words "
                            f"(want {TITLE_MIN_WORDS}-{TITLE_MAX_WORDS})")

        weight_sum += float(s["weight"])

    # ---- HARD FAIL: weight sum band ---------------------------------------
    if not (WEIGHT_SUM_MIN <= weight_sum <= WEIGHT_SUM_MAX):
        raise ValueError(f"weights sum to {weight_sum:.4f}, outside "
                         f"{WEIGHT_SUM_MIN}-{WEIGHT_SUM_MAX}")

    # ---- WARN: exact-duplicate scenarios (differ only by weight) ----------
    seen = {}
    for i, s in enumerate(scenarios):
        sig = (round(float(s["team_a_runs"]), 2), round(float(s["team_b_runs"]), 2),
               round(float(s["total_runs"]), 2), int(s["winner_flag_team_a"]))
        if sig in seen:
            warnings.append(f"scenario {i} duplicates scenario {seen[sig]} "
                            f"(identical runs + winner)")
        else:
            seen[sig] = i

    # ---- NORMALIZE: descending weight order + sequential scenario_id ------
    ordered = sorted(scenarios, key=lambda s: float(s["weight"]), reverse=True)
    if ordered != scenarios:
        warnings.append("scenarios were not in descending weight order -- re-sorted")
    scenarios = ordered
    for new_id, s in enumerate(scenarios, start=1):
        if s.get("scenario_id") != new_id:
            warnings.append(f"scenario_id renumbered to sequential ({new_id})")
        s["scenario_id"] = new_id

    # WARN: game_id echo mismatch (filename is authoritative downstream)
    if obj.get("game_id") != expected_game_id:
        warnings.append(f"game_id echo '{obj.get('game_id')}' != expected "
                        f"'{expected_game_id}' (using filename)")

    return scenarios, warnings


# ---------------------------------------------------------------------------
# Layer B math  (deterministic -- code computes ALL aggregates)
# ---------------------------------------------------------------------------

def layer_b_math(scenarios: list) -> dict:
    """
    Compute the deterministic aggregates from the raw scenario table.

    model_p    = sum(weight * winner_flag_team_a) / weight_sum   [P(team_a wins)]
    mean_total = sum(weight * total_runs) / weight_sum
    total_sd   = weighted standard deviation of total_runs
    winshare   = "N/M"  (count of team_a-win scenarios / total scenarios)
    """
    weight_sum = sum(float(s["weight"]) for s in scenarios)
    if weight_sum <= 0:
        raise ValueError("weight_sum is zero/negative")

    model_p = sum(float(s["weight"]) * int(s["winner_flag_team_a"])
                  for s in scenarios) / weight_sum

    mean_total = sum(float(s["weight"]) * float(s["total_runs"])
                     for s in scenarios) / weight_sum

    # Weighted variance of total_runs, then sd
    var = sum(float(s["weight"]) * (float(s["total_runs"]) - mean_total) ** 2
              for s in scenarios) / weight_sum
    total_sd = math.sqrt(var)

    win_count = sum(1 for s in scenarios if int(s["winner_flag_team_a"]) == 1)
    n = len(scenarios)

    return {
        "weight_sum": weight_sum,
        "model_p":    model_p,
        "mean_total": mean_total,
        "total_sd":   total_sd,
        "winshare":   f"{win_count}/{n}",
    }


# ---------------------------------------------------------------------------
# Odds + edge computation
# ---------------------------------------------------------------------------

def american_to_decimal(price) -> float:
    """Convert American odds to decimal odds."""
    p = float(price)
    return (100.0 / abs(p) + 1.0) if p < 0 else (p / 100.0 + 1.0)


def devig_two_way(price_a, price_b) -> float:
    """
    Multiplicative (proportional) devig. Returns implied P(team_a wins).
    implied_a = decimal_b / (decimal_a + decimal_b)
    """
    da = american_to_decimal(price_a)
    db = american_to_decimal(price_b)
    return db / (da + db)


def read_best_odds(game: dict) -> dict:
    """
    Pull best-available ML prices and the O/U line from a games.json game object.

    ML prices: odds.best_available.moneyline.{away,home}.price
    O/U line:  odds.current_snapshot.total.line  (best_available.total has only
               prices, not the line number; the line lives in the snapshot).
    Returns None values for anything missing -- caller decides how to handle.
    """
    odds = game.get("odds") or {}
    ba   = odds.get("best_available") or {}

    ml   = ba.get("moneyline") or {}
    ml_away = (ml.get("away") or {}).get("price")
    ml_home = (ml.get("home") or {}).get("price")

    # O/U line from the current snapshot (most recent), fall back to opening
    snap = odds.get("current_snapshot") or {}
    open_snap = odds.get("opening_snapshot") or {}
    ou_line = ((snap.get("total") or {}).get("line")
               if (snap.get("total") or {}).get("line") is not None
               else (open_snap.get("total") or {}).get("line"))

    # Best-available totals over/under PRICES at fire (best_available.total holds
    # prices but not the line). Captured so grade_picks can grade totals payout at
    # the price we actually had, not a grade-time proxy.
    ba_total = ba.get("total") or {}
    over_price  = (ba_total.get("over")  or {}).get("price")
    under_price = (ba_total.get("under") or {}).get("price")

    return {
        "ml_away": ml_away,
        "ml_home": ml_home,
        "ou_line": ou_line,
        "totals_over_price":  over_price,
        "totals_under_price": under_price,
    }


# ---------------------------------------------------------------------------
# Gate parsing + application
# ---------------------------------------------------------------------------

def parse_model_gate(method_doc_text: str, kind: str):
    """
    Best-effort extraction of a model's OWN numeric gate cutoffs.

    To stay safe, this only accepts an explicit, machine-readable convention a
    method doc may embed, e.g. a line of the form:
        GATE_ML: 3u>=7.0 1u>=4.0 lean>=1.5
        GATE_TOTALS: 3u>=1.5 1u>=1.0 lean>=0.5
    Prose gates (free text) are intentionally NOT guessed -- mis-parsing a prose
    rule would mis-stake real money. When no structured line is present this
    returns None and the caller uses the documented fallback gate.

    kind: "ml" or "totals".
    Returns {"3u":x, "1u":y, "LEAN":z} or None.
    """
    tag = "GATE_ML" if kind == "ml" else "GATE_TOTALS"
    m = re.search(rf"{tag}\s*:\s*(.+)", method_doc_text)
    if not m:
        return None
    spec = m.group(1)
    out = {}
    for label, key in (("3u", "3u"), ("1u", "1u"), ("lean", "LEAN")):
        mm = re.search(rf"{label}\s*>?=?\s*([0-9]+\.?[0-9]*)", spec, flags=re.IGNORECASE)
        if mm:
            out[key] = float(mm.group(1))
    # Require all three cutoffs and monotonic ordering to trust it
    if len(out) == 3 and out["3u"] >= out["1u"] >= out["LEAN"]:
        return out
    return None


def apply_gate(edge: float, gate: dict) -> str:
    """
    Map a (non-negative) edge magnitude to a stake using lower-bound cutoffs.
    Returns one of: "3u", "1u", "LEAN", "PASS".
    """
    if edge >= gate["3u"]:
        return "3u"
    if edge >= gate["1u"]:
        return "1u"
    if edge >= gate["LEAN"]:
        return "LEAN"
    return "PASS"


def dispersion_demote(units: str, verdict: str) -> str:
    """
    Apply the model-emitted dispersion_verdict to a gate result.
      OK   -> unchanged
      CAP  -> 3u downgraded to 1u; 1u/LEAN/PASS unchanged
      PASS -> killed: always PASS
    """
    if verdict == "PASS":
        return "PASS"
    if verdict == "CAP" and units == "3u":
        return "1u"
    return units


# ---------------------------------------------------------------------------
# Method doc loader (for gate parsing)
# ---------------------------------------------------------------------------

def load_method_doc_text(model: str) -> str:
    """Read a model's method doc text, or '' if missing (forces fallback gate).

    Points at the v2 doc (flipped 2026-07-13). NOTE: no method doc, v1 or v2,
    has ever embedded the GATE_ML/GATE_TOTALS machine-readable convention
    parse_model_gate() looks for -- every model's Section 6/7 gate is prose,
    so gate_used has always resolved to "fallback" (FALLBACK_GATE_ML/TOTALS)
    for every model regardless of doc version. This flip is a correctness/
    consistency fix (pointing at the doc that's actually authoritative now),
    not a functional change -- see docs/OPEN_ITEMS.md if the prose-gate parser
    gap is ever closed.
    """
    p = PROJECT_ROOT / "docs" / "methods" / f"method_{model}_sim_v2.md"
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Method 2 — lineup gate wiring
# ---------------------------------------------------------------------------

def _load_method2_gate(model: str):
    """
    Dynamically load docs/methods/method2/lineup_gate_{model}_v2.py and return
    its lineup_gate() function, or None if the file is absent (e.g. glm HELD,
    gate not yet authored).  Never raises — caller logs the skip.
    """
    gate_path = (PROJECT_ROOT / "docs" / "methods" / "method2"
                 / f"lineup_gate_{model}_v2.py")
    if not gate_path.exists():
        return None
    try:
        spec = importlib.util.spec_from_file_location(f"_gate_m2_{model}", str(gate_path))
        mod  = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return getattr(mod, "lineup_gate", None)
    except Exception as exc:
        print(f"[M2 WARN]  {model} -- gate import failed: {exc}")
        return None


def _load_method2_bundle(sport: str, date: str):
    """
    Load results/{sport}/{date}/method2_bundle.json and return its 'stats' dict,
    or None if the file is absent.  Never raises.
    """
    bundle_path = PROJECT_ROOT / "results" / sport / date / "method2_bundle.json"
    if not bundle_path.exists():
        return None
    try:
        doc = json.loads(bundle_path.read_text(encoding="utf-8"))
        return doc.get("stats")
    except Exception as exc:
        print(f"[M2 WARN]  bundle load failed ({bundle_path.name}): {exc}")
        return None


def apply_method2(pick: dict, game: dict, model: str, sport: str, date: str) -> None:
    """
    Run the Method 2 lineup gate for one pick and append M2 fields to the pick dict
    in place.  Never raises — every failure path adds a no-demote fallback.

    Demote-only contract:
      M2 can only worsen (CAP/PASS) the tier dispersion already produced.
      lineup_verdict is the ONLY field from the gate that is uniform across all six
      active models (exactly OK/CAP/PASS).

    lineup_lean is opaque colour — never parsed, never branched on.  The audit
    (2026-06-30) found six completely different lean vocabularies:
      kimi keep/trim/abandon | chatgpt none/<side> | opus prose phrases |
      gemini stay/reduce_risk/abort | deepseek support/mild_concern/contradiction |
      qwen <raw method1_pick side>
    Log lineup_lean verbatim; do not key on it downstream.

    SHADOW_MODE (module constant, default True):
      True  -> post_m2 tier is computed but NOT applied; live tier is unchanged.
               post-mortem measures the would-be impact without betting on it.
      False -> demote is applied for real (flip only after post-mortem justifies it).
    """
    game_id = pick.get("game_id", "?")

    # 1. Locate gate (absent = glm HELD or gate not yet authored)
    lineup_gate_fn = _load_method2_gate(model)
    if lineup_gate_fn is None:
        print(f"[M2 SKIP]  {model} -- no v2 gate")
        return

    # 2. Locate bundle (gate must never fetch anything itself)
    stats = _load_method2_bundle(sport, date)
    if stats is None:
        print(f"[M2 SKIP]  {model} {game_id} -- no bundle for slate")
        return

    # 3. Assemble gate inputs
    lineups = game.get("lineups", {})        # confirmed lineup stored by watcher
    method1_pick_in = {
        "side":    pick.get("side"),
        "leg":     "ML",
        "tier":    pick.get("ml_units"),
        "model_p": pick.get("model_p"),
    }

    # 4. Call gate — fail-safe: any exception -> treat as OK (no demote).
    #    A broken gate must never lose a Method 1 pick.
    try:
        m2_result = lineup_gate_fn(game, lineups, stats, method1_pick_in)
    except Exception as exc:
        print(f"[M2 ERROR] {model} {game_id} -- {exc}")
        m2_result = {
            "game_id":        game_id,
            "lineup_verdict": "OK",
            "lineup_lean":    "error-fallback",
            "reason":         f"gate exception: {exc}",
            "data_coverage":  {},
        }

    lineup_verdict = m2_result.get("lineup_verdict", "OK")
    if lineup_verdict not in ("OK", "CAP", "PASS"):
        # Defensive: non-standard verdict treated as OK (fail-safe = no demote)
        print(f"[M2 WARN]  {model} {game_id} -- non-standard lineup_verdict "
              f"'{lineup_verdict}' -> OK")
        lineup_verdict = "OK"

    # 5. Compute hypothetical / live tiers.
    #    dispersion_verdict was already applied in build_pick(); the pick's current
    #    ml_units and totals_units are the pre-M2 tiers.
    #    post_m2 applies an additional lineup_verdict demotion on top.
    pre_ml  = pick.get("ml_units",     "PASS")
    pre_tot = pick.get("totals_units", "PASS")
    # dispersion_demote is a generic OK/CAP/PASS tier-demoter (named for its first caller);
    # reused here for lineup_verdict.  Sequential demotion on this ladder is order-invariant
    # and idempotent on killed tiers — verified 36/36 across disp × lineup × tier — so
    # applying it once more for lineup_verdict equals most_severe(disp,lineup)-then-demote-once.
    post_ml  = dispersion_demote(pre_ml,  lineup_verdict)
    post_tot = dispersion_demote(pre_tot, lineup_verdict)

    # 6. Shadow vs live: apply demotion only when SHADOW_MODE is False
    if not SHADOW_MODE:
        pick["ml_units"]     = post_ml
        pick["totals_units"] = post_tot

    # 7. Append M2 fields to the pick record.
    #
    #    lineup_lean: opaque colour, logged verbatim.  See docstring — do NOT parse
    #    or branch on this field downstream; use lineup_verdict instead.
    pick["m2_lineup_verdict"]  = lineup_verdict
    pick["m2_lineup_lean"]     = m2_result.get("lineup_lean", "")   # opaque — never parsed
    pick["m2_reason"]          = m2_result.get("reason", "")
    pick["m2_data_coverage"]   = m2_result.get("data_coverage", {})
    pick["m2_shadow_mode"]     = SHADOW_MODE
    pick["pre_m2_ml_units"]    = pre_ml
    pick["post_m2_ml_units"]   = post_ml
    pick["pre_m2_tot_units"]   = pre_tot
    pick["post_m2_tot_units"]  = post_tot

    mode_tag = "SHADOW" if SHADOW_MODE else "LIVE  "
    print(f"[M2 {mode_tag}] {model} {game_id} -- lineup_verdict={lineup_verdict} "
          f"ml:{pre_ml}->{post_ml} tot:{pre_tot}->{post_tot}")


# ---------------------------------------------------------------------------
# Pick assembly
# ---------------------------------------------------------------------------

def build_pick(game: dict, model: str, scenarios: list, verdict: str,
               math_out: dict, odds: dict) -> dict:
    """
    Assemble one pick row from validated scenarios + Layer B math + odds.
    Returns the pick dict (best_bet defaults False; set later across the slate).
    """
    away_abbr = (game.get("away") or {}).get("abbr")
    home_abbr = (game.get("home") or {}).get("abbr")
    game_id   = game.get("game_id")

    model_p = math_out["model_p"]   # P(team_a == away wins)

    # --- Moneyline edge ---
    ml_away, ml_home = odds["ml_away"], odds["ml_home"]
    implied_a = None
    side      = None
    ml_price  = None
    ml_edge   = 0.0

    if ml_away is not None and ml_home is not None:
        implied_a   = devig_two_way(ml_away, ml_home)
        team_a_edge = (model_p - implied_a) * 100.0          # pct points
        team_b_edge = -team_a_edge                            # exact negative
        if team_a_edge > 0:
            side, ml_price, ml_edge = "away", ml_away, team_a_edge
        elif team_a_edge < 0:
            side, ml_price, ml_edge = "home", ml_home, team_b_edge
        else:
            side, ml_price, ml_edge = None, None, 0.0

    # --- Totals edge ---
    ou_line     = odds["ou_line"]
    mean_total  = math_out["mean_total"]
    totals_side = None
    totals_edge = 0.0
    if ou_line is not None:
        totals_edge = mean_total - float(ou_line)            # + = over
        if totals_edge > 0:
            totals_side = "over"
        elif totals_edge < 0:
            totals_side = "under"

    # --- Gates (model's own if parseable, else fallback) ---
    doc_text  = load_method_doc_text(model)
    ml_gate   = parse_model_gate(doc_text, "ml")
    tot_gate  = parse_model_gate(doc_text, "totals")
    gate_used = "model" if (ml_gate and tot_gate) else "fallback"
    ml_gate   = ml_gate  or FALLBACK_GATE_ML
    tot_gate  = tot_gate or FALLBACK_GATE_TOTALS

    ml_units     = apply_gate(abs(ml_edge), ml_gate) if side else "PASS"
    totals_units = apply_gate(abs(totals_edge), tot_gate) if totals_side else "PASS"

    # --- Dispersion demotion (code obeys the model's verdict) ---
    ml_units     = dispersion_demote(ml_units, verdict)
    totals_units = dispersion_demote(totals_units, verdict)

    return {
        "ts_fired_utc":       now_utc_iso(),
        "slate_date":         game.get("date_et"),
        "game_id":            game_id,
        "model":              model,
        "away":               away_abbr,
        "home":               home_abbr,
        "side":               side,
        "ml_price":           ml_price,
        "ml_units":           ml_units,
        "ml_edge":            round(ml_edge, 3),
        "model_p":            round(model_p, 4),
        "implied_p":          round(implied_a, 4) if implied_a is not None else None,
        "winshare":           math_out["winshare"],
        "totals_side":        totals_side,
        "totals_line":        float(ou_line) if ou_line is not None else None,
        "totals_over_price":  odds.get("totals_over_price"),
        "totals_under_price": odds.get("totals_under_price"),
        "totals_units":       totals_units,
        "totals_edge":        round(totals_edge, 3),
        "mean_total":         round(mean_total, 3),
        "total_sd":           round(math_out["total_sd"], 3),
        "dispersion_verdict": verdict,
        "best_bet":           False,
        "gate_used":          gate_used,
    }


# ---------------------------------------------------------------------------
# picks.json append + best-bet designation
# ---------------------------------------------------------------------------

def load_picks(picks_path: Path) -> list:
    """Load existing picks.json (list of pick rows), or [] if absent."""
    if not picks_path.exists():
        return []
    try:
        return json.loads(picks_path.read_text(encoding="utf-8"))
    except Exception:
        return []


def recompute_best_bet(picks: list) -> str:
    """
    Designate exactly one best bet across all picks for the slate:
    the highest-conviction 3u pick by edge magnitude (ML or totals leg).

    NOTE (Option B): the runner does not track the watcher's clusters, so
    "best bet per cluster" is implemented as one best bet per sport+date --
    the single largest-edge 3u play. Returns a short status string for logging.

    Mutates picks in place (sets best_bet flags).
    """
    best_idx  = None
    best_edge = -1.0
    for i, p in enumerate(picks):
        # Candidate conviction = the larger 3u leg's edge, if any leg is 3u
        cand = -1.0
        if p.get("ml_units") == "3u":
            cand = max(cand, abs(p.get("ml_edge") or 0.0))
        if p.get("totals_units") == "3u":
            cand = max(cand, abs(p.get("totals_edge") or 0.0))
        if cand > best_edge:
            best_edge, best_idx = cand, i

    # Reset all, then set the winner (if any 3u pick exists)
    for p in picks:
        p["best_bet"] = False

    if best_idx is None or best_edge < 0:
        return "no best bet this cluster (no 3u picks)"

    picks[best_idx]["best_bet"] = True
    bp = picks[best_idx]
    return f"best bet -> {bp['model']} {bp['game_id']} (edge {best_edge:.2f})"


# ---------------------------------------------------------------------------
# Raw response writer (always written, parse success or fail)
# ---------------------------------------------------------------------------

def write_raw(daily_dir: Path, game_id: str, model: str, text: str) -> Path:
    """Write the raw model response to {game_id}/{model}_raw.txt (UTF-8)."""
    out_dir = daily_dir / game_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{model}_raw.txt"
    out_path.write_text(text or "", encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def discover_prompts(daily_dir: Path, only_model: str = None) -> list:
    """
    Find all {game_id}/{model}_prompt.txt files under daily/{sport}/{date}/.
    Returns list of (game_id, model, path), optionally filtered to one model.
    """
    found = []
    if not daily_dir.exists():
        return found
    for prompt_path in daily_dir.glob("*/*_prompt.txt"):
        game_id = prompt_path.parent.name
        model   = prompt_path.name[:-len("_prompt.txt")]
        if only_model and model != only_model:
            continue
        found.append((game_id, model, prompt_path))
    return found


# ---------------------------------------------------------------------------
# Process one prompt file end to end
# ---------------------------------------------------------------------------

def process_one(game_id: str, model: str, prompt_path: Path,
                games_by_id: dict, daily_dir: Path, picks_path: Path,
                processed_path: Path, processed_doc: dict,
                dry_run: bool, sport: str = "mlb", date: str = "") -> bool:
    """
    Run the full pipeline for one game+model. Returns True if a pick was logged
    (or would be, in dry-run), False on skip/fail.
    """
    game = games_by_id.get(game_id)
    if not game:
        print(f"[PARSE FAIL] {model} {game_id} -- game_id not in games.json")
        mark_failed(processed_path, processed_doc, game_id, model)
        return False

    # --- Obtain the model response text ---
    raw_path = daily_dir / game_id / f"{model}_raw.txt"

    if dry_run:
        # Dry-run never calls APIs. Parse a previously-saved raw response if one
        # exists; otherwise there's nothing to compute and we just report intent.
        if raw_path.exists():
            response_text = raw_path.read_text(encoding="utf-8")
            print(f"[DRY-RUN]  {model} {game_id} -- parsing saved raw "
                  f"({len(response_text)} chars), no API call")
        else:
            print(f"[DRY-RUN]  {model} {game_id} -- would call API "
                  f"(no saved raw to parse)")
            return False
    else:
        # Live: read the assembled prompt, call the API, save raw ALWAYS
        try:
            system, user = read_prompt_file(prompt_path)
        except Exception as e:
            print(f"[PARSE FAIL] {model} {game_id} -- prompt file: {e}")
            mark_failed(processed_path, processed_doc, game_id, model)
            return False

        print(f"[API CALL] {model} {game_id} -- calling API")
        try:
            response_text = dispatch_model(model, system, user)
        except Exception as e:
            print(f"[API ERROR] {model} {game_id} -- {e}")
            # Persist whatever we know; mark failed and continue
            write_raw(daily_dir, game_id, model, f"API ERROR: {e}")
            mark_failed(processed_path, processed_doc, game_id, model)
            return False

        write_raw(daily_dir, game_id, model, response_text)
        print(f"[API OK]   {model} {game_id} -- response received "
              f"({len(response_text)} chars)")

    # --- Parse + validate (Layer B contract) ---
    try:
        obj                  = extract_scenario_json(response_text)
        scenarios, warnings  = validate_contract(obj, game_id)
        verdict              = obj["dispersion_verdict"]
    except Exception as e:
        print(f"[PARSE FAIL] {model} {game_id} -- {e}")
        if not dry_run:
            mark_failed(processed_path, processed_doc, game_id, model)
        return False

    # Non-fatal contract notes (normalize/cosmetic) -- the pick still stands.
    for w in warnings:
        print(f"[WARN]     {model} {game_id} -- {w}")

    print(f"[PARSE OK] {model} {game_id} -- {len(scenarios)} scenarios, "
          f"dispersion={verdict}")

    # --- Layer B math ---
    try:
        math_out = layer_b_math(scenarios)
    except Exception as e:
        print(f"[PARSE FAIL] {model} {game_id} -- math: {e}")
        if not dry_run:
            mark_failed(processed_path, processed_doc, game_id, model)
        return False

    print(f"[MATH]     {model} {game_id} -- model_p={math_out['model_p']:.4f} "
          f"mean_total={math_out['mean_total']:.3f} sd={math_out['total_sd']:.3f}")

    # --- Edge + gate + pick assembly ---
    odds = read_best_odds(game)
    pick = build_pick(game, model, scenarios, verdict, math_out, odds)

    # --- Method 2 lineup gate (demote-only; shadow mode by default) ---
    # apply_method2 appends m2_* fields and pre/post_m2_*_units to the pick dict.
    # In SHADOW_MODE (True by default) the live tiers are unchanged; post_m2 is
    # hypothetical only.  glm (no v2 gate) and missing bundle both skip cleanly.
    apply_method2(pick, game, model, sport, date)

    # --- Log the pick line ---
    print(f"[PICK]     {model} {game_id} -- "
          f"ML {pick['side']} {pick['ml_units']} edge={pick['ml_edge']}% "
          f"({pick['gate_used']} gate) | "
          f"total {pick['totals_side']} {pick['totals_units']} "
          f"edge={pick['totals_edge']}")

    if dry_run:
        print(f"[DRY-RUN]  {model} {game_id} -- would append pick (no write)")
        return True

    # --- Append to picks.json + recompute best bet, atomically ---
    picks = load_picks(picks_path)
    # Replace any prior row for this game+model (idempotent re-runs)
    picks = [p for p in picks
             if not (p.get("game_id") == game_id and p.get("model") == model)]
    picks.append(pick)
    status = recompute_best_bet(picks)
    save_json_atomic(picks_path, picks)

    if pick["best_bet"]:
        print(f"[BEST BET] {model} {game_id} -- designated best bet")
    print(f"           {status}")

    mark_processed(processed_path, processed_doc, game_id, model)
    return True


# ---------------------------------------------------------------------------
# Main poll loop
# ---------------------------------------------------------------------------

def run_picks(sport: str, date: str, only_model: str,
              poll_secs: int, dry_run: bool) -> None:
    daily_dir      = PROJECT_ROOT / "daily" / sport / date
    games_path     = PROJECT_ROOT / "data"  / sport / date / "games.json"
    picks_path     = PROJECT_ROOT / "picks" / sport / date / "picks.json"
    processed_path = daily_dir / "_processed.json"

    mode = "  *** DRY-RUN -- no API calls, no pick writes ***" if dry_run else ""
    print(f"\n{'='*60}")
    print(f"  RUN PICKS  {sport.upper()}  {date}")
    print(f"  Poll: {poll_secs}s" + (f"  |  Model filter: {only_model}" if only_model else ""))
    if mode:
        print(mode)
    print(f"{'='*60}\n")

    # Load games.json once per cycle (odds can update; re-read each loop)
    if not games_path.exists():
        print(f"[WARN] games.json not found at {games_path} -- edges need it.")

    processed_doc = load_processed(processed_path)
    print(f"[STARTUP] processed={len(processed_doc['processed'])} "
          f"failed={len(processed_doc['failed'])}\n")

    idle_cycles = 0
    tick = 0

    while True:
        tick += 1
        ts = now_utc_iso()

        # Re-load games.json each cycle (fresh odds)
        games = []
        if games_path.exists():
            try:
                games = json.loads(games_path.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"[WARN] could not parse games.json: {e}")
        games_by_id = {g["game_id"]: g for g in games}

        # Discover prompt files
        prompts = discover_prompts(daily_dir, only_model)
        unprocessed = [(gid, m, p) for (gid, m, p) in prompts
                       if not is_done(processed_doc, gid, m)]

        print(f"[SCAN]     {ts} -- {len(prompts)} prompt files found, "
              f"{len(unprocessed)} unprocessed")

        if not unprocessed:
            idle_cycles += 1
            if idle_cycles >= IDLE_CYCLES_BEFORE_EXIT:
                print(f"\n{'='*60}")
                print(f"  RUN PICKS COMPLETE  {sport.upper()}  {date}")
                print(f"  Processed: {len(processed_doc['processed'])}  "
                      f"Failed: {len(processed_doc['failed'])}")
                print(f"  ({IDLE_CYCLES_BEFORE_EXIT} idle cycles, no new prompts)")
                print(f"{'='*60}\n")
                return
            # In dry-run we don't want to spin 5x on the same empty set -- exit faster
            if dry_run:
                print(f"  [DRY-RUN] nothing unprocessed -- exiting")
                return
            time.sleep(poll_secs)
            continue

        # Found work -> reset idle counter
        idle_cycles = 0

        for game_id, model, prompt_path in unprocessed:
            try:
                process_one(
                    game_id=game_id, model=model, prompt_path=prompt_path,
                    games_by_id=games_by_id, daily_dir=daily_dir,
                    picks_path=picks_path, processed_path=processed_path,
                    processed_doc=processed_doc, dry_run=dry_run,
                    sport=sport, date=date,
                )
            except Exception as e:
                # A single bad file must never kill the runner
                print(f"[API ERROR] {model} {game_id} -- unexpected: {e}")
                if not dry_run:
                    mark_failed(processed_path, processed_doc, game_id, model)

        # In dry-run, one pass over the discovered files is enough
        if dry_run:
            print(f"\n[DRY-RUN] single pass complete -- exiting")
            return

        time.sleep(poll_secs)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Parser/runner -- processes assembled prompts into logged picks"
    )
    parser.add_argument("--date", required=True,
                        help="Slate date YYYY-MM-DD (US Eastern). Required.")
    parser.add_argument("--sport", default="mlb", help="Sport (default: mlb)")
    parser.add_argument("--model", default=None,
                        help="Run one model only (omit = all models)")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                        help="Parse + math only; no API calls, no pick writes")
    parser.add_argument("--poll-interval", dest="poll_interval", type=int, default=30,
                        help="Seconds between scans (default: 30)")
    args = parser.parse_args()

    try:
        run_picks(
            sport      = args.sport,
            date       = args.date,
            only_model = args.model,
            poll_secs  = args.poll_interval,
            dry_run    = args.dry_run,
        )
    except KeyboardInterrupt:
        print("\n[SHUTDOWN] runner stopped")
        sys.exit(0)
