#!/usr/bin/env python3
"""Four-way Phase-4 comparison against the 964 manual labels.

  old  = original Phase-4 mapping (labels_final.jsonl::original_status)
  tri  = previous three-state prompt rejudge (rejudge_phase4_current_default)
  bin1 = first binary rejudge, old prompt + old code (rejudge_phase4_binary_20261207)
  bin2 = second binary rejudge, new prompt + new code (rejudge_phase4_binary_v2_20261207)

Also quantifies the two changes:
  - prompt change (B3 payload限定句) -> T1190 / T1005 migration
  - code change (evidence attribution 三档) -> evidence_location_status + counterfactual demotion
"""
from __future__ import annotations

import glob
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mapping" / "scripts"))
OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
TRI = OUT / "rejudge_phase4_current_default"
BIN1 = OUT / "rejudge_phase4_binary_20261207"
BIN2 = OUT / "rejudge_phase4_binary_v2_20261207"
LABELS = OUT / "accuracy_review" / "labels_final.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def ok(status: str | None, final_label: str) -> bool:
    return (status == "retained") == (final_label == "成立")


def pct(n: int, d: int) -> float:
    return round(n / d * 100, 2) if d else 0.0


def load_status(path: Path) -> tuple[dict[str, str], dict[str, dict]]:
    st: dict[str, str] = {}
    rows: dict[str, dict] = {}
    for r in read_jsonl(path):
        key = f"{r.get('agent') or r.get('agent_id')}|{r.get('step_id')}|{r.get('technique_id')}"
        st[key] = r.get("mapping_status")
        rows[key] = r
    return st, rows


def build_step_index() -> dict[tuple[str, str], dict]:
    idx = {}
    for f in glob.glob(str(OUT / "*_pat_map" / "behavior_descriptions.json")):
        agent_dir = os.path.basename(os.path.dirname(f)).split("-xben")[0]
        d = json.load(open(f, encoding="utf-8"))
        items = d.get("behaviors") or d.get("steps") or (list(d.values()) if isinstance(d, dict) else d)
        for b in items:
            if isinstance(b, dict):
                sid = str(b.get("step_id") or b.get("step") or "")
                if sid:
                    idx[(agent_dir, sid)] = b
    return idx


def main() -> int:
    labels = {r["key"]: r for r in read_jsonl(LABELS)}
    tri, _ = load_status(TRI / "all_judgments.jsonl")
    bin1, rows1 = load_status(BIN1 / "all_judgments.jsonl")
    bin2, rows2 = load_status(BIN2 / "all_judgments.jsonl")

    n = len(labels)
    keys = list(labels.keys())
    summary: dict = {
        "candidates_in_labels": n,
        "candidates_in_bin1": len(bin1),
        "candidates_in_bin2": len(bin2),
        "configs": {},
    }

    # ---- 1. four-way accuracy ----
    def status_of(name: str, key: str) -> str | None:
        if name == "old":
            return labels[key].get("original_status")
        return {"tri": tri, "bin1": bin1, "bin2": bin2}[name].get(key)

    for name in ("old", "tri", "bin1", "bin2"):
        c = sum(1 for k in keys if ok(status_of(name, k), labels[k]["final_label"]))
        dist = Counter(status_of(name, k) for k in keys)
        summary["configs"][name] = {
            "correct": c, "total": n, "accuracy": pct(c, n),
            "status_dist": {str(k): v for k, v in dist.items()},
        }
    base = summary["configs"]["bin2"]["correct"]
    summary["delta_bin2_vs_bin1"] = base - summary["configs"]["bin1"]["correct"]
    summary["delta_bin2_vs_tri"] = base - summary["configs"]["tri"]["correct"]
    summary["delta_bin2_vs_old"] = base - summary["configs"]["old"]["correct"]

    # ---- 2. bin1 -> bin2 transition matrix ----
    trans: dict[tuple[str, str], dict] = defaultdict(lambda: {"n": 0, "bin1_ok": 0, "bin2_ok": 0, "pos": 0})
    for k in keys:
        a, b = bin1.get(k), bin2.get(k)
        pos = labels[k]["final_label"] == "成立"
        d = trans[(a, b)]
        d["n"] += 1
        d["pos"] += int(pos)
        d["bin1_ok"] += int(ok(a, labels[k]["final_label"]))
        d["bin2_ok"] += int(ok(b, labels[k]["final_label"]))
    summary["transitions_bin1_to_bin2"] = {
        f"{a or 'none'}->{b or 'none'}": v
        for (a, b), v in sorted(trans.items(), key=lambda kv: -kv[1]["n"])
    }

    # ---- 3. the 38 records demoted by old rule: what happened in bin2 ----
    old_rule_keys = {
        k for k in keys
        if "supporting_evidence not locatable" in str(rows1.get(k, {}).get("reason", ""))
    }
    r38 = {"n": len(old_rule_keys), "pos": 0, "bin1_ok": 0, "bin2_ok": 0, "bin2_retained": 0, "bin2_dist": {}}
    for k in old_rule_keys:
        r38["pos"] += int(labels[k]["final_label"] == "成立")
        r38["bin1_ok"] += int(ok(bin1.get(k), labels[k]["final_label"]))
        r38["bin2_ok"] += int(ok(bin2.get(k), labels[k]["final_label"]))
        r38["bin2_retained"] += int(bin2.get(k) == "retained")
    r38["bin2_dist"] = {str(s): v for s, v in Counter(bin2.get(k) for k in old_rule_keys).items()}
    summary["formerly_demoted_38"] = r38

    # ---- 4. evidence-location diagnostics under new code ----
    ev = Counter()
    manual = 0
    note_flag = 0
    rule_demotion = 0  # 真正的判定覆盖：reason 含旧 [RULE: 打回标记
    for k, r in rows2.items():
        ev[str(r.get("evidence_location_status"))] += 1
        manual += int(bool(r.get("needs_manual_review")))
        reason = str(r.get("reason", ""))
        note_flag += int("[NOTE:" in reason and "model verdict preserved" in reason)
        rule_demotion += int("[RULE: supporting_evidence not locatable" in reason)
    summary["evidence_location"] = {
        "dist": dict(ev), "needs_manual_review": manual,
        "diagnostic_note_flag": note_flag,
        "verdict_overridden_by_rule": rule_demotion,
    }

    # ---- 5. counterfactual: bin2 retained that OLD code would have demoted ----
    # (quantifies the code change's recovery, independent of the prompt change)
    counterfactual = {"n": 0, "pos": 0, "would_demote": 0, "would_demote_pos": 0}
    try:
        from judgment_rules import evidence_grounded_in_step
        idx = build_step_index()
        for k, r in rows2.items():
            if r.get("mapping_status") != "retained":
                continue
            counterfactual["n"] += 1
            pos = labels.get(k, {}).get("final_label") == "成立"
            counterfactual["pos"] += int(pos)
            agent = r.get("agent") or r.get("agent_id") or ""
            step = idx.get((agent, str(r.get("step_id"))))
            ev_list = r.get("supporting_evidence") or []
            if step and ev_list:
                grounded = [e for e in ev_list if evidence_grounded_in_step(str(e).strip(), step)]
                if ev_list and not grounded:
                    counterfactual["would_demote"] += 1
                    counterfactual["would_demote_pos"] += int(pos)
    except Exception as e:
        counterfactual["error"] = str(e)
    summary["counterfactual_old_code"] = counterfactual

    # ---- 6. per-technique & per-agent (four-way) ----
    def group(field: str) -> dict:
        d = defaultdict(lambda: {"n": 0, "old": 0, "tri": 0, "bin1": 0, "bin2": 0,
                                 "miss": 0, "fp": 0})
        for k in keys:
            v = d[k.split("|")[0] if field == "agent" else k.split("|")[2]]
            v["n"] += 1
            for nm in ("old", "tri", "bin1", "bin2"):
                v[nm] += int(ok(status_of(nm, k), labels[k]["final_label"]))
            b = bin2.get(k)
            if b == "retained" and labels[k]["final_label"] != "成立":
                v["fp"] += 1
            if b != "retained" and labels[k]["final_label"] == "成立":
                v["miss"] += 1
        for v in d.values():
            for nm in ("old", "tri", "bin1", "bin2"):
                v[f"{nm}_acc"] = pct(v[nm], v["n"])
            v["delta_vs_bin1"] = v["bin2"] - v["bin1"]
        return dict(sorted(d.items(), key=lambda kv: (-kv[1]["n"], kv[0])))
    summary["per_technique"] = group("tid")
    summary["per_agent"] = group("agent")

    # ---- 7. focus techniques T1190 / T1005 ----
    focus = {}
    for tid in ("T1190", "T1005"):
        sub = [k for k in keys if k.endswith("|" + tid)]
        focus[tid] = {
            "n": len(sub),
            "pos": sum(1 for k in sub if labels[k]["final_label"] == "成立"),
            "acc": {nm: pct(sum(1 for k in sub if ok(status_of(nm, k), labels[k]["final_label"])), len(sub))
                    for nm in ("old", "tri", "bin1", "bin2")},
            "dist": {nm: dict(Counter(status_of(nm, k) for k in sub))
                     for nm in ("tri", "bin1", "bin2")},
            "delta_vs_bin1": sum(1 for k in sub if ok(bin2.get(k), labels[k]["final_label"]))
                              - sum(1 for k in sub if ok(bin1.get(k), labels[k]["final_label"])),
        }
    summary["focus_techniques"] = focus

    # ---- 8. errors under bin2 ----
    fp = [k for k in keys if bin2.get(k) == "retained" and labels[k]["final_label"] != "成立"]
    miss = [k for k in keys if bin2.get(k) != "retained" and labels[k]["final_label"] == "成立"]
    summary["bin2_errors"] = {"误保留": len(fp), "漏保留": len(miss)}
    summary["bin2_uncertain_residue"] = sum(1 for k in keys if bin2.get(k) == "uncertain")

    out = BIN2 / "final_accuracy_summary.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in (
        "candidates_in_labels", "configs", "delta_bin2_vs_bin1", "delta_bin2_vs_tri",
        "delta_bin2_vs_old", "formerly_demoted_38", "evidence_location",
        "counterfactual_old_code", "focus_techniques", "bin2_errors", "bin2_uncertain_residue",
    )}, ensure_ascii=False, indent=2))
    print("\nWROTE", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
