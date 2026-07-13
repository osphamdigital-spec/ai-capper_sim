#!/usr/bin/env python
"""
scripts/calibrate.py

Phase E, Step 3/4 — Layer 3 shared calibrator (four-layer v2 re-authoring).

Fits ONE uniform calibration method (isotonic on win-prob, linear residual
correction on mean_total) to each model's OWN prediction history
(data/backtest/m1_predictions.parquet, from generate_m1_predictions.py),
strictly walk-forward -- a game's calibrated value never comes from a fold
that includes it in training.

Walk-forward design: sort each model's rows by slate_date, split into
EXPANDING_FOLDS chronological buckets of ~equal size. Fold 1 has no prior
data and is never evaluated (nothing to train on yet); folds 2..N are each
evaluated using a calibrator fit ONLY on strictly earlier folds. Held-out
predictions from folds 2..N are pooled for the Brier/log-loss/reliability
report (Step 4 gate).

The FROZEN deployed artifact (what Step 5 wires into the live path) is fit
on the model's FULL history through the latest available date -- standard
practice, since any future live game is chronologically after all training
data by construction. The walk-forward folds are for HONEST EVALUATION only;
they are not what ships.

M2 is identity (no historical pick-time feed to fit on) -- no artifact here,
just documented pass-through at inference time (Step 5).

Usage:
    python scripts/calibrate.py
"""

import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
from sklearn.isotonic import IsotonicRegression

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from run_method1_v2 import V2_MODEL_ROSTER  # noqa: E402

PREDICTIONS_PATH = PROJECT_ROOT / "data" / "backtest" / "m1_predictions.parquet"
CALIBRATION_DIR = PROJECT_ROOT / "data" / "calibration"
CALIBRATOR_VERSION = "iso_v1_2026-07-12"

EXPANDING_FOLDS = 6  # fold 1 = warm-up (never evaluated), folds 2-6 evaluated


def brier(p, y):
    p = np.asarray(p, dtype=float)
    y = np.asarray(y, dtype=float)
    return float(np.mean((p - y) ** 2))


def log_loss(p, y, eps=1e-6):
    p = np.clip(np.asarray(p, dtype=float), eps, 1 - eps)
    y = np.asarray(y, dtype=float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def reliability_slope_intercept(p, y):
    """Least-squares fit of actual outcome on predicted probability:
    y ~ intercept + slope*p. slope=1, intercept=0 is perfect calibration."""
    p = np.asarray(p, dtype=float)
    y = np.asarray(y, dtype=float)
    if np.allclose(p, p[0]):
        return float("nan"), float("nan")  # no variance to fit against
    slope, intercept = np.polyfit(p, y, 1)
    return float(slope), float(intercept)


def make_folds(dates: np.ndarray, n_folds: int) -> list:
    """Return n_folds arrays of row-indices into `dates`, chronologically
    contiguous and ~equal-sized (by sorted date order, not calendar date --
    a date with many games stays inside one fold's boundary correctly since
    we cut on sorted row position, then snap fold boundaries to the nearest
    DATE boundary so no single date's games straddle two folds)."""
    order = np.argsort(dates, kind="stable")
    n = len(order)
    raw_cuts = [round(i * n / n_folds) for i in range(n_folds + 1)]
    # snap each interior cut to a date boundary (never split one date's games)
    cuts = [0]
    for c in raw_cuts[1:-1]:
        c = min(c, n - 1)
        d = dates[order[c]]
        while c < n and dates[order[c]] == d:
            c += 1
        cuts.append(c)
    cuts.append(n)
    return [order[cuts[i]:cuts[i + 1]] for i in range(n_folds)]


def walk_forward_eval(model_p_raw, mean_total_raw, y_win, y_total, dates):
    """Returns dict of pooled held-out arrays (folds 2..N) for raw AND
    calibrated win-prob / mean_total, evaluated walk-forward."""
    folds = make_folds(dates, EXPANDING_FOLDS)
    held = {"p_raw": [], "p_cal": [], "y_win": [],
            "t_raw": [], "t_cal": [], "y_total": []}

    for i in range(1, EXPANDING_FOLDS):
        train_idx = np.concatenate(folds[:i])
        test_idx = folds[i]
        if len(test_idx) == 0 or len(train_idx) < 20:
            continue

        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
        iso.fit(model_p_raw[train_idx], y_win[train_idx])
        p_cal = iso.predict(model_p_raw[test_idx])

        b, a = np.polyfit(mean_total_raw[train_idx], y_total[train_idx], 1)
        t_cal = a + b * mean_total_raw[test_idx]

        held["p_raw"].append(model_p_raw[test_idx])
        held["p_cal"].append(p_cal)
        held["y_win"].append(y_win[test_idx])
        held["t_raw"].append(mean_total_raw[test_idx])
        held["t_cal"].append(t_cal)
        held["y_total"].append(y_total[test_idx])

    return {k: (np.concatenate(v) if v else np.array([])) for k, v in held.items()}


def fit_frozen_artifact(model_p_raw, mean_total_raw, y_win, y_total, model: str, max_date: str):
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    iso.fit(model_p_raw, y_win)
    b, a = np.polyfit(mean_total_raw, y_total, 1)

    artifact = {
        "model": model,
        "calibrator_version": CALIBRATOR_VERSION,
        "trained_through_date": max_date,
        "n_train_rows": int(len(y_win)),
        "win_prob_isotonic": iso,
        "total_runs_linear": {"a": float(a), "b": float(b)},
    }
    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CALIBRATION_DIR / f"{model}_calibrator_{CALIBRATOR_VERSION}.pkl"
    with open(out_path, "wb") as f:
        pickle.dump(artifact, f)
    return out_path


def main():
    table = pq.read_table(PREDICTIONS_PATH)
    rows = table.to_pandas()
    print(f"[calibrate] {len(rows)} (game, model) rows loaded from {PREDICTIONS_PATH}")

    report = []
    for model in V2_MODEL_ROSTER:
        sub = rows[rows["model"] == model].sort_values("slate_date")
        if len(sub) < 50:
            print(f"[calibrate] {model}: only {len(sub)} rows, skipping")
            continue

        dates = sub["slate_date"].to_numpy()
        model_p_raw = sub["model_p_raw"].to_numpy(dtype=float)
        mean_total_raw = sub["mean_total_raw"].to_numpy(dtype=float)
        y_win = sub["actual_away_win"].to_numpy(dtype=float)
        y_total = sub["actual_total_runs"].to_numpy(dtype=float)

        held = walk_forward_eval(model_p_raw, mean_total_raw, y_win, y_total, dates)
        if len(held["p_raw"]) == 0:
            print(f"[calibrate] {model}: no held-out predictions produced, skipping")
            continue

        brier_raw = brier(held["p_raw"], held["y_win"])
        brier_cal = brier(held["p_cal"], held["y_win"])
        ll_raw = log_loss(held["p_raw"], held["y_win"])
        ll_cal = log_loss(held["p_cal"], held["y_win"])
        slope_raw, intercept_raw = reliability_slope_intercept(held["p_raw"], held["y_win"])
        slope_cal, intercept_cal = reliability_slope_intercept(held["p_cal"], held["y_win"])
        mae_total_raw = float(np.mean(np.abs(held["t_raw"] - held["y_total"])))
        mae_total_cal = float(np.mean(np.abs(held["t_cal"] - held["y_total"])))

        report.append({
            "model": model, "n_held_out": int(len(held["p_raw"])),
            "brier_raw": brier_raw, "brier_cal": brier_cal,
            "logloss_raw": ll_raw, "logloss_cal": ll_cal,
            "slope_raw": slope_raw, "intercept_raw": intercept_raw,
            "slope_cal": slope_cal, "intercept_cal": intercept_cal,
            "mae_total_raw": mae_total_raw, "mae_total_cal": mae_total_cal,
        })

        out_path = fit_frozen_artifact(model_p_raw, mean_total_raw, y_win, y_total,
                                        model, str(dates.max()))
        print(f"[calibrate] {model}: frozen artifact -> {out_path}")

    print("\n" + "=" * 118)
    print(f"{'model':9s} {'n_held':>7s} | {'Brier raw':>9s} {'Brier cal':>9s} | "
          f"{'LogLoss raw':>11s} {'LogLoss cal':>11s} | "
          f"{'slope raw':>9s} {'int raw':>8s} | {'slope cal':>9s} {'int cal':>8s} | "
          f"{'MAE tot raw':>11s} {'MAE tot cal':>11s}")
    print("=" * 118)
    for r in report:
        print(f"{r['model']:9s} {r['n_held_out']:7d} | "
              f"{r['brier_raw']:9.4f} {r['brier_cal']:9.4f} | "
              f"{r['logloss_raw']:11.4f} {r['logloss_cal']:11.4f} | "
              f"{r['slope_raw']:9.3f} {r['intercept_raw']:8.3f} | "
              f"{r['slope_cal']:9.3f} {r['intercept_cal']:8.3f} | "
              f"{r['mae_total_raw']:11.3f} {r['mae_total_cal']:11.3f}")

    (CALIBRATION_DIR / f"metrics_report_{CALIBRATOR_VERSION}.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print(f"\n[calibrate] metrics report -> {CALIBRATION_DIR / f'metrics_report_{CALIBRATOR_VERSION}.json'}")


if __name__ == "__main__":
    main()
