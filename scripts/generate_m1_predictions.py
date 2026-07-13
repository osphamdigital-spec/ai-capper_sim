#!/usr/bin/env python
"""
scripts/generate_m1_predictions.py

Phase E, Step 2 — run every wired v2 model's Section 9 over the materialized
m1_baseline Parquet feature vectors (scripts/feature_engine.py Step 1 output),
join the game's LABEL (winner, total_runs) from `games`, and write one row per
(game_id, model) to data/backtest/m1_predictions.parquet.

This is the per-model prediction history scripts/calibrate.py fits on. Reuses
run_method1_v2's adapters/entry-fn map/Section-9 loader and run_picks'
validate_contract + layer_b_math -- no prediction logic duplicated here.

Usage:
    python scripts/generate_m1_predictions.py
"""

import sys
from pathlib import Path

import pyarrow.parquet as pq
import pyarrow as pa

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from run_method1_v2 import load_method1_v2_fn, MODEL_ADAPTERS, V2_MODEL_ROSTER  # noqa: E402
from run_picks import validate_contract, layer_b_math  # noqa: E402
from feature_engine import _connect  # noqa: E402

FEATURES_PATH = PROJECT_ROOT / "data" / "features" / "m1_baseline.parquet"
OUT_PATH = PROJECT_ROOT / "data" / "backtest" / "m1_predictions.parquet"


def load_labels(game_ids: list) -> dict:
    conn = _connect()
    out = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT game_id, slate_date, winner, total_runs FROM games WHERE game_id = ANY(%s)",
                (game_ids,),
            )
            for gid, slate_date, winner, total_runs in cur.fetchall():
                out[gid] = {"slate_date": slate_date.isoformat(), "winner": winner, "total_runs": total_runs}
    finally:
        conn.close()
    return out


def main():
    table = pq.read_table(FEATURES_PATH)
    vectors = table.to_pylist()
    print(f"[generate_m1_predictions] {len(vectors)} feature vectors loaded")

    game_ids = [v["game_id"] for v in vectors]
    labels = load_labels(game_ids)

    scratch = PROJECT_ROOT / "scripts" / "_m1_scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    fns = {m: load_method1_v2_fn(m, scratch) for m in V2_MODEL_ROSTER}

    rows = []
    errors = {m: 0 for m in V2_MODEL_ROSTER}
    for vec in vectors:
        gid = vec["game_id"]
        label = labels.get(gid)
        if label is None or label["winner"] not in ("home", "away") or label["total_runs"] is None:
            continue  # no usable label (shouldn't happen -- games filtered to is_final upstream)

        for m in V2_MODEL_ROSTER:
            fn = fns.get(m)
            if fn is None:
                continue
            try:
                adapted = MODEL_ADAPTERS[m](vec)
                adapted = {k: v for k, v in adapted.items() if v is not None}
                obj = fn(adapted)
                scenarios, _ = validate_contract(obj, gid)
                math_out = layer_b_math(scenarios)
            except Exception:
                errors[m] += 1
                continue

            rows.append({
                "game_id": gid,
                "slate_date": label["slate_date"],
                "model": m,
                "model_p_raw": math_out["model_p"],       # P(away wins)
                "mean_total_raw": math_out["mean_total"],
                "total_sd_raw": math_out["total_sd"],
                "actual_away_win": 1 if label["winner"] == "away" else 0,
                "actual_total_runs": float(label["total_runs"]),
            })

    print(f"[generate_m1_predictions] {len(rows)} (game, model) rows generated")
    print(f"[generate_m1_predictions] errors per model: {errors}")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), OUT_PATH)
    print(f"[generate_m1_predictions] wrote -> {OUT_PATH}")


if __name__ == "__main__":
    main()
