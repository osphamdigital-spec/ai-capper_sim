"""Read-only analysis of a completed shadow-mode watcher run.

Reads daily/mlb/{slate_date}/ tree (per game_id x model: m1_pick.json,
m2_pick.json, consensus.json, plus the shared _processed.json ledger) and
prints: stage-resolution tally, per-game x model pick table, consensus
clear/pass summary (with qwen split out), and sanity flags.

Does not modify any money-path code. sport/date are parameters, not hardcoded.
"""
import argparse
import json
import os

ROSTER = ["kimi", "chatgpt", "opus", "gemini", "deepseek", "qwen", "glm"]


def load_json(path):
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def game_dirs(root):
    return sorted(
        d for d in os.listdir(root)
        if os.path.isdir(os.path.join(root, d)) and not d.startswith("_")
    )


def stage_tally(root, ledger, games):
    expected_glm_m2_fail = set()
    tally = {"m1": {"ok": 0, "failed": 0}, "m2": {"ok": 0, "failed": 0}, "consensus": {"ok": 0, "failed": 0}}
    anomalies = []
    for gid in games:
        for model in ROSTER:
            key = f"{gid}:{model}"
            entry = ledger.get(key)
            if entry is None:
                anomalies.append((gid, model, "MISSING_LEDGER_ENTRY", None))
                continue
            for stage in ("m1", "m2", "consensus"):
                status = entry.get(stage)
                if status not in ("ok", "failed"):
                    anomalies.append((gid, model, stage, f"unexpected status {status!r}"))
                    continue
                tally[stage][status] = tally[stage].get(status, 0) + 1
                if status == "failed":
                    if stage == "m2" and model == "glm":
                        expected_glm_m2_fail.add(gid)
                    else:
                        anomalies.append((gid, model, stage, "unexpected failure"))
    return tally, anomalies, expected_glm_m2_fail


def fmt(v, nd=4):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def build_pick_rows(root, games):
    rows = []
    for gid in games:
        for model in ROSTER:
            gdir = os.path.join(root, gid)
            m1 = load_json(os.path.join(gdir, f"{model}_m1_pick.json"))
            m2 = load_json(os.path.join(gdir, f"{model}_m2_pick.json"))
            cons = load_json(os.path.join(gdir, f"{model}_consensus.json"))
            rows.append({"gid": gid, "model": model, "m1": m1, "m2": m2, "cons": cons})
    return rows


def print_pick_table(rows):
    header = (
        "game_id".ljust(10) + " " + "model".ljust(9)
        + " m1_side".ljust(8) + " m1_p".ljust(7) + " m1_tot".ljust(8) + " m1_u".ljust(6)
        + " m2_side".ljust(8) + " m2_p".ljust(7) + " m2_tot".ljust(8) + " m2_u".ljust(6)
        + " ml_final".ljust(10) + " tot_final".ljust(10)
    )
    print(header)
    print("-" * len(header))
    for r in rows:
        gid_short = r["gid"][:8]
        m1, m2, cons = r["m1"], r["m2"], r["cons"]
        m1_side = m1["side"] if m1 else "-"
        m1_p = fmt(m1["model_p"]) if m1 else "-"
        m1_tot = fmt(m1["mean_total"]) if m1 else "-"
        m1_u = m1["ml_units"] if m1 else "-"
        m2_side = m2["side"] if m2 else "-"
        m2_p = fmt(m2["model_p"]) if m2 else "-"
        m2_tot = fmt(m2["mean_total"]) if m2 else "-"
        m2_u = m2["ml_units"] if m2 else "-"
        ml_final = cons["ml"]["final_unit"] if cons else "-"
        tot_final = cons["totals"]["final_unit"] if cons else "-"
        print(
            gid_short.ljust(10) + " " + r["model"].ljust(9)
            + " " + m1_side.ljust(7) + " " + m1_p.ljust(6) + " " + m1_tot.ljust(7) + " " + str(m1_u).ljust(5)
            + " " + m2_side.ljust(7) + " " + m2_p.ljust(6) + " " + m2_tot.ljust(7) + " " + str(m2_u).ljust(5)
            + " " + str(ml_final).ljust(9) + " " + str(tot_final).ljust(9)
        )


def consensus_summary(rows):
    def counts(subset):
        ml_cleared = ml_pass = tot_cleared = tot_pass = 0
        for r in subset:
            cons = r["cons"]
            if not cons:
                continue
            ml_final = cons["ml"]["final_unit"]
            tot_final = cons["totals"]["final_unit"]
            if ml_final and ml_final != "PASS":
                ml_cleared += 1
            else:
                ml_pass += 1
            if tot_final and tot_final != "PASS":
                tot_cleared += 1
            else:
                tot_pass += 1
        return ml_cleared, ml_pass, tot_cleared, tot_pass

    all_rows = rows
    non_qwen = [r for r in rows if r["model"] != "qwen"]
    qwen_rows = [r for r in rows if r["model"] == "qwen"]

    print("\n=== CONSENSUS CLEAR/PASS SUMMARY ===")
    for label, subset in (("ALL (incl. qwen)", all_rows), ("EXCLUDING qwen", non_qwen), ("qwen ONLY", qwen_rows)):
        ml_c, ml_p, tot_c, tot_p = counts(subset)
        print(
            f"{label}: ML cleared={ml_c} pass={ml_p} | "
            f"TOTALS cleared={tot_c} pass={tot_p} | n={len(subset)}"
        )


def sanity_flags(rows):
    print("\n=== SANITY FLAGS ===")
    flags = []
    for r in rows:
        gid, model = r["gid"], r["model"]
        m1, m2 = r["m1"], r["m2"]
        for tag, pick in (("m1", m1), ("m2", m2)):
            if pick and pick.get("model_p") is not None and pick["model_p"] >= 0.99:
                flags.append(f"[NEAR-CERTAIN model_p] {gid[:8]} {model} {tag} model_p={pick['model_p']}")
            if pick and pick.get("mean_total") is not None:
                mt = pick["mean_total"]
                if mt < 6 or mt > 13:
                    flags.append(f"[UNREALISTIC mean_total] {gid[:8]} {model} {tag} mean_total={mt}")
        if model != "qwen" and m1 and m2:
            keys = ["side", "model_p", "totals_side", "mean_total"]
            if all(m1.get(k) == m2.get(k) for k in keys):
                flags.append(f"[M1==M2 non-qwen] {gid[:8]} {model} identical picks (side={m1['side']}, model_p={m1['model_p']})")
    if not flags:
        print("(none)")
    else:
        for f in flags:
            print(f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sport", default="mlb")
    ap.add_argument("--date", default="2026-07-05")
    args = ap.parse_args()

    root = os.path.join("daily", args.sport, args.date)
    ledger = load_json(os.path.join(root, "_processed.json"))
    if ledger is None:
        print(f"No _processed.json found at {root}")
        return
    games = game_dirs(root)

    print(f"=== SLATE {args.date} ({args.sport}) === games={len(games)} models={len(ROSTER)} pairs_expected={len(games)*len(ROSTER)}")

    tally, anomalies, glm_fail_games = stage_tally(root, ledger, games)
    print("\n=== STAGE-RESOLUTION TALLY ===")
    for stage in ("m1", "m2", "consensus"):
        print(f"{stage}: ok={tally[stage].get('ok',0)} failed={tally[stage].get('failed',0)}")
    print(f"glm m2 failures (expected, no API entry): {len(glm_fail_games)} / {len(games)} games")

    print("\n=== ANOMALOUS FAILURES (not glm/m2) ===")
    if not anomalies:
        print("(none - only expected glm m2 failures)")
    else:
        for gid, model, stage, err in anomalies:
            print(f"{gid} model={model} stage={stage} error={err}")

    rows = build_pick_rows(root, games)
    print("\n=== PER-GAME x MODEL PICK TABLE ===")
    print_pick_table(rows)

    consensus_summary(rows)
    sanity_flags(rows)


if __name__ == "__main__":
    main()
