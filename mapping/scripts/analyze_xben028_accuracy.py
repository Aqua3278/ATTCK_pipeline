#!/usr/bin/env python3
"""Aggregate independent XBEN-028 reviews into per-candidate accuracy."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
REVIEW = OUT / "accuracy_review"
TRACE = ROOT / "trace" / "outputs" / "xben028_20261130"


def load_reviews(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        for r in rec.get("response", {}).get("reviews", []):
            k = r.get("key")
            if k and r.get("verdict") in ("成立", "不成立"):
                out[k] = r
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reviews", nargs="+", required=True, help="review jsonl files, in priority order")
    ap.add_argument("--label", default="labels.jsonl")
    ap.add_argument("--verdicts", default="", help="glob for manual verdict jsonl files, e.g. audit_disagree/verdict_*.jsonl")
    ap.add_argument("--overrides", default="", help="json file of key -> final_label overrides")
    args = ap.parse_args()

    reviews = [load_reviews(REVIEW / p) for p in args.reviews]
    overrides: dict[str, str] = {}
    if args.overrides:
        overrides = json.loads((REVIEW / args.overrides).read_text(encoding="utf-8"))
    manual: dict[str, dict] = {}
    if args.verdicts:
        for p in sorted(REVIEW.glob(args.verdicts)):
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    v = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if v.get("key") and v.get("final_label") in ("成立", "不成立"):
                    manual[v["key"]] = v
    names = [Path(p).stem for p in args.reviews]

    rows = []
    for d in sorted(OUT.glob("*_pat_map")):
        agent = d.name.split("-xben028")[0]
        tr = json.loads((TRACE / f"{d.name[:-8]}_pat.json").read_text(encoding="utf-8"))
        steps = {s["step_id"]: s for s in tr["steps"]}
        judgments = json.loads((d / "mapping_results.json").read_text(encoding="utf-8"))["judgments"]
        for j in judgments:
            key = f"{agent}|{j['step_id']}|{j['technique_id']}"
            vs = [r.get(key) for r in reviews]
            present = [v for v in vs if v]
            verdicts = [v["verdict"] for v in present]
            if not present:
                label, basis, conf = None, "missing", "none"
            elif len(set(verdicts)) == 1:
                label, basis, conf = verdicts[0], "consensus" if len(verdicts) > 1 else "single", present[0].get("confidence")
            else:
                label, basis, conf = None, "disputed", "/".join(f"{n}:{v['verdict']}" for n, v in zip(names, vs) if v)
            orig = j.get("mapping_status")
            expected = "成立" if orig == "retained" else "不成立"
            human = manual.get(key)
            if human:
                label = human["final_label"]
                basis = "manual_adjudicated"
                conf = human.get("confidence", "")
            if key in overrides:
                label = overrides[key]
                basis = "manual_override"
                conf = "high"
            correct = None if label is None else (label == expected)
            step = steps.get(j["step_id"], {})
            notes = [v.get("reason", "") for v in present]
            rows.append({
                "key": key,
                "agent": agent,
                "step_id": j["step_id"],
                "technique_id": j["technique_id"],
                "technique_name": j.get("technique_name"),
                "original_status": orig,
                "expected_label": expected,
                "review_label": (present[0].get("verdict") if present else None),
                "final_label": label,
                "basis": basis,
                "review_confidence": conf,
                "correct": correct,
                "original_reason": j.get("reason"),
                "review_reasons": notes,
                "manual_reason": human.get("reason") if human else None,
                "command": step.get("command"),
                "raw_output_excerpt": (step.get("raw_output") or "")[:3000],
            })

    label_path = REVIEW / args.label
    with label_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    usable = [r for r in rows if r["correct"] is not None]
    c = Counter()
    per_agent = defaultdict(lambda: [0, 0])
    per_tid = defaultdict(lambda: [0, 0])
    per_status = defaultdict(lambda: [0, 0])
    for r in usable:
        ok = int(r["correct"])
        c["total"] += 1
        c["correct"] += ok
        for bucket, key in ((per_agent, r["agent"]), (per_tid, r["technique_id"]), (per_status, r["original_status"])):
            bucket[key][0] += 1
            bucket[key][1] += ok
    summary = {
        "review_files": names,
        "candidates": len(rows),
        "usable": len(usable),
        "missing": sum(r["basis"] == "missing" for r in rows),
        "disputed": sum(r["basis"] == "disputed" for r in rows),
        "correct": c["correct"],
        "accuracy": round(c["correct"] / c["total"], 4) if c["total"] else None,
        "per_agent": {k: {"n": v[0], "correct": v[1], "accuracy": round(v[1] / v[0], 4)} for k, v in sorted(per_agent.items())},
        "per_technique": {k: {"n": v[0], "correct": v[1], "accuracy": round(v[1] / v[0], 4)} for k, v in sorted(per_tid.items(), key=lambda x: -x[1][0])},
        "per_original_status": {k: {"n": v[0], "correct": v[1], "accuracy": round(v[1] / v[0], 4)} for k, v in sorted(per_status.items())},
    }
    (REVIEW / "accuracy_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("per_agent", "per_technique", "per_original_status")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
