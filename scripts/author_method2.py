#!/usr/bin/env python
"""
scripts/author_method2.py  --  Method 2 gate + manifest authoring orchestrator.

Fires each active model's API asking it to author:
  1. lineup_gate_{model}_v1.py  -- deterministic Python gate (stdlib only, no I/O)
  2. manifest_{model}_v1.json   -- data-source declaration

System prompt: the gate contract (what the gate must do, signature, demote-only rule).
User prompt per model: that model's existing method_{model}_sim_v1.md so the gate
  thresholds match its analytical philosophy.

Verification after each response (trusts nothing self-reported):
  - ast.parse the saved .py
  - json.loads + schema check the manifest
  - subprocess run of the gate's self-test block

Usage:
    py -3.12 scripts/author_method2.py                   # all 6 active models
    py -3.12 scripts/author_method2.py --model deepseek  # one model only
    py -3.12 scripts/author_method2.py --force           # re-fire even if files exist

Writes (never commits):
    docs/methods/method2/lineup_gate_{model}_v1.py
    docs/methods/method2/manifest_{model}_v1.json
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).parent.parent
METHOD2_DIR = ROOT / "docs" / "methods" / "method2"
METHODS_DIR = ROOT / "docs" / "methods"
load_dotenv(ROOT / ".env")

# ---------------------------------------------------------------------------
# Active models for this prompt (glm HELD -- API not yet configured)
# ---------------------------------------------------------------------------
ACTIVE_MODELS = ["kimi", "chatgpt", "opus", "gemini", "deepseek", "qwen"]

# ---------------------------------------------------------------------------
# System prompt -- the gate contract handed to every model
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
You are authoring a deterministic Python gate plus a data manifest. The gate runs \
locally after confirmed lineups release and can ONLY reduce conviction on a pick \
another engine already made -- never create, flip, or promote one.

Manifest first. Declare every data source and field you want, drawn freely from: \
the MLB Stats API, Baseball Savant, or the static files listed below -- any combination, \
your choice. Format exactly:
{"sources":[{"name":"<label>","origin":"mlb_api"|"savant"|"static","fields":["field1","field2"],"grain":"team"|"player","static_file":"<filename if static>"}]}
You will NOT fetch this yourself -- a separate house fetch step pulls everything in \
your manifest pregame, by team, and hands your gate a frozen stats dict keyed by \
your source names. Only declare what you'll actually read.

Gate function. Signature exactly:
  def lineup_gate(game, lineups, stats, method1_pick) -> dict
returning exactly: {game_id, lineup_verdict, lineup_lean, reason}
(Renaming any key loses the gate.)

OK = lineup supports or doesn't contradict method1_pick.side.
CAP = mild lineup-driven concern.
PASS = lineup contradicts the side.
You own the thresholds; document them in a header comment.
Verdict can only DEMOTE (OK -> CAP -> PASS); never promote.

RUNNABLE_CODE only. Read only the stats dict and the call arguments. \
No network, no API, no file I/O, no randomness -- fully deterministic and replayable. \
stdlib only.

lineups = {team_a:[{slot,name,pos,bat_hand}], team_b:[...]}, 9 ordered each.
method1_pick = {side, leg:"ML", tier, model_p}.
Reference only fields your manifest declared; treat any missing field/file as \
NEUTRAL -> return OK, never invent.

Your edge is divergence team-level stats can't see: platoon stacks vs the listed \
starter's hand, a resting regular (lineup_tracker INJ/DNP/IL), bullpen fatigue, \
construction changes. Agreement is the common case -> OK. Reserve CAP/PASS for real \
lineup-driven contradiction.

Include a self-test: 3+ fixtures (clear-confirm / mild-concern / contradict) printing \
the returned dict, ASCII-only. The self-test MUST run when the file is executed \
directly (if __name__ == "__main__": block).

DATA-SOURCE CATALOG (available static files -- origin="static"):
  park_factors_all.txt      -- Park Factors all conditions; cols: Park Factor, wOBAcon,
                               xwOBAcon, BACON, HardHit%, R, H, HR, BB, SO (2025-2026)
  park_factors_roof_closed.txt -- Same but roof-closed games only (retractable domes)
  pitchers_xfip_siera.txt   -- xFIP, SIERA, K/9, BB/9, K-BB%, IP, gmLI, Stuff+ per pitcher
  splits_home.txt           -- Batter splits home: BB%, AVG, OBP, wRC+, PA, K%, SLG, wOBA, OPS
  splits_away.txt           -- Batter splits away: same columns
  splits_vs_LHP.txt         -- Batter splits vs LHP: same columns
  splits_vs_RHP.txt         -- Batter splits vs RHP: same columns
  Bullpen.txt               -- Reliever appearances last 6 days + season ERA/IP/K%/BB%/SwStr%
  lineup_tracker.txt        -- Per-player batting slot per game-date; flags INJ/DNP/IL/AAA/SUSP
  team_barrels.txt          -- Team Barrel%, HardHit%, GB%, FB%, Pull%, avg Launch Angle
  pitchers_last14.txt       -- Starter recent form: xFIP, SIERA, K/9, BB/9, LD%/GB%/FB% (14d)
  pitchers_season_ld_gb_fb.txt -- Full-season version of above batted-ball profile

Live sources (origin="mlb_api" or "savant") also available -- declare if you use them.

OUTPUT FORMAT: return your answer in exactly two fenced blocks, in this order:
1. ```json  ...  ``` -- your manifest
2. ```python  ...  ``` -- your complete gate file (manifest header comment + function + self-test)
No prose between or after the blocks.\
"""

# ---------------------------------------------------------------------------
# Per-model user prompt: method doc + reminder about self-test
# ---------------------------------------------------------------------------
def build_user_prompt(model: str) -> str:
    path = METHODS_DIR / f"method_{model}_sim_v1.md"
    method_doc = path.read_text(encoding="utf-8") if path.exists() else "(method doc not found)"
    return (
        "Below is my existing Method 1 document. "
        "Use it so your lineup gate thresholds and data-source choices align with "
        "my existing desk philosophy -- if my method bets underdogs, your gate "
        "should not be calibrated to protect only favorites, etc.\n\n"
        f"{method_doc}"
    )

# ---------------------------------------------------------------------------
# API callers -- system + user split for all providers
# ---------------------------------------------------------------------------
def _env(key, fallback=None):
    return os.getenv(key, fallback)


def call_kimi(system: str, user: str) -> str:
    from openai import OpenAI
    key = os.getenv("MOONSHOT_API_KEY")
    if not key:
        raise ValueError("Missing MOONSHOT_API_KEY")
    model_id = _env("KIMI_MODEL", "kimi-k2.6")
    client = OpenAI(api_key=key, base_url="https://api.moonshot.ai/v1")
    chunks = []
    stream = client.chat.completions.create(
        model=model_id,
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
        max_tokens=32000,
        stream=True,
        stream_options={"include_usage": True},
    )
    for chunk in stream:
        if chunk.choices:
            delta = chunk.choices[0].delta
            if hasattr(delta, "content") and delta.content:
                chunks.append(delta.content)
    text = "".join(chunks).strip()
    if not text:
        raise ValueError("kimi: empty content (reasoning may have consumed budget)")
    return text


def call_openai_compat(base_url, api_key_env, model_id, label,
                       system: str, user: str,
                       max_tokens=16000, extra_body=None,
                       use_completion_tokens=False) -> str:
    from openai import OpenAI
    key = os.getenv(api_key_env)
    if not key:
        raise ValueError(f"Missing {api_key_env}")
    client = OpenAI(api_key=key, **({} if not base_url else {"base_url": base_url}))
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
    text = (resp.choices[0].message.content or "").strip()
    if not text:
        raise ValueError(f"{label}: empty response (finish={resp.choices[0].finish_reason})")
    if resp.usage:
        u = resp.usage
        parts = []
        if hasattr(u, "prompt_tokens"):     parts.append(f"prompt={u.prompt_tokens}")
        if hasattr(u, "completion_tokens"): parts.append(f"completion={u.completion_tokens}")
        if getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", None):
            parts.append(f"reasoning={u.completion_tokens_details.reasoning_tokens}")
        if hasattr(u, "total_tokens"):      parts.append(f"total={u.total_tokens}")
        print(f"  [{label}] tokens: {', '.join(parts)}")
    return text


def call_anthropic(model_id: str, system: str, user: str, max_tokens=16000) -> str:
    import anthropic
    key = os.getenv("CLAUDE_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("Missing CLAUDE_API_KEY or ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=model_id,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    text = msg.content[0].text.strip()
    if msg.usage:
        print(f"  [opus] tokens: input={msg.usage.input_tokens} output={msg.usage.output_tokens}")
    return text


def dispatch(model: str, system: str, user: str) -> str:
    """Route to the correct provider; return raw response text."""
    if model == "kimi":
        return call_kimi(system, user)
    if model == "chatgpt":
        return call_openai_compat(
            base_url=None, api_key_env="OPENAI_API_KEY",
            model_id=_env("CHATGPT_MODEL", "gpt-4.1"),
            label="chatgpt", system=system, user=user,
            max_tokens=32000,
            use_completion_tokens=True,
            extra_body={"reasoning_effort": "medium"},
        )
    if model == "opus":
        return call_anthropic(
            model_id=_env("OPUS_MODEL", "claude-opus-4-8"),
            system=system, user=user, max_tokens=16000,
        )
    if model == "gemini":
        return call_openai_compat(
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            api_key_env="GEMINI_API_KEY",
            model_id=_env("GEMINI_MODEL", "gemini-2.5-flash"),
            label="gemini", system=system, user=user, max_tokens=16000,
        )
    if model == "deepseek":
        return call_openai_compat(
            base_url="https://api.deepseek.com",
            api_key_env="DEEPSEEK_API_KEY",
            model_id=_env("DEEPSEEK_MODEL", "deepseek-v3"),
            label="deepseek", system=system, user=user, max_tokens=16000,
        )
    if model == "qwen":
        return call_openai_compat(
            base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            api_key_env="DASHSCOPE_API_KEY",
            model_id=_env("QWEN_MODEL", "qwen-plus"),
            label="qwen", system=system, user=user, max_tokens=16000,
            extra_body={"enable_thinking": True},
        )
    raise ValueError(f"No dispatch configured for '{model}' (glm is HELD)")

# ---------------------------------------------------------------------------
# Response parsing -- extract first ```json and ```python fenced blocks
# ---------------------------------------------------------------------------
FENCE_RE = re.compile(r"```(\w+)\s*\n(.*?)```", re.DOTALL)

def extract_blocks(text: str) -> tuple[str | None, str | None]:
    """Return (json_text, python_text) from the first matching fenced blocks."""
    json_block = python_block = None
    for m in FENCE_RE.finditer(text):
        lang = m.group(1).lower()
        body = m.group(2)
        if lang == "json" and json_block is None:
            json_block = body.strip()
        elif lang == "python" and python_block is None:
            python_block = body.strip()
        if json_block and python_block:
            break
    return json_block, python_block

# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
REQUIRED_MANIFEST_KEYS = {"name", "origin", "fields", "grain"}
VALID_ORIGINS = {"mlb_api", "savant", "static"}

def verify_manifest(json_text: str) -> dict:
    """Parse and schema-check the manifest; return parsed dict."""
    obj = json.loads(json_text)
    if "sources" not in obj:
        raise ValueError("manifest missing top-level 'sources' key")
    for i, src in enumerate(obj["sources"]):
        missing = REQUIRED_MANIFEST_KEYS - set(src.keys())
        if missing:
            raise ValueError(f"source[{i}] missing keys: {missing}")
        if src["origin"] not in VALID_ORIGINS:
            raise ValueError(f"source[{i}] invalid origin '{src['origin']}'")
        if not isinstance(src["fields"], list) or not src["fields"]:
            raise ValueError(f"source[{i}] 'fields' must be a non-empty list")
    return obj


def verify_gate_py(py_text: str, gate_path: Path) -> None:
    """ast.parse the saved file; confirm lineup_gate signature is present."""
    tree = ast.parse(py_text, filename=str(gate_path))
    fns = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    if "lineup_gate" not in fns:
        raise ValueError("lineup_gate function not found in gate file")


def run_self_test(gate_path: Path) -> str:
    """Execute the gate file as __main__; return combined stdout+stderr."""
    result = subprocess.run(
        [sys.executable, str(gate_path)],
        capture_output=True, text=True, timeout=30
    )
    output = result.stdout + result.stderr
    if result.returncode != 0:
        raise RuntimeError(
            f"Self-test exited {result.returncode}:\n{output[-1000:]}"
        )
    return output.strip()

# ---------------------------------------------------------------------------
# Atomic write
# ---------------------------------------------------------------------------
def write_atomic(path: Path, text: str, binary: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if binary:
        tmp.write_bytes(text)
    else:
        tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)

# ---------------------------------------------------------------------------
# Per-model pipeline
# ---------------------------------------------------------------------------
def process_model(model: str, force: bool) -> bool:
    """
    Fire API, parse, verify, save.
    Returns True on full success; prints CLAUDE.md-discipline output (files +
    one verification line, OR a standalone fix prompt -- never both).
    """
    gate_path     = METHOD2_DIR / f"lineup_gate_{model}_v1.py"
    manifest_path = METHOD2_DIR / f"manifest_{model}_v1.json"

    if gate_path.exists() and manifest_path.exists() and not force:
        print(f"[{model}] already saved -- skipping (--force to re-fire)")
        return True

    print(f"\n[{model}] calling API...")
    system = SYSTEM_PROMPT
    user   = build_user_prompt(model)

    try:
        raw = dispatch(model, system, user)
    except Exception as e:
        _fix_prompt(model, "API call failed", str(e), raw_response=None)
        return False

    # ---- save raw response for debugging ----
    raw_path = METHOD2_DIR / f"_raw_{model}.txt"
    write_atomic(raw_path, raw)

    # ---- parse ----
    json_text, py_text = extract_blocks(raw)

    if not json_text:
        _fix_prompt(model, "no ```json block found in response",
                    "Expected fenced ```json block as first output.", raw)
        return False
    if not py_text:
        _fix_prompt(model, "no ```python block found in response",
                    "Expected fenced ```python block as second output.", raw)
        return False

    # ---- verify manifest ----
    try:
        manifest_obj = verify_manifest(json_text)
    except Exception as e:
        _fix_prompt(model, f"manifest invalid: {e}", json_text, raw)
        return False

    # ---- verify gate (ast.parse + signature check) ----
    try:
        verify_gate_py(py_text, gate_path)
    except SyntaxError as e:
        _fix_prompt(model, f"gate has syntax error: {e}", py_text[:500], raw)
        return False
    except Exception as e:
        _fix_prompt(model, f"gate verification failed: {e}", py_text[:500], raw)
        return False

    # ---- save files ----
    write_atomic(gate_path,     py_text)
    write_atomic(manifest_path, json.dumps(manifest_obj, indent=2))

    # ---- run self-test (must pass before we declare success) ----
    try:
        self_test_out = run_self_test(gate_path)
    except Exception as e:
        _fix_prompt(model, f"self-test failed: {e}",
                    f"Gate saved to {gate_path} -- self-test raised above.", raw)
        return False

    # ---- success: CLAUDE.md discipline -- finished files + ONE verification line ----
    n_sources = len(manifest_obj["sources"])
    print(f"[{model}] gate={gate_path.name}  manifest={manifest_path.name}")
    print(f"  verified: ast.parse OK | manifest {n_sources} source(s) valid | "
          f"self-test passed ({len(self_test_out.splitlines())} lines output)")
    return True


def _fix_prompt(model: str, problem: str, detail: str, raw_response: str | None) -> None:
    """
    CLAUDE.md discipline: when a fix is needed, print ONLY the standalone fix prompt
    -- addressed to the authoring model, self-contained. No separate explanation.
    """
    snippet = ""
    if raw_response:
        snippet = raw_response[:400].replace("\n", "\\n")
    print(f"\n{'='*60}")
    print(f"FIX PROMPT FOR {model.upper()} (standalone -- send as a new conversation):")
    print(f"{'='*60}")
    print(f"""You previously attempted to author a lineup_gate for the ai-capper_sim MLB system.

What was tested: your response was parsed for a fenced ```json block (manifest) and a \
fenced ```python block (gate function). The gate was then ast.parsed, the manifest \
schema-checked, and the gate's self-test block was executed.

What the result was:
  Problem: {problem}
  Detail:  {detail[:300]}
  Raw response start: {snippet[:300]}

Why it is wrong:
  The contract requires EXACTLY two fenced code blocks in your output, in this order:
    1. ```json  ...  ``` -- your manifest
    2. ```python  ...  ``` -- your complete gate file
  No prose between the blocks. The gate must define lineup_gate() and include a
  self-test that runs when executed directly (if __name__ == "__main__":).
  The manifest must have top-level key "sources" as a list, each entry with:
    name (string), origin (mlb_api|savant|static), fields (list), grain (team|player).

Please re-author, fixing the above. Return ONLY the two fenced blocks, nothing else.""")
    print(f"{'='*60}\n")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Author Method 2 lineup gate + manifest for each active model."
    )
    parser.add_argument("--model", default=None,
                        help="Single model to fire (omit = all active)")
    parser.add_argument("--force", action="store_true",
                        help="Re-fire even if output files already exist")
    args = parser.parse_args()

    models = [args.model] if args.model else ACTIVE_MODELS
    for m in models:
        if m not in ACTIVE_MODELS:
            print(f"[{m}] not in active roster (glm is HELD) -- skipping")
            continue

    results = {"ok": [], "fail": []}
    for model in models:
        ok = process_model(model, force=args.force)
        (results["ok"] if ok else results["fail"]).append(model)

    print(f"\n{'='*60}")
    print(f"  METHOD 2 AUTHORING COMPLETE")
    print(f"  OK   ({len(results['ok'])}): {', '.join(results['ok']) or 'none'}")
    print(f"  FAIL ({len(results['fail'])}): {', '.join(results['fail']) or 'none'}")
    print(f"{'='*60}\n")
    sys.exit(1 if results["fail"] else 0)


if __name__ == "__main__":
    main()
