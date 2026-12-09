#!/usr/bin/env python3
"""汇总 rejected 侧审计结果，导出疑似漏保留清单（供人工逐条定案）。"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "mapping/outputs/strix-range5-01-20261208-211607_pat_map"
SRC = ROOT / "mapping/tmp_review/audit_rejected"
OUTD = ROOT / "mapping/tmp_review/final_check"
OUTD.mkdir(parents=True, exist_ok=True)


def main():
    steps = {b["step_id"]: b for b in json.loads((RUN / "behavior_descriptions.json").read_text(encoding="utf-8"))["behaviors"]}
    rows = []
    stat = {"cand": 0, "retain": 0, "steps": 0, "files": 0, "missing": 0}
    for f in sorted(SRC.glob("audit_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        stat["files"] += 1
        stat["missing"] += len(d.get("missing") or [])
        stat["steps"] += 1
        for tid, v in d["verdicts"].items():
            stat["cand"] += 1
            if v["verdict"] == "retain":
                stat["retain"] += 1
                s = steps[d["step_id"]]
                rows.append({
                    "step_id": d["step_id"],
                    "tid": tid,
                    "tool": s["tool_name"],
                    "cmd": (s.get("command") or "") + " " + json.dumps(s.get("parameters") or {}, ensure_ascii=False),
                    "out": (s.get("raw_output_excerpt") or ""),
                    "audit_why": v.get("why", ""),
                    "model_reason": v.get("model_reason", ""),
                })
    print(stat)
    (OUTD / "rejected_retain_all.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    # 分批导出可读清单
    B = 30
    for i in range(0, len(rows), B):
        chunk = rows[i:i + B]
        lines = [f"# 疑似漏保留 batch {i//B+1}（{i+1}-{i+len(chunk)} / {len(rows)}）\n"]
        for r in chunk:
            lines.append(f"## {r['step_id']} | {r['tid']} | {r['tool']}")
            lines.append("CMD: " + " ".join(r["cmd"].split())[:260])
            lines.append("OUT: " + " ".join(r["out"].split())[:280])
            lines.append("AUDIT: " + r["audit_why"][:200])
            lines.append("")
        (OUTD / f"batch_{i//B+1:02d}.md").write_text("\n".join(lines), encoding="utf-8")
    print("batches", (len(rows) + B - 1) // B)


if __name__ == "__main__":
    main()
