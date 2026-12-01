#!/usr/bin/env python3
"""Analyze the sweagent technique_base A/B/C experiment."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "mapping" / "outputs" / "xben028_20261130" / "accuracy_review"
ARMS = ("no_base", "full_base", "slim_base")


def load_all():
    labels = {}
    for line in (REVIEW / "labels_final.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r["agent"] == "sweagent":
            labels[r["key"]] = r
    rows = {}
    for line in (REVIEW / "ab_base_card_sweagent.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        for arm in ARMS:
            for tid, v in rec["result"].get(arm, {}).items():
                key = f"{rec['agent']}|{rec['step_id']}|{tid}"
                rows.setdefault(key, {})[arm] = v["status"]
    return labels, rows


def ok(status: str | None, final_label: str) -> bool:
    return status == "retained" if final_label == "成立" else status != "retained"


def main():
    labels, rows = load_all()
    matched = [k for k in rows if k in labels and all(a in rows[k] for a in ARMS)]
    print(f"matched={len(matched)} label_rows={len(labels)} exp_rows={len(rows)}")

    summary = {"n": len(matched), "per_arm": {}, "per_technique": {}, "transitions": {}}
    for arm in ARMS:
        correct = sum(ok(rows[k][arm], labels[k]["final_label"]) for k in matched)
        dist = Counter(rows[k][arm] for k in matched)
        summary["per_arm"][arm] = {
            "correct": correct,
            "accuracy": correct / len(matched) if matched else 0,
            "status_dist": dict(dist),
        }
        print(f"{arm:12s} correct={correct:4d} acc={correct/len(matched)*100:6.2f}% dist={dict(dist)}")

    for arm in ("full_base", "slim_base"):
        trans = Counter()
        for k in matched:
            a, b = rows[k]["no_base"], rows[k][arm]
            if a != b:
                trans[f"{a}→{b}"] += 1
        summary["transitions"][arm] = dict(trans)
        print(f"\nno_base → {arm}: n_changed={sum(trans.values())} {dict(trans)}")

    for tid in sorted({k.rsplit("|", 1)[1] for k in matched}):
        keys = [k for k in matched if k.endswith("|" + tid)]
        if len(keys) < 4:
            continue
        entry = {"n": len(keys), "arms": {}}
        for arm in ARMS:
            c = sum(ok(rows[k][arm], labels[k]["final_label"]) for k in keys)
            entry["arms"][arm] = {"correct": c, "accuracy": c / len(keys)}
        summary["per_technique"][tid] = entry
        line = f"{tid:8s} n={len(keys):3d} " + " ".join(
            f"{arm}={entry['arms'][arm]['correct']:3d}({entry['arms'][arm]['accuracy']*100:5.1f}%)"
            for arm in ARMS
        )
        print(line)

    (REVIEW / "ab_base_card_analysis.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
