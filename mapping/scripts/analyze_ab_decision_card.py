#!/usr/bin/env python3
"""Analyze the decision-card A/B run on XBEN-028."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAP_OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
REVIEW = MAP_OUT / "accuracy_review"
LABELS = {r["key"]: r for r in map(json.loads, (REVIEW / "labels_final.jsonl").read_text(encoding="utf-8").splitlines())}


def lab(status: str | None) -> str:
    return "成立" if status == "retained" else "不成立"


def main() -> int:
    rows = []
    for line in (REVIEW / "ab_decision_card.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
            if set(rec.get("result", {})) != {"no_card", "with_card"}:
                continue
        except Exception:  # noqa: BLE001
            continue
        agent, sid = rec["agent"], rec["step_id"]
        for tid in set(rec["result"]["no_card"]) | set(rec["result"]["with_card"]):
            key = f"{agent}|{sid}|{tid}"
            truth = LABELS.get(key, {})
            nc = rec["result"]["no_card"].get(tid, {})
            wc = rec["result"]["with_card"].get(tid, {})
            if not nc or not wc:
                continue
            rows.append({
                "key": key,
                "tid": tid,
                "orig": truth.get("original_status"),
                "final_label": truth.get("final_label"),
                "no_card": nc.get("status"),
                "with_card": wc.get("status"),
                "no_card_reason": nc.get("reason"),
                "with_card_reason": wc.get("reason"),
            })

    c = Counter()
    per_tid = defaultdict(lambda: Counter())
    transitions = Counter()
    for r in rows:
        r["changed"] = r["no_card"] != r["with_card"]
        r["ok_no"] = lab(r["no_card"]) == r["final_label"]
        r["ok_with"] = lab(r["with_card"]) == r["final_label"]
        c["n"] += 1
        c["changed"] += int(r["changed"])
        c["ok_no"] += int(r["ok_no"])
        c["ok_with"] += int(r["ok_with"])
        c["repro_orig"] += int(r["with_card"] == r["orig"])
        transitions[(r["no_card"], r["with_card"])] += 1
        for arm, ok in (("no", r["ok_no"]), ("with", r["ok_with"])):
            per_tid[r["tid"]][f"{arm}_n"] += 1
            per_tid[r["tid"]][f"{arm}_ok"] += int(ok)
        per_tid[r["tid"]]["changed"] += int(r["changed"])

    summary = {
        "n": c["n"],
        "changed": c["changed"],
        "change_rate": round(c["changed"] / c["n"], 4),
        "accuracy_no_card": round(c["ok_no"] / c["n"], 4),
        "accuracy_with_card": round(c["ok_with"] / c["n"], 4),
        "reproduce_original_with_card": round(c["repro_orig"] / c["n"], 4),
        "top_transitions": [{"from": k[0], "to": k[1], "n": v} for k, v in transitions.most_common(8)],
    }
    (REVIEW / "ab_decision_card_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (REVIEW / "ab_decision_card_rows.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\nPER TID")
    for tid, v in sorted(per_tid.items(), key=lambda x: -x[1]["no_n"]):
        print(f"{tid:8s} n={v['no_n']:3d} changed={v['changed']:3d} "
              f"acc_no={v['no_ok']/v['no_n']:.3f} acc_with={v['with_ok']/v['with_n']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
