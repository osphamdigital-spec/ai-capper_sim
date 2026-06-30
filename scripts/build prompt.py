"""
build_prompt.py  —  AI CAPPER SIM, build step 3 (JIT single-fire)

Responsibility (Layer B plumbing, no analytical logic lives here):
  1. Load the fixed system contract  (SCHEMA_CONTRACT.md)
  2. Load the model's OWN method doc  (method_{model}_sim_v1.md, read fresh from
     disk every fire so a version promotion takes effect with no code change)
  3. Load the fire-time game data     (a JSON file matching INPUT_CONTRACT.md)
  4. Assemble system + user prompts
  5. Dispatch to that model's API, return the raw response text for the parser

Design rules honored here:
  - Sport and date are NEVER hardcoded — they arrive inside the game JSON.
  - No house methodology: this file injects each model's doc verbatim and does
    not interpret, score, or aggregate anything. Math is the parser's job.
  - assemble_prompt() is pure (no network) so it can be unit-tested and inspected
    before a single API call is ever made.
  - The SYSTEM_PREAMBLE below mirrors INPUT_CONTRACT.md v1 exactly: available-flag
    honesty, rookie/debut baseline, and raw bullpen-innings (NOT rest_state).
"""

from __future__ import annotations

import json
import os
from pathlib import Path


# --------------------------------------------------------------------------- #
# Paths. Kept as module constants so a different machine overrides them once.
# (LEARNINGS.md: paths are machine-specific — set them in one place.)
# --------------------------------------------------------------------------- #
PROJECT_ROOT = Path(__file__).resolve().parent.parent          # scripts/ -> repo root
SCHEMA_CONTRACT_PATH = PROJECT_ROOT / "docs" / "SCHEMA CONTRACT.md"
METHODS_DIR = PROJECT_ROOT / "docs" / "methods"               # method_{model}_sim_v1.md live here


# --------------------------------------------------------------------------- #
# The honesty + fallback preamble required by INPUT_CONTRACT.md.
# INPUT_CONTRACT states the model must be *instructed in the system prompt* to
# (a) treat any block flagged available:false as neutral, (b) treat a debut
# starter (gs:0/ip:0) as a league-average baseline rather than reading the zeros,
# and (c) treat bullpen_ip_last_3d/7d as raw innings, applying its own thresholds.
# SCHEMA_CONTRACT.md carries none of these, so we inject them here. If you'd rather
# they live permanently in SCHEMA_CONTRACT.md, move this text there and delete the
# constant — assemble_prompt() will still work either way.
# --------------------------------------------------------------------------- #
SYSTEM_PREAMBLE = (
    "DATA HONESTY RULE: Some data blocks carry an \"available\" flag. When "
    "available is false (or a block is absent), treat that factor as NEUTRAL. "
    "Do not invent, estimate, or hallucinate a value for it. Missing weather is "
    "calm/neutral; a missing vs_hand split means fall back to the team's overall "
    "offense line (team_woba / team_iso); a missing/unavailable bullpen means "
    "treat relief workload as normal.\n\n"
    "BULLPEN WORKLOAD RULE: bullpen_ip_last_3d and bullpen_ip_last_7d are raw "
    "relief innings, NOT fatigue buckets. Apply your own fatigue thresholds per "
    "your method doc — the contract does not pre-judge what counts as depleted.\n\n"
    "ROOKIE / DEBUT STARTER RULE: A starter with gs:0 and ip:0 (rate stats 0 or "
    "null) is making an MLB debut or has no reconstructable history. Do NOT read "
    "the zeros as a real stat line. Treat such a starter as a LEAGUE-AVERAGE "
    "starting pitcher and widen your scenario dispersion to reflect the genuine "
    "uncertainty of an unproven arm."
)


def _read_text(path: Path) -> str:
    """Read a UTF-8 text file, failing loudly if it's missing."""
    if not path.exists():
        raise FileNotFoundError(f"Required file not found: {path}")
    # UTF-8 throughout (LEARNINGS.md: UTF-8 is fine in file I/O; only print() is cp1252-limited)
    return path.read_text(encoding="utf-8")


def _method_doc_path(model: str) -> Path:
    """Locate a model's self-authored method doc. Read fresh on every fire."""
    return METHODS_DIR / f"method_{model}_sim_v1.md"


def assemble_prompt(model: str, game_json_path: str | Path) -> dict:
    """
    Build the system and user prompts for one model + one game. Pure function:
    no network, no side effects beyond reading files. Returns a dict so it can be
    inspected or asserted on before anything is fired.

    Args:
        model:           roster name, e.g. "opus", "kimi", "glm"
        game_json_path:  path to a fire-time game JSON matching INPUT_CONTRACT.md

    Returns:
        {
          "model":     <str>,
          "game_id":   <str from the game JSON>,
          "system":    <system prompt string>,
          "user":      <user prompt string>,
        }
    """
    game_json_path = Path(game_json_path)

    # --- Load the three inputs -------------------------------------------- #
    schema_contract = _read_text(SCHEMA_CONTRACT_PATH)
    method_doc = _read_text(_method_doc_path(model))
    game_raw = _read_text(game_json_path)

    # Parse the game JSON so we can (a) echo game_id back, (b) fail fast if the
    # file is malformed before we ever spend an API call on it.
    game = json.loads(game_raw)
    game_id = game.get("game_id")
    if not game_id:
        raise ValueError(f"Game JSON {game_json_path} is missing 'game_id'.")

    # --- System prompt: fixed contract + honesty/fallback preamble -------- #
    # SCHEMA_CONTRACT is the same for every model (the parser-compatible output
    # spec + the "don't compute aggregates yourself" instruction). The preamble
    # is appended so the model degrades honestly on missing data, handles debut
    # starters with a league-average baseline, and reads bullpen IP as raw innings.
    system_prompt = f"{schema_contract}\n\n{SYSTEM_PREAMBLE}"

    # --- User prompt: the model's own method doc + this game's data ------- #
    # The method doc carries ALL analytical logic (scenario count, weighting,
    # edge gate, FLB, dispersion thresholds). It is injected verbatim so each
    # model behaves as its own trading desk. Game data follows, clearly fenced.
    user_prompt = (
        "Your handicapping method (author's own, follow it exactly):\n\n"
        f"{method_doc}\n\n"
        "--- FIRE-TIME GAME DATA (per INPUT_CONTRACT) ---\n"
        "```json\n"
        f"{json.dumps(game, indent=2)}\n"
        "```\n\n"
        f"Produce your weighted scenario table and dispersion_verdict for game "
        f"{game_id}, ending with the JSON block exactly as the output format "
        f"specifies."
    )

    return {
        "model": model,
        "game_id": game_id,
        "system": system_prompt,
        "user": user_prompt,
    }


# --------------------------------------------------------------------------- #
# TRANSPORT SEAM — native per-provider SDKs (decision: 2026-06-30).
#
# This is the ONLY part that touches the network. Deliberately isolated so
# assemble_prompt() can be tested with zero API access.
#
# Web search is OFF for all models (project rule).
# GLM is stubbed — API params not yet confirmed (see OPEN_ITEMS.md).
# Patterns mirror scripts/run_picks.py:dispatch_model() exactly.
# --------------------------------------------------------------------------- #

def _env(key: str, fallback: str | None = None) -> str | None:
    """Read an env var from the environment (loaded from .env by the caller)."""
    return os.getenv(key, fallback)


def _call_openai_compat(
    base_url: str | None,
    api_key_env: str,
    model_id: str,
    system: str,
    user: str,
    max_tokens: int,
    extra_body: dict | None = None,
) -> str:
    """OpenAI-compatible Chat Completions call. Used by chatgpt, gemini, deepseek, qwen."""
    from openai import OpenAI
    key = _env(api_key_env)
    if not key:
        raise ValueError(f"Missing env var {api_key_env}")
    kwargs: dict = dict(base_url=base_url) if base_url else {}
    client = OpenAI(api_key=key, **kwargs)
    call_kwargs: dict = dict(
        model=model_id,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        max_tokens=max_tokens,
    )
    if extra_body:
        call_kwargs["extra_body"] = extra_body
    resp = client.chat.completions.create(**call_kwargs)
    text = resp.choices[0].message.content
    if not text or not text.strip():
        raise ValueError(f"Empty response from {model_id} (finish_reason={resp.choices[0].finish_reason})")
    return text


def _call_kimi(system: str, user: str) -> str:
    """Kimi (Moonshot AI) streaming call. Streaming is required — non-streaming times out."""
    from openai import OpenAI
    key = _env("MOONSHOT_API_KEY")
    if not key:
        raise ValueError("Missing env var MOONSHOT_API_KEY")
    client = OpenAI(api_key=key, base_url="https://api.moonshot.ai/v1")
    chunks = []
    stream = client.chat.completions.create(
        model=_env("KIMI_MODEL", "kimi-k2.6"),
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        max_tokens=64000,
        stream=True,
        stream_options={"include_usage": True},
    )
    for chunk in stream:
        if chunk.choices:
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None):
                chunks.append(delta.content)
    text = "".join(chunks).strip()
    if not text:
        raise ValueError("Empty content from kimi (reasoning may have consumed token budget)")
    return text


def _call_anthropic(model_id: str, system: str, user: str, max_tokens: int) -> str:
    """Native Anthropic SDK call. Required for opus (enables prompt caching)."""
    import anthropic
    key = _env("CLAUDE_API_KEY") or _env("ANTHROPIC_API_KEY")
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


def _dispatch(model: str, system: str, user: str) -> str:
    """Route to the correct provider by roster name. Returns raw response text."""
    if model == "kimi":
        return _call_kimi(system, user)

    if model == "chatgpt":
        return _call_openai_compat(
            base_url=None, api_key_env="OPENAI_API_KEY",
            model_id=_env("CHATGPT_MODEL", "gpt-4o"),
            system=system, user=user, max_tokens=16000,
        )

    if model == "opus":
        return _call_anthropic(
            model_id=_env("OPUS_MODEL", "claude-opus-4-8"),
            system=system, user=user, max_tokens=16000,
        )

    if model == "gemini":
        return _call_openai_compat(
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            api_key_env="GEMINI_API_KEY",
            model_id=_env("GEMINI_MODEL", "gemini-3.5-flash"),
            system=system, user=user, max_tokens=16000,
        )

    if model == "deepseek":
        return _call_openai_compat(
            base_url="https://api.deepseek.com", api_key_env="DEEPSEEK_API_KEY",
            model_id=_env("DEEPSEEK_MODEL", "deepseek-v4-pro"),
            system=system, user=user, max_tokens=32000,
            extra_body={"thinking": {"type": "enabled"}},
        )

    if model == "qwen":
        return _call_openai_compat(
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            api_key_env="DASHSCOPE_API_KEY",
            model_id=_env("QWEN_MODEL", "qwen3.7-max"),
            system=system, user=user, max_tokens=16000,
            extra_body={"enable_thinking": True},
        )

    if model == "glm":
        raise NotImplementedError(
            "GLM API not yet configured — see OPEN_ITEMS.md. "
            "Confirm GLM_API_KEY, base_url, model_id, max_tokens, and thinking params first."
        )

    raise ValueError(
        f"Unknown model '{model}'. Active roster: kimi, chatgpt, opus, gemini, deepseek, qwen, glm."
    )


def fire(model: str, game_json_path: str | Path) -> str:
    """
    Assemble the prompt and call the model's API. Returns the RAW response text.
    The parser (step 5) is responsible for extracting the JSON block — this
    function never parses or scores anything.
    """
    prompt = assemble_prompt(model, game_json_path)  # validates files before any API spend
    return _dispatch(model, prompt["system"], prompt["user"])


# --------------------------------------------------------------------------- #
# CLI entrypoint.
#
# Inspect only (no API spend — default):
#   python "build prompt.py" opus path/to/game.json
#
# Inspect + fire (costs one API call, prints raw response):
#   python "build prompt.py" opus path/to/game.json --fire
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import sys
    # LEARNINGS.md: Windows cp1252 breaks print() on Unicode — force UTF-8 for console output.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")

    args = sys.argv[1:]
    do_fire = "--fire" in args
    args = [a for a in args if a != "--fire"]

    if len(args) != 2:
        print("usage: python \"build prompt.py\" <model> <game_json_path> [--fire]")
        sys.exit(1)

    model_arg, game_path_arg = args[0], args[1]

    out = assemble_prompt(model_arg, game_path_arg)
    print("=" * 70)
    print(f"MODEL: {out['model']}   GAME: {out['game_id']}")
    print("=" * 70)
    print("\n----- SYSTEM PROMPT -----\n")
    print(out["system"])
    print("\n----- USER PROMPT -----\n")
    print(out["user"])

    if do_fire:
        print("\n" + "=" * 70)
        print("FIRING — calling API now...")
        print("=" * 70 + "\n")
        raw = fire(model_arg, game_path_arg)
        print(raw)
