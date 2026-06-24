"""
Method-authoring orchestrator for ai-capper_sim.
Sends the method-authoring prompt to each model's API and saves the response.

Usage:
    python scripts/author_methods.py

Reads API keys from .env in the project root.
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

ROOT = Path(__file__).parent.parent
METHODS_DIR = ROOT / "docs" / "methods"
ENV_FILE = ROOT / ".env"

load_dotenv(ENV_FILE)

PROMPT = """The method document is your persistent external memory between stateless calls. Write it so a future instance of you can execute your method identically. Do not truncate, summarise, or abbreviate any section. Write every rule, threshold, and number out completely.

Include all 7 sections in full:

1. PHILOSOPHY — what you believe drives betting edge in MLB.
2. SCENARIO ENGINE — how many scenarios you generate and why; how you decide their narratives from matchup variables (pitching, bullpen, platoon, weather, park, umpire, travel).
3. WEIGHTING LOGIC — how you assign each scenario a probability weight grounded in real event likelihood, not symmetric defaults. Weights must sum to ~1.0.
4. EDGE GATE — your own threshold(s) for turning computed edge into 1u / 3u / lean / pass. You may scale by price, sweep dominance, or anything you justify. State exact numbers. (Note: Layer B infrastructure only accepts: 3u, 1u, LEAN, or PASS).
5. FAVORITE-LONGSHOT HANDLING — your stance on whether/how to adjust for market FLB.
6. DISPERSION RULES — the exact standard-deviation or win-probability-variance thresholds at which you emit a dispersion_verdict. Your rules must map directly to the only three strings the code contract accepts: "OK", "CAP" (code caps stake at 1u), or "PASS" (kills bet entirely).
7. TOTALS — how you turn mean_total vs market O/U into a totals stake. Include all thresholds, direction logic, and any dispersion interactions.

TECHNICAL CONSTRAINT: The backend computes model_p, mean_total, and dispersion from your scenario data deterministically. Do not specify math you expect to do in prose. Your future simulation engine instance will output scenarios as a JSON array with these exact keys per scenario: `scenario_id`, `title`, `weight`, `team_a_runs`, `team_b_runs`, `total_runs`, `winner_flag_team_a` (1 if Team A wins, 0 if Team B wins), plus one global `dispersion_verdict` string. Design all thresholds and gates to execute against this exact structure.

Output the method document only. No introductory or concluding prose. Start directly with:
# Method Document - [Model Name] Simulation v1.0"""

# ---------------------------------------------------------------------------
# API callers — each returns (text: str) or raises
# ---------------------------------------------------------------------------

def call_openai_compat(base_url, api_key_env, model_id, label,
                       use_completion_tokens=False, extra_body=None, max_tokens=4096):
    """Generic OpenAI-compatible caller (OpenAI, DeepSeek, Qwen, Grok, Gemini, GLM)."""
    from openai import OpenAI
    key = os.getenv(api_key_env)
    if not key:
        raise ValueError(f"Missing env var {api_key_env}")
    client_kwargs = {"api_key": key}
    if base_url:
        client_kwargs["base_url"] = base_url
    client = OpenAI(**client_kwargs)
    kwargs = dict(model=model_id, messages=[{"role": "user", "content": PROMPT}])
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


def call_anthropic(model_id, max_tokens=8192):
    import anthropic
    key = os.getenv("CLAUDE_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("Missing env var CLAUDE_API_KEY or ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=model_id,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": PROMPT}],
    )
    return msg.content[0].text


def call_gemini(model_id):
    try:
        import google.generativeai as genai
    except ImportError:
        raise ImportError("google-generativeai not installed: pip install google-generativeai")
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise ValueError("Missing env var GEMINI_API_KEY")
    genai.configure(api_key=key)
    model = genai.GenerativeModel(model_id)
    resp = model.generate_content(PROMPT)
    return resp.text


# ---------------------------------------------------------------------------
# Roster → caller dispatch
# ---------------------------------------------------------------------------

def _env(key, fallback=None):
    """Read from .env-loaded environment, with optional fallback."""
    return os.getenv(key, fallback)


def call_kimi():
    """Kimi uses streaming with thinking enabled; must accumulate content chunks."""
    from openai import OpenAI
    key = os.getenv("MOONSHOT_API_KEY")
    if not key:
        raise ValueError("Missing env var MOONSHOT_API_KEY")
    model_id = _env("KIMI_MODEL", "kimi-k2.6")
    client = OpenAI(api_key=key, base_url="https://api.moonshot.ai/v1")
    content_chunks = []
    # Thinking disabled for authoring: reasoning traces consume the full token budget
    # on long-form writes, leaving the content field empty.
    stream = client.chat.completions.create(
        model=model_id,
        messages=[{"role": "user", "content": PROMPT}],
        max_tokens=64000,
        stream=True,
        stream_options={"include_usage": True},
    )
    for chunk in stream:
        if chunk.choices:
            delta = chunk.choices[0].delta
            if hasattr(delta, "content") and delta.content:
                content_chunks.append(delta.content)
    text = "".join(content_chunks).strip()
    if not text:
        raise ValueError("Empty content field (reasoning may have consumed token budget)")
    return text


MODELS = {
    "kimi": call_kimi,              # max_tokens=64000 set inside call_kimi
    "chatgpt": lambda: call_openai_compat(
        base_url=None,
        api_key_env="OPENAI_API_KEY",
        model_id=_env("CHATGPT_MODEL", "gpt-4o"),
        label="chatgpt",
        use_completion_tokens=True,
        max_tokens=16000,
    ),
    "opus": lambda: call_anthropic("claude-opus-4-8", max_tokens=16000),
    "gemini": lambda: call_openai_compat(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key_env="GEMINI_API_KEY",
        model_id=_env("GEMINI_MODEL", "gemini-3.5-flash"),
        label="gemini",
        max_tokens=16000,
    ),
    "deepseek": lambda: call_openai_compat(
        base_url="https://api.deepseek.com",
        api_key_env="DEEPSEEK_API_KEY",
        model_id=_env("DEEPSEEK_MODEL", "deepseek-v4-pro"),
        label="deepseek",
        max_tokens=32000,
    ),
    "qwen": lambda: call_openai_compat(
        base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        api_key_env="DASHSCOPE_API_KEY",
        model_id=_env("QWEN_MODEL", "qwen3.7-max"),
        label="qwen",
        extra_body={"enable_thinking": True},
        max_tokens=16000,
    ),
    "grok": lambda: call_openai_compat(
        base_url="https://api.x.ai/v1",
        api_key_env="XAI_API_KEY",
        model_id=_env("GROK_MODEL", "grok-4.3"),
        label="grok",
        max_tokens=16000,
    ),
    # glm: not yet configured — skipped
    # "glm": lambda: call_openai_compat(...),
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # --force model1,model2 overrides the skip-if-exists check for named models
    force_set = set()
    if "--force" in sys.argv:
        idx = sys.argv.index("--force")
        if idx + 1 < len(sys.argv):
            force_set = set(sys.argv[idx + 1].split(","))

    METHODS_DIR.mkdir(parents=True, exist_ok=True)
    results = {"ok": [], "fail": []}

    for name, caller in MODELS.items():
        out_path = METHODS_DIR / f"method_{name}_sim_v1.md"
        if out_path.exists() and out_path.stat().st_size > 0 and name not in force_set:
            print(f"[{name}] already saved — skipping")
            results["ok"].append(name)
            continue
        print(f"[{name}] calling API...")
        try:
            text = caller()
            if not text or not text.strip():
                raise ValueError("Empty response received")
            out_path.write_text(text, encoding="utf-8")
            print(f"[{name}] checkmark saved -> {out_path.name}")
            results["ok"].append(name)
        except Exception as e:
            print(f"[{name}] X error: {e}")
            results["fail"].append((name, str(e)))

    print("\n--- RESULTS ---")
    print(f"Succeeded ({len(results['ok'])}): {', '.join(results['ok']) if results['ok'] else 'none'}")
    if results["fail"]:
        print(f"Failed ({len(results['fail'])}):")
        for name, msg in results["fail"]:
            print(f"  {name}: {msg}")
    else:
        print("Failed: none")


if __name__ == "__main__":
    main()
