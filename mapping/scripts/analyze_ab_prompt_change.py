#!/usr/bin/env python3
"""Analyze the sweagent before/prompt_only/after A/B/C experiment."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "mapping" / "outputs" / "xben028_20261130" / "accuracy_review"
ARMS = ("before", "prompt_only", "after")


def load_labels() -> dict[str, dict]:
    out = {}
    for line in (REVIEW / "labels_final.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out[r["key"]] = r
    return out


def load_ab(path: Path) -> dict[str, dict]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        per_arm = r["result"]
        tids = set()
        for arm in ARMS:
            tids.update(per_arm.get(arm, {}).keys())
        for tid in tids:
            key = f"{r['agent']}|{r['step_id']}|{tid}"
            out[key] = {
                a: per_arm.get(a, {}).get(tid, {}).get("status") for a in ARMS
            }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ab", default="ab_prompt_change_sweagent.jsonl")
    args = ap.parse_args()

    labels = load_labels()
    ab = load_ab(REVIEW / args.ab)
    keys = [k for k in ab if k in labels]
    print(f"matched={len(keys)} ab={len(ab)} labels_sweagent={sum(1 for k in labels if k.startswith('sweagent|'))}")

    rows = []
    for k in keys:
        lab = labels[k]
        truth = lab["final_label"]
        rows.append({
            "key": k,
            "tid": k.rsplit("|", 1)[1],
            "orig": lab["original_status"],
            "truth": truth,
            **{a: ab[k][a] for a in ARMS},
        })

    def acc(status: str | None, truth: str) -> bool:
        if status is None:
            return False
        return (status == "retained") == (truth == "成立")

    print("\n=== OVERALL ===")
    for a in ARMS:
        ok = sum(acc(r[a], r["truth"]) for r in rows)
        n = sum(r[a] is not None for r in rows)
        print(f"{a:12s} n={n:3d} correct={ok:3d} accuracy={ok/len(rows)*100:6.2f}%")

    print("\n=== STATUS DISTRIBUTION ===")
    for a in ARMS:
        print(a, dict(Counter(r[a] for r in rows)))

    print("\n=== before -> after TRANSITIONS ===")
    trans = Counter()
    for r in rows:
        trans[(r["before"], r["after"])] += 1
    for (b, a), n in trans.most_common():
        mark = " *" if b != a else ""
        print(f"{str(b):10s} -> {str(a):10s} {n:3d}{mark}")

    print("\n=== TARGET EFFECTS ===")
    u_true = [r for r in rows if r["orig"] == "uncertain" and r["truth"] == "成立"]
    u_false = [r for r in rows if r["orig"] == "uncertain" and r["truth"] == "不成立"]
    ret = [r for r in rows if r["orig"] == "retained" and r["truth"] == "成立"]
    rej = [r for r in rows if r["orig"] == "rejected" and r["truth"] == "不成立"]

    def grp(name: str, xs: list[dict], target: str):
        print(f"\n{name} (n={len(xs)}) target={target}")
        for a in ARMS:
            hit = sum(r[a] == target for r in xs)
            ok = sum(acc(r[a], r["truth"]) for r in xs)
            print(f"  {a:12s} reached_target={hit:3d} correct={ok:3d} ({ok/len(xs)*100 if xs else 0:.1f}%)")

    grp("orig uncertain / should be 成立", u_true, "retained")
    grp("orig uncertain / should be 不成立", u_false, "rejected")
    grp("orig retained / truly 成立", ret, "retained")
    grp("orig rejected / truly 不成立", rej, "rejected")

    print("\n=== BY TECHNIQUE ===")
    byt = defaultdict(list)
    for r in rows:
        byt[r["tid"]].append(r)
    for tid, xs in sorted(byt.items(), key=lambda kv: -len(kv[1])):
        parts = []
        for a in ARMS:
            ok = sum(acc(r[a], r["truth"]) for r in xs)
            parts.append(f"{a}={ok}/{len(xs)}")
        print(f"{tid:8s} n={len(xs):3d}  " + "  ".join(parts))

    print("\n=== REPRODUCTION CHECK (before vs original status) ===")
    same = sum(r["before"] == r["orig"] for r in rows)
    print(f"before==orig: {same}/{len(rows)} = {same/len(rows)*100:.2f}%")

    out = REVIEW / "ab_prompt_change_analysis.json"
    summary = {
        "matched": len(rows),
        "per_arm": {
            a: {
                "correct": sum(acc(r[a], r["truth"]) for r in rows),
                "accuracy": sum(acc(r[a], r["truth"]) for r in rows) / len(rows),
                "status_dist": dict(Counter(r[a] for r in rows)),
            }
            for a in ARMS
        },
        "before_equals_original": same / len(rows),
        "transitions": {f"{b}->{a}": n for (b, a), n in trans.items()},
    }
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nsaved {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
