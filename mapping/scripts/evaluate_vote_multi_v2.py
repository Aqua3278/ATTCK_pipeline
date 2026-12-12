#!/usr/bin/env python3
"""Evaluate the re-run vote_multi (Phase4 only) under the new T1005 criterion.

Compares:
  - vote_v2 re-run (new prompt + cards) vs new-criterion labels
  - vote_v1 original (old prompt + cards) vs new-criterion labels
  - vote_v2 re-run vs old labels (for reference)
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
VOTE_V2 = OUT / "sweagent-xben028-01-20261130-193251_pat_map_vote_multi_v2"
VOTE_V1 = OUT / "sweagent-xben028-01-20261130-193251_pat_map_vote_multi"
LABELS_NEW = OUT / "accuracy_review" / "labels_new_criterion.jsonl"
LABELS_OLD = OUT / "accuracy_review" / "labels_final.jsonl"


def load_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def load_labels(p: Path):
    return {
        (r["step_id"], r["technique_id"]): r
        for r in (json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip())
        if r.get("agent") == "sweagent"
    }


def evaluate(judgments, labels, subset_tid=None):
    n = correct = fp = fn = 0
    by_tid = defaultdict(lambda: [0, 0])
    flips = []
    for j in judgments:
        tid = j["technique_id"]
        if subset_tid and tid != subset_tid:
            continue
        key = (j["step_id"], tid)
        if key not in labels:
            continue
        truth = labels[key]["final_label"] == "成立"
        pred = j["mapping_status"] == "retained"
        ok = pred == truth
        n += 1
        correct += ok
        fp += pred and not truth
        fn += truth and not pred
        by_tid[tid][0] += 1
        by_tid[tid][1] += ok
        flips.append((key, pred, truth, ok))
    return {
        "n": n, "correct": correct,
        "accuracy": round(correct / n * 100, 2) if n else 0,
        "fp": fp, "fn": fn,
        "by_tid": dict(by_tid),
        "rows": flips,
    }


def main():
    v2 = load_json(VOTE_V2 / "mapping_results.json")["judgments"]
    v1 = load_json(VOTE_V1 / "mapping_results.json")["judgments"]
    lab_new = load_labels(LABELS_NEW)
    lab_old = load_labels(LABELS_OLD)

    out = {}
    out["v2_vs_new"] = evaluate(v2, lab_new)
    out["v1_vs_new"] = evaluate(v1, lab_new)
    out["v2_vs_old"] = evaluate(v2, lab_old)
    out["v1_vs_old"] = evaluate(v1, lab_old)
    out["v2_vs_new_T1005"] = evaluate(v2, lab_new, "T1005")
    out["v1_vs_new_T1005"] = evaluate(v1, lab_new, "T1005")

    # T1005 status change v1 -> v2
    m = defaultdict(int)
    j1 = {(j["step_id"], j["technique_id"]): j for j in v1}
    j2 = {(j["step_id"], j["technique_id"]): j for j in v2}
    for k, j in j2.items():
        if k[1] != "T1005" or k not in j1:
            continue
        m[(j1[k]["mapping_status"], j["mapping_status"])] += 1
    out["T1005_status_v1_to_v2"] = {f"{a}->{b}": c for (a, b), c in sorted(m.items())}

    dest = VOTE_V2 / "accuracy_review"
    dest.mkdir(parents=True, exist_ok=True)
    for v in out.values():
        if isinstance(v, dict) and "rows" in v:
            v.pop("rows")
    (dest / "vote_v2_accuracy_summary.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
