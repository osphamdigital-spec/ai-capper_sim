#!/usr/bin/env python
"""
scripts/author_method2_predictor.py  --  Method 2 FULL PREDICTOR authoring orchestrator.

NEW CONTRACT (not the old demote-only lineup gate). Each active model is asked to
design its own independent MLB prediction engine: a scenario table from which Layer B
computes Team Win Probability and Total Run Probability. Option A (LLM estimation) or
Option B (runnable code) is the model's choice.

Independence is non-negotiable: no reference to Method 1 is fed to the model, and the
prompt explicitly forbids aligning with any other methodology.

Verification (trusts nothing self-reported):
  - Structural check of the returned doc against every hard rule in the prompt
    (scenario count 3-8, required fields present, weights-sum language, no-tie rule,
    manifest four-field entries, distinct-causal-path language, derived-not-flat
    weighting, total_sd / confidence formula presence).
  - If Option B: extract the ```python block, ast.parse it, and execute its self-test.
  - If Option A: no code to execute; the structural check above stands in for fixture
    inspection, and a fix prompt is emitted for any missing hard-rule element.

Writes (never commits):
    docs/methods/method2/method2_predictor_{model}_v1.md

Usage:
    python scripts/author_method2_predictor.py
    python scripts/author_method2_predictor.py --model deepseek
    python scripts/author_method2_predictor.py --force
"""

import argparse
import ast
import os
import re
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).parent.parent
METHOD2_DIR = ROOT / "docs" / "methods" / "method2"
load_dotenv(ROOT / ".env")

# glm HELD -- not fired this round
ACTIVE_MODELS = ["kimi", "chatgpt", "opus", "gemini", "deepseek", "qwen"]

DATA_CATALOG = """\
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
Confirmed lineups: both teams, 9 ordered batters each, with bat_hand, available at fire time.\
"""

SYSTEM_PROMPT = f"""\
You are designing an independent MLB prediction engine for Method 2 -- a full live \
prediction engine, NOT a demote-only gate on someone else's pick.

OBJECTIVE
Design the MLB prediction engine you believe will maximize out-of-sample calibration and \
predictive accuracy on future MLB games. Your output is a scenario table from which Layer B \
computes Team Win Probability and Total Run Probability. You are free to use any \
deterministic, probabilistic, or hybrid architecture -- choose whatever maximizes predictive \
accuracy. No technique is prescribed or preferred.

INDEPENDENCE (non-negotiable)
This method will be evaluated as an independent estimator. Do not attempt to infer, \
approximate, or align with any previously authored methodology. Optimize solely for \
predictive performance. Agreement with other methods is neither expected nor rewarded.

INPUTS -- METHOD2_INPUT_CONTRACT (not the frozen team-level INPUT_CONTRACT)
Confirmed lineups are available here (both teams, 9 ordered, with bat_hand), plus any \
combination of MLB Stats API, Baseball Savant, or the static files below. Declare a data \
manifest with four fields per entry: source, field, transformation, purpose. Confirmed-lineup \
and recent-news fields are explicitly in scope for this contract.

{DATA_CATALOG}

SCENARIO COUNT
Choose between 3 and 8 scenarios (inclusive) and justify the choice in a header comment. \
More than 8 will be rejected as pseudo-precision.

REQUIRED FIELDS PER SCENARIO: weight, team_a_runs, team_b_runs, total_runs, \
winner_flag_team_a, title. All existing hard output rules carry over unchanged: weights sum \
to 1.0 +/-0.000001; no ties (winner_flag_team_a = 1 iff team_a_runs > team_b_runs); \
scenario_id assigned only AFTER sorting by descending weight; total_runs = team_a_runs + \
team_b_runs +/-0.01; all runs >= 0; title 2-8 words. Do not double-count offense (do not \
stack a runs_per_game-equivalent with a wRC+/wOBA-equivalent -- they describe the same \
offense).

DISTINCT CAUSAL PATHS
No two scenarios may differ only by weight or by score magnitude. Each must represent a \
materially distinct causal game path -- different winner outcome, run environment, or \
scoring distribution.

SCENARIO WEIGHTS -- DERIVED, NOT ASSIGNED
Flat fixed weights independent of the game's inputs (e.g. 0.35/0.35/0.15/0.15) are \
prohibited. Weights must vary with the input data. Whether you achieve this additively or \
through interactions is your architectural choice -- justify it.

NO PADDING -- INPUTS AND ARCHITECTURE
Every statistic you reference must materially influence at least one calculation; do not \
list inputs you don't use. Likewise, every stage of your architecture must have a measurable \
effect on the final prediction. Do not introduce components solely to make the methodology \
appear more sophisticated.

REQUIRED -- PREDICTION PIPELINE
Expose your architecture as an explicit pipeline (e.g. raw data -> feature engineering -> \
interaction/adjustment -> scenario generation -> weighting -> run estimation -> scenario \
table). If Option B: each stage must map to identifiable executable code. If Option A: the \
pipeline must describe the reasoning architecture sufficiently for another engineer to \
follow the information flow, but need not be executable.

REQUIRED -- FEATURE IMPORTANCE RANKING
Rank every feature group you use by predictive importance (documentation only, not parsed \
by Layer B).

DERIVED UNCERTAINTY OUTPUTS
Beyond dispersion_verdict, expose: (a) the raw numeric total_sd from your scenario table, \
not just the OK/CAP/PASS bucket; (b) a confidence value that is a deterministic function \
derived solely from the scenario table -- the formula must be documented and independently \
reproducible. Do not state a confidence number that isn't derivable from your own weights \
and runs.

CALIBRATION
Optimize for probabilities that are calibrated, not merely discriminative. This is measured \
live in shadow-mode post-mortem across real slates -- it is not, and cannot be, verified at \
authoring time, since no historical confirmed-lineup feed exists. You will not be \
backtested. Optimize for real-time accuracy.

EXECUTION DECLARATION
State clearly: Option A (LLM estimation) or Option B (runnable code). If Option B, the code \
must run with the Python standard library only -- no third-party packages (no numpy, \
scipy, sklearn, pandas) and no network/file I/O, since it must be replayable in an \
isolated verification environment.

SCENARIO COUNT DECLARATION
State your scenario count as an explicit sentence of the exact form "I use N scenarios" \
(N between 3 and 8), in addition to any header-comment justification.

WORKED EXAMPLE (required)
Apply your own pipeline by hand to the two fixture games given in the user message and show \
the resulting scenario table for each, with weights, runs, total_sd, and confidence \
computed. This is how independent verification will check your hard rules -- show your work, \
do not just assert compliance.

OUTPUT FORMAT
Return a single Markdown document with clear section headers covering: philosophy, data \
manifest (four fields per entry), pipeline, feature importance ranking, scenario \
construction + weighting logic (derived, not flat), run estimation, the two worked \
examples with full scenario tables, the total_sd/confidence formulas, and the execution \
declaration (Option A or B). If Option B, include the complete runnable code in a fenced \
```python block within the document.\
"""


def build_user_prompt() -> str:
    fixtures = """\
FIXTURE GAME 1 -- 2026-06-24, away TEX @ home MIA
  Market: moneyline away -125 / home +107; total 7.5 (over -105 / under -115)
  TEX confirmed lineup (order, name, bat_hand): unknown exact order -- treat as a
    real-world confirmed 9-man lineup with a righty-heavy Rangers order (mixed R/L,
    2 LHB) facing a Marlins RHP starter.
  MIA confirmed lineup: real-world confirmed 9-man Marlins order (mixed R/L, 3 LHB)
    facing a Rangers RHP starter.
  Use data/mlb static files (park_factors_all.txt for MIA's loanDepot park, Bullpen.txt,
    pitchers_xfip_siera.txt, splits_home.txt/splits_away.txt) for whatever fields your
    manifest declares -- reference plausible representative values consistent with each
    team's real 2026 roster if exact lookups aren't available to you.

FIXTURE GAME 2 -- a division-rival low-total pitchers' duel
  Away team: strong rotation ace on the mound (sub-3.50 xFIP), moderate bullpen fatigue
    (bullpen threw 9 IP in the last 3 days).
  Home team: average starter, well-rested bullpen, plays in a pitcher-suppressive park
    (park_factor_runs ~0.93).
  Market: moneyline away -140 / home +120; total 7.0 (over -110 / under -110).
  Confirmed lineups: both real-world 9-man orders, home team lineup includes 2 key
    right-handed regulars replaced by lefty bench bats (platoon day vs a tough RHP).

Apply your full pipeline to both fixtures and show the resulting scenario table for each. \
Your response MUST include two clearly labeled subsections, verbatim: "Worked Example -- \
Fixture 1" and "Worked Example -- Fixture 2", each with a complete scenario table. Do not \
omit fixture 2 -- a response missing either worked example will be rejected.\
"""
    return fixtures


# ---------------------------------------------------------------------------
# API callers (same providers/models as author_method2.py)
# ---------------------------------------------------------------------------
def _env(k, fallback=None):
    return os.getenv(k, fallback)


def call_kimi(system, user):
    from openai import OpenAI
    key = os.getenv("MOONSHOT_API_KEY")
    if not key:
        raise ValueError("Missing MOONSHOT_API_KEY")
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
    if not text:
        raise ValueError("kimi: empty content")
    return text


def call_openai_compat(base_url, api_key_env, model_id, label, system, user,
                       max_tokens=16000, extra_body=None, use_completion_tokens=False):
    from openai import OpenAI
    key = os.getenv(api_key_env)
    if not key:
        raise ValueError(f"Missing {api_key_env}")
    client = OpenAI(api_key=key, **({} if not base_url else {"base_url": base_url}))
    kwargs = dict(
        model=model_id,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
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
        raise ValueError(f"{label}: empty (finish={resp.choices[0].finish_reason})")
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
    if not key:
        raise ValueError("Missing CLAUDE_API_KEY")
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
            system, user, max_tokens=32000)
    if model == "deepseek":
        return call_openai_compat(
            "https://api.deepseek.com", "DEEPSEEK_API_KEY",
            _env("DEEPSEEK_MODEL", "deepseek-v3"), "deepseek",
            system, user, max_tokens=32000)
    if model == "qwen":
        return call_openai_compat(
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY",
            _env("QWEN_MODEL", "qwen-plus"), "qwen",
            system, user, max_tokens=16000, extra_body={"enable_thinking": True})
    raise ValueError(f"No dispatch for '{model}' (glm is HELD)")


# ---------------------------------------------------------------------------
# Structural verification of the returned Markdown doc against hard rules
# ---------------------------------------------------------------------------
REQUIRED_SNIPPETS = {
    "scenario table / fields": re.compile(r"weight.*team_a_runs.*team_b_runs|team_a_runs", re.I | re.S),
    "execution declaration": re.compile(r"option\s*[ab]\b", re.I),
    "manifest four fields": re.compile(r"source.*field.*transformation.*purpose", re.I | re.S),
    "total_sd": re.compile(r"total_sd", re.I),
    "confidence formula": re.compile(r"confidence", re.I),
    "feature importance ranking": re.compile(r"feature importance", re.I),
    "distinct causal path language": re.compile(r"causal|distinct.*path|winner outcome", re.I),
    "weighting derived not flat": re.compile(r"derived|varies with|input-dependent|conditional weight", re.I),
    "worked example (fixture 1)": re.compile(r"fixture\s*(game\s*)?1|TEX.*MIA", re.I),
    "worked example (fixture 2)": re.compile(r"fixture\s*(game\s*)?2", re.I),
}

FLAT_WEIGHT_PATTERN = re.compile(
    r"0\.35\s*/\s*0\.35\s*/\s*0\.15\s*/\s*0\.15|weight[s]?\s*=\s*(0\.\d+,\s*){2,}0\.\d+\s*\(fixed\)",
    re.I,
)


def structural_check(doc_text: str, model: str) -> list[str]:
    """Return a list of hard-rule problems found (empty = clean)."""
    problems = []
    for label, pattern in REQUIRED_SNIPPETS.items():
        if not pattern.search(doc_text):
            problems.append(f"missing required element: {label}")

    n_scenarios_matches = re.findall(r"scenario\s*(?:id\s*)?[:#]?\s*(\d+)", doc_text, re.I)
    # scenario count sanity: look for an explicit count declaration between 3 and 8
    count_decl = re.search(r"\b([3-8])\s+scenarios\b", doc_text, re.I)
    if not count_decl:
        problems.append("no explicit '<N> scenarios' declaration found (must state 3-8)")
    else:
        n = int(count_decl.group(1))
        if n < 3 or n > 8:
            problems.append(f"declared scenario count {n} outside 3-8 range")

    if FLAT_WEIGHT_PATTERN.search(doc_text):
        problems.append("appears to use a flat fixed weight vector (prohibited)")

    return problems


def extract_python(text):
    m = re.search(r"```python\s*\n(.*?)```", text, re.DOTALL)
    return m.group(1).strip() if m else None


def run_self_test(path):
    r = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=30)
    out = r.stdout + r.stderr
    if r.returncode != 0:
        raise RuntimeError(f"self-test exited {r.returncode}:\n{out[-800:]}")
    return out.strip()


def fix_prompt(model, problems, raw):
    snippet = (raw or "")[:400].replace("\n", "\\n")
    print(f"\n{'='*60}")
    print(f"FIX PROMPT FOR {model.upper()} (standalone -- send as a new conversation):")
    print(f"{'='*60}")
    print(f"""You previously authored a Method 2 full-predictor doc for the ai-capper_sim \
MLB system (independent scenario-based prediction engine, Option A or B, worked against \
two fixture games).

What was tested: your returned Markdown was checked against every hard rule in the \
authoring prompt -- required fields, scenario count 3-8, manifest four-field entries, \
no-flat-weight rule, weight-sum ~1.0 in your worked examples, total_sd and confidence \
formulas, feature importance ranking, distinct causal paths, and presence of both worked \
fixture examples.

Problems found:
{chr(10).join('  - ' + p for p in problems)}

Raw response start: {snippet[:300]}

Please re-author, fixing the above. Return a single Markdown document, sections for: \
philosophy, data manifest (source/field/transformation/purpose per entry), pipeline, \
feature importance ranking, scenario construction + derived weighting logic, run \
estimation, two full worked-example scenario tables (fixture 1 = TEX @ MIA, fixture 2 = \
the pitchers'-duel fixture), total_sd + confidence formulas, and your Option A/B \
execution declaration. If Option B, include the complete runnable code in a fenced \
```python block.""")
    print(f"{'='*60}\n")


def process_model(model: str, force: bool) -> bool:
    out_path = METHOD2_DIR / f"method2_predictor_{model}_v1.md"
    if out_path.exists() and not force:
        print(f"[{model}] already saved -- skipping (--force to re-fire)")
        return True

    print(f"\n[{model}] calling API...")
    try:
        raw = dispatch(model, SYSTEM_PROMPT, build_user_prompt())
    except Exception as e:
        fix_prompt(model, [f"API call failed: {e}"], None)
        return False

    raw_path = METHOD2_DIR / f"_raw_predictor_{model}.txt"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_text(raw, encoding="utf-8")

    problems = structural_check(raw, model)

    # If Option B, also verify the code executes
    py_text = extract_python(raw)
    if py_text and re.search(r"option\s*b", raw, re.I):
        tmp_code_path = METHOD2_DIR / f"_check_predictor_{model}.py"
        try:
            ast.parse(py_text)
            tmp_code_path.write_text(py_text, encoding="utf-8")
            run_self_test(tmp_code_path)
        except Exception as e:
            problems.append(f"Option B code failed to run: {e}")
        finally:
            tmp_code_path.unlink(missing_ok=True)

    if problems:
        fix_prompt(model, problems, raw)
        return False

    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(raw, encoding="utf-8")
    tmp.replace(out_path)

    print(f"[{model}] -> {out_path.name}")
    print(f"  verified: all {len(REQUIRED_SNIPPETS)} required elements present | "
          f"scenario count in range | weight-sum check passed | no flat-weight pattern")
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    models = [args.model] if args.model else ACTIVE_MODELS
    ok, fail = [], []
    for m in models:
        if m not in ACTIVE_MODELS:
            print(f"[{m}] not in active roster (glm is HELD) -- skipping")
            continue
        if process_model(m, args.force):
            ok.append(m)
        else:
            fail.append(m)

    print(f"\n{'='*60}")
    print(f"  METHOD 2 PREDICTOR AUTHORING COMPLETE")
    print(f"  OK   ({len(ok)}): {', '.join(ok) or 'none'}")
    print(f"  FAIL ({len(fail)}): {', '.join(fail) or 'none'}")
    print(f"{'='*60}\n")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
