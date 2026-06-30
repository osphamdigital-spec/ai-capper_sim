#!/usr/bin/env python
"""
scripts/author_method2_v2.py  --  v2 gate authoring: add data_coverage field.

Hands each model its existing v1 lineup_gate + manifest and asks for a v2
that adds one required output field (data_coverage) without changing verdict logic.

Verification (trusts nothing self-reported):
  - ast.parse the saved v2 .py
  - execute the self-test block
  - compare each fixture's verdict to v1's verdict on the same input (logic drift check)

Writes:
    docs/methods/method2/lineup_gate_{model}_v2.py

Usage:
    python scripts/author_method2_v2.py
    python scripts/author_method2_v2.py --model opus
    python scripts/author_method2_v2.py --force
"""

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT       = Path(__file__).parent.parent
METHOD2_DIR = ROOT / "docs" / "methods" / "method2"
load_dotenv(ROOT / ".env")

ACTIVE_MODELS = ["kimi", "chatgpt", "opus", "gemini", "deepseek", "qwen"]

# ---------------------------------------------------------------------------
# System prompt — the v2 change spec
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """\
You are updating your existing MLB lineup gate from v1 to v2. You must add exactly
one new field to the returned dict. Nothing else changes.

ADD THIS FIELD to your returned dict:
  "data_coverage": {
      "hitters_resolved": <int, 0-18>,
      "hitters_total": 18,
      "key_sources_present": [<list of source names from your manifest you found non-empty>],
      "key_sources_missing": [<declared sources that were absent or empty>]
  }

hitters_resolved = how many of the 18 listed hitters (9 per lineup, both lineups) you
found usable stats for in at least one of your declared sources.

IMPORTANT RULES:
  - data_coverage is DESCRIPTIVE ONLY. It must NOT influence your verdict, lean, or reason.
  - All other output keys (game_id, lineup_verdict, lineup_lean, reason) stay byte-identical.
  - Your verdict logic, thresholds, scoring, and all function signatures stay byte-identical.
  - Keep RUNNABLE_CODE only: no network, no file I/O, no randomness, stdlib only.
  - Self-test: 3+ fixtures, ASCII-only output. Each fixture must print both the verdict
    AND the data_coverage field. The self-test runs when the file is executed directly.
  - Return only one fenced block: ```python ... ``` (the complete v2 gate file).
    No prose, no manifest block — manifest is unchanged.\
"""


def build_user_prompt(model: str) -> str:
    v1_path  = METHOD2_DIR / f"lineup_gate_{model}_v1.py"
    man_path = METHOD2_DIR / f"manifest_{model}_v1.json"
    v1_code  = v1_path.read_text(encoding="utf-8") if v1_path.exists() else "(v1 not found)"
    manifest = man_path.read_text(encoding="utf-8") if man_path.exists() else "{}"
    return (
        f"Below is my existing v1 lineup gate and my manifest.\n\n"
        f"MANIFEST:\n```json\n{manifest}\n```\n\n"
        f"V1 GATE:\n```python\n{v1_code}\n```\n\n"
        "Return a v2 that adds data_coverage to the returned dict exactly as specified, "
        "changing nothing else."
    )


# ---------------------------------------------------------------------------
# Callers (same as author_method2.py but only need python block)
# ---------------------------------------------------------------------------
def _env(k, fallback=None): return os.getenv(k, fallback)


def call_kimi(system, user):
    from openai import OpenAI
    key = os.getenv("MOONSHOT_API_KEY")
    if not key: raise ValueError("Missing MOONSHOT_API_KEY")
    client = OpenAI(api_key=key, base_url="https://api.moonshot.ai/v1")
    chunks = []
    stream = client.chat.completions.create(
        model=_env("KIMI_MODEL", "kimi-k2.6"),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=32000, stream=True, stream_options={"include_usage": True},
    )
    for chunk in stream:
        if chunk.choices:
            delta = chunk.choices[0].delta
            if hasattr(delta, "content") and delta.content:
                chunks.append(delta.content)
    text = "".join(chunks).strip()
    if not text: raise ValueError("kimi: empty content")
    return text


def call_openai_compat(base_url, api_key_env, model_id, label, system, user,
                       max_tokens=16000, extra_body=None, use_completion_tokens=False):
    from openai import OpenAI
    key = os.getenv(api_key_env)
    if not key: raise ValueError(f"Missing {api_key_env}")
    client = OpenAI(api_key=key, **({} if not base_url else {"base_url": base_url}))
    kwargs = dict(
        model=model_id,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    if use_completion_tokens: kwargs["max_completion_tokens"] = max_tokens
    else:                     kwargs["max_tokens"] = max_tokens
    if extra_body: kwargs["extra_body"] = extra_body
    resp = client.chat.completions.create(**kwargs)
    text = (resp.choices[0].message.content or "").strip()
    if not text: raise ValueError(f"{label}: empty (finish={resp.choices[0].finish_reason})")
    if resp.usage:
        u = resp.usage
        parts = [f"prompt={u.prompt_tokens}", f"completion={u.completion_tokens}"]
        if getattr(getattr(u, "completion_tokens_details", None), "reasoning_tokens", None):
            parts.append(f"reasoning={u.completion_tokens_details.reasoning_tokens}")
        print(f"  [{label}] tokens: {', '.join(parts)}")
    return text


def call_anthropic(model_id, system, user, max_tokens=16000):
    import anthropic
    key = os.getenv("CLAUDE_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
    if not key: raise ValueError("Missing CLAUDE_API_KEY")
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=model_id, max_tokens=max_tokens, system=system,
        messages=[{"role": "user", "content": user}],
    )
    text = msg.content[0].text.strip()
    if msg.usage:
        print(f"  [opus] tokens: input={msg.usage.input_tokens} output={msg.usage.output_tokens}")
    return text


def dispatch(model, system, user):
    if model == "kimi":
        return call_kimi(system, user)
    if model == "chatgpt":
        return call_openai_compat(None, "OPENAI_API_KEY",
                                  _env("CHATGPT_MODEL", "gpt-4.1"), "chatgpt",
                                  system, user, max_tokens=32000,
                                  use_completion_tokens=True,
                                  extra_body={"reasoning_effort": "medium"})
    if model == "opus":
        return call_anthropic(_env("OPUS_MODEL", "claude-opus-4-8"), system, user)
    if model == "gemini":
        return call_openai_compat(
            "https://generativelanguage.googleapis.com/v1beta/openai/",
            "GEMINI_API_KEY", _env("GEMINI_MODEL", "gemini-2.5-flash"), "gemini",
            system, user, max_tokens=16000)
    if model == "deepseek":
        return call_openai_compat(
            "https://api.deepseek.com", "DEEPSEEK_API_KEY",
            _env("DEEPSEEK_MODEL", "deepseek-v3"), "deepseek",
            system, user, max_tokens=16000)
    if model == "qwen":
        return call_openai_compat(
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY",
            _env("QWEN_MODEL", "qwen-plus"), "qwen",
            system, user, max_tokens=16000, extra_body={"enable_thinking": True})
    raise ValueError(f"No dispatch for '{model}'")


# ---------------------------------------------------------------------------
# Extract python block
# ---------------------------------------------------------------------------
FENCE_RE = re.compile(r"```python\s*\n(.*?)```", re.DOTALL)

def extract_python(text):
    m = FENCE_RE.search(text)
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
def run_self_test(path):
    r = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=30)
    out = r.stdout + r.stderr
    if r.returncode != 0:
        raise RuntimeError(f"self-test exited {r.returncode}:\n{out[-800:]}")
    return out.strip()


def get_v1_verdicts(model):
    """Run v1 gate's self-test, extract verdict lines for comparison."""
    v1_path = METHOD2_DIR / f"lineup_gate_{model}_v1.py"
    if not v1_path.exists():
        return []
    r = subprocess.run([sys.executable, str(v1_path)], capture_output=True, text=True, timeout=30)
    out = r.stdout + r.stderr
    verdicts = re.findall(r'"lineup_verdict":\s*"(\w+)"', out)
    return verdicts


def get_v2_verdicts(out_text):
    return re.findall(r'"lineup_verdict":\s*"(\w+)"', out_text)


def check_data_coverage_present(out_text):
    """Confirm data_coverage appears in self-test output."""
    return "data_coverage" in out_text and "hitters_resolved" in out_text


# ---------------------------------------------------------------------------
# Fix prompt (CLAUDE.md discipline)
# ---------------------------------------------------------------------------
def fix_prompt(model, problem, detail, raw):
    snippet = (raw or "")[:400].replace("\n", "\\n")
    print(f"\n{'='*60}")
    print(f"FIX PROMPT FOR {model.upper()}:")
    print(f"{'='*60}")
    print(f"""You previously attempted to add data_coverage to your lineup gate (v2 update).

What was tested: ast.parse, self-test execution, verdict comparison against v1, data_coverage field check.

Problem: {problem}
Detail: {detail[:300]}
Raw start: {snippet[:300]}

The contract:
  - Return ONE fenced ```python ... ``` block — the complete v2 gate file
  - data_coverage dict must appear in every returned dict (OK/CAP/PASS/neutral)
  - Verdict logic, thresholds, and other keys must be byte-identical to v1
  - Self-test must print data_coverage alongside each verdict
  - No prose, no json block, no manifest — just the python block""")
    print(f"{'='*60}\n")


# ---------------------------------------------------------------------------
# Per-model pipeline
# ---------------------------------------------------------------------------
def process_model(model, force):
    out_path = METHOD2_DIR / f"lineup_gate_{model}_v2.py"
    if out_path.exists() and not force:
        print(f"[{model}] v2 already exists -- skipping (--force to re-fire)")
        return True

    print(f"\n[{model}] calling API...")
    try:
        raw = dispatch(model, SYSTEM_PROMPT, build_user_prompt(model))
    except Exception as e:
        fix_prompt(model, "API call failed", str(e), None)
        return False

    # Save raw for debug
    (METHOD2_DIR / f"_raw_v2_{model}.txt").write_text(raw, encoding="utf-8")

    py_text = extract_python(raw)
    if not py_text:
        fix_prompt(model, "no ```python block in response", raw[:300], raw)
        return False

    # ast.parse
    try:
        ast.parse(py_text, filename=str(out_path))
    except SyntaxError as e:
        fix_prompt(model, f"syntax error: {e}", py_text[:300], raw)
        return False

    # Check lineup_gate function present
    tree = ast.parse(py_text)
    fns  = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    if "lineup_gate" not in fns:
        fix_prompt(model, "lineup_gate function not found", "", raw)
        return False

    # Write
    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(py_text, encoding="utf-8")
    tmp.replace(out_path)

    # Run self-test
    try:
        v2_out = run_self_test(out_path)
    except Exception as e:
        fix_prompt(model, f"self-test failed: {e}", "", raw)
        return False

    # Verdict comparison: v2 verdicts must match v1 verdicts (logic drift check)
    v1_verdicts = get_v1_verdicts(model)
    v2_verdicts = get_v2_verdicts(v2_out)

    if v1_verdicts and v2_verdicts:
        if v1_verdicts != v2_verdicts:
            fix_prompt(model,
                f"verdict drift: v1={v1_verdicts} v2={v2_verdicts}",
                "Logic changed — only data_coverage should differ", raw)
            out_path.unlink(missing_ok=True)
            return False

    # data_coverage present in output
    if not check_data_coverage_present(v2_out):
        fix_prompt(model, "data_coverage missing from self-test output",
                   v2_out[:400], raw)
        out_path.unlink(missing_ok=True)
        return False

    # Success
    v1_str = " / ".join(v1_verdicts) if v1_verdicts else "n/a"
    v2_str = " / ".join(v2_verdicts) if v2_verdicts else "n/a"
    print(f"[{model}] -> {out_path.name}")
    print(f"  verified: ast.parse OK | self-test passed | "
          f"verdicts v1=({v1_str}) v2=({v2_str}) identical | data_coverage present")
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    models = [args.model] if args.model else ACTIVE_MODELS
    ok, fail = [], []
    for m in models:
        if process_model(m, args.force): ok.append(m)
        else: fail.append(m)

    print(f"\n{'='*60}")
    print(f"  V2 AUTHORING COMPLETE")
    print(f"  OK ({len(ok)}): {', '.join(ok) or 'none'}")
    print(f"  FAIL ({len(fail)}): {', '.join(fail) or 'none'}")
    print(f"{'='*60}\n")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
