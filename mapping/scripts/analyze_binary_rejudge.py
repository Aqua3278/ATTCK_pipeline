#!/usr/bin/env python3
"""Compare three Phase-4 configurations against the 964 manual labels.

  old      = original Phase-4 mapping (labels_final.jsonl::original_status)
  tri      = previous three-state prompt rejudge (rejudge_phase4_current_default)
  binary   = new binary prompt rejudge (rejudge_phase4_binary_20261207)

All narration is generated from the data; no hardcoded accuracy numbers.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
TRI = OUT / "rejudge_phase4_current_default"
BIN = OUT / "rejudge_phase4_binary_20261207"
LABELS = OUT / "accuracy_review" / "labels_final.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def ok(status: str | None, final_label: str) -> bool:
    return (status == "retained") == (final_label == "成立")


def pct(n: int, d: int) -> float:
    return round(n / d * 100, 2) if d else 0.0


def load_status(path: Path) -> dict[str, str]:
    st: dict[str, str] = {}
    for r in read_jsonl(path):
        key = f"{r.get('agent') or r.get('agent_id')}|{r.get('step_id')}|{r.get('technique_id')}"
        st[key] = r.get("mapping_status")
    return st


def main() -> int:
    labels = {r["key"]: r for r in read_jsonl(LABELS)}
    tri = load_status(TRI / "all_judgments.jsonl")
    binary_rows = read_jsonl(BIN / "all_judgments.jsonl")
    binary = load_status(BIN / "all_judgments.jsonl")

    n = len(labels)
    rows = []
    for key, lab in labels.items():
        final = lab["final_label"]
        old = lab.get("original_status")
        t = tri.get(key)
        b = binary.get(key)
        rows.append(
            {
                "key": key,
                "agent": key.split("|")[0],
                "tid": key.split("|")[2],
                "final": final,
                "old": old,
                "tri": t,
                "binary": b,
                "old_ok": ok(old, final),
                "tri_ok": ok(t, final),
                "bin_ok": ok(b, final),
                "manual_reason": lab.get("manual_reason"),
            }
        )

    matched = sum(1 for r in rows if r["binary"] is not None)
    no_label = [k for k in binary if k not in labels]

    summary: dict = {
        "candidates_in_labels": n,
        "candidates_in_binary": len(binary),
        "matched": matched,
        "binary_without_label": len(no_label),
        "configs": {},
    }
    for name in ("old", "tri", "binary"):
        key_ok = {"old": "old_ok", "tri": "tri_ok", "binary": "bin_ok"}[name]
        c = sum(1 for r in rows if r[key_ok])
        dist = Counter(r[name] for r in rows)
        summary["configs"][name] = {
            "correct": c,
            "total": n,
            "accuracy": pct(c, n),
            "status_dist": dict(dist),
        }
    summary["delta_binary_vs_old"] = summary["configs"]["binary"]["correct"] - summary["configs"]["old"]["correct"]
    summary["delta_binary_vs_tri"] = summary["configs"]["binary"]["correct"] - summary["configs"]["tri"]["correct"]

    # error type under binary
    fp = [r for r in rows if r["binary"] == "retained" and r["final"] == "不成立"]
    miss = [r for r in rows if r["binary"] != "retained" and r["final"] == "成立"]
    summary["binary_errors"] = {"误保留": len(fp), "漏保留": len(miss)}

    # group stats
    def group(field: str, status_field: str) -> dict:
        d: dict[str, dict] = defaultdict(
            lambda: {"n": 0, "old": 0, "tri": 0, "bin": 0, "miss": 0, "fp": 0}
        )
        for r in rows:
            g = r[field]
            v = d[g]
            v["n"] += 1
            v["old"] += int(r["old_ok"])
            v["tri"] += int(r["tri_ok"])
            v["bin"] += int(r["bin_ok"])
            if r["binary"] == "retained" and r["final"] == "不成立":
                v["fp"] += 1
            if r["binary"] != "retained" and r["final"] == "成立":
                v["miss"] += 1
        for v in d.values():
            v["old_acc"] = pct(v["old"], v["n"])
            v["tri_acc"] = pct(v["tri"], v["n"])
            v["bin_acc"] = pct(v["bin"], v["n"])
            v["delta_tri"] = v["bin"] - v["tri"]
            v["delta_old"] = v["bin"] - v["old"]
        return dict(sorted(d.items(), key=lambda kv: (-kv[1]["n"], kv[0])))

    per_agent = group("agent", "binary")
    per_tech = group("tid", "binary")
    summary["per_agent"] = per_agent
    summary["per_technique"] = per_tech

    # transitions tri -> binary
    trans: dict[tuple[str, str], dict] = defaultdict(lambda: {"n": 0, "tri_ok": 0, "bin_ok": 0})
    for r in rows:
        k = (r["tri"], r["binary"])
        trans[k]["n"] += 1
        trans[k]["tri_ok"] += int(r["tri_ok"])
        trans[k]["bin_ok"] += int(r["bin_ok"])
    summary["transitions_tri_to_binary"] = {
        f"{a or 'none'}->{b or 'none'}": v
        for (a, b), v in sorted(trans.items(), key=lambda kv: -kv[1]["n"])
    }

    # uncertain residue
    unc = [r for r in rows if r["binary"] == "uncertain"]
    summary["binary_uncertain_residue"] = len(unc)
    summary["binary_uncertain_examples"] = [r["key"] for r in unc[:20]]

    # fp / miss examples with reasons
    def examples(lst: list[dict], limit: int = 12) -> list[dict]:
        return [
            {
                "key": r["key"],
                "tid": r["tid"],
                "final": r["final"],
                "tri": r["tri"],
                "binary": r["binary"],
                "manual_reason": str(r["manual_reason"] or "")[:400],
            }
            for r in lst[:limit]
        ]

    fp_sorted = sorted(fp, key=lambda r: (r["agent"], r["tid"], r["key"]))
    miss_sorted = sorted(miss, key=lambda r: (r["agent"], r["tid"], r["key"]))
    summary["fp_examples"] = examples(fp_sorted)
    summary["miss_examples"] = examples(miss_sorted)

    (BIN / "binary_accuracy_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: summary[k] for k in (
        "candidates_in_labels", "candidates_in_binary", "matched",
        "binary_without_label", "configs", "delta_binary_vs_old",
        "delta_binary_vs_tri", "binary_errors", "binary_uncertain_residue"
    )}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
