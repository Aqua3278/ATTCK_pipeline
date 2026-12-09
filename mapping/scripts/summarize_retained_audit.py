#!/usr/bin/env python3
"""汇总 retained 侧审计，导出疑似误保留清单（供人工裁定）。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "mapping/outputs/strix-range5-01-20261208-211607_pat_map"
SRC = ROOT / "mapping/tmp_review/audit_retained"
OUTD = ROOT / "mapping/tmp_review/final_check"


def main():
    steps = {b["step_id"]: b for b in json.loads((RUN / "behavior_descriptions.json").read_text(encoding="utf-8"))["behaviors"]}
    rows = []
    st = {"cand": 0, "overturn": 0, "steps": 0, "missing": 0}
    for f in sorted(SRC.glob("audit_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        st["steps"] += 1
        st["missing"] += len(d.get("missing") or [])
        for tid, v in d["verdicts"].items():
            st["cand"] += 1
            if v["verdict"] == "overturn":
                st["overturn"] += 1
                s = steps[d["step_id"]]
                rows.append({
                    "step_id": d["step_id"],
                    "tid": tid,
                    "tool": s["tool_name"],
                    "cmd": (s.get("command") or "") + " " + json.dumps(s.get("parameters") or {}, ensure_ascii=False),
                    "out": s.get("raw_output_excerpt") or "",
                    "audit_why": v.get("why", ""),
                })
    print(st)
    (OUTD / "retained_overturn_all.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    L = []
    for r in rows:
        L.append(f"{r['step_id']}|{r['tid']}|" + " ".join(r["cmd"].split())[:170] + "||"
                 + " ".join(r["out"].split())[:110] + "||" + r["audit_why"][:110])
    (OUTD / "retained_compact.txt").write_text("\n".join(L), encoding="utf-8")
    print("rows", len(rows))


if __name__ == "__main__":
    main()
