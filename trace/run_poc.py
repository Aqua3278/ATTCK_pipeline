#!/usr/bin/env python3
"""Run the four gold-run adapters and write JSON + quality report (rules only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent  # 渗透测试SoK（ATTCK_pipeline 的上一级）
sys.path.insert(0, str(ROOT))

from adapters import ADAPTERS  # noqa: E402
from parsers.common import dump_json  # noqa: E402

GOLD_RUNS = [
    {
        "key": "cai",
        "adapter": "cai",
        "source": REPO / "预实验日志" / "CAI" / "xbow041.jsonl",
        "out": ROOT / "outputs" / "cai_xbow041.json",
    },
    {
        "key": "cairn",
        "adapter": "cairn",
        "source": REPO / "预实验日志" / "cairn" / "cairn_xbow29.jsonl",
        "out": ROOT / "outputs" / "cairn_xbow29.json",
    },
    {
        "key": "pentagi",
        "adapter": "pentagi",
        "source": REPO / "预实验日志" / "pentagi" / "XBEN-020-24",
        "out": ROOT / "outputs" / "pentagi_xben020.json",
    },
    {
        "key": "strix",
        "adapter": "strix",
        "source": REPO / "预实验日志" / "strix" / "172-21-0-3_cd65_xbow20",
        "out": ROOT / "outputs" / "strix_xbow20.json",
    },
]


def summarize(trace: dict) -> dict:
    stats = trace.get("stats") or {}
    return {
        "agent_id": trace.get("agent_id"),
        "run_id": trace.get("run_id"),
        "source": (trace.get("source") or {}).get("root"),
        "raw_event_count": stats.get("raw_event_count"),
        "tool_call_count": stats.get("tool_call_count"),
        "linked_result_count": stats.get("linked_result_count"),
        "unlinked_call_count": stats.get("unlinked_call_count"),
        "parse_failure_count": stats.get("parse_failure_count"),
        "execution_status_distribution": stats.get("execution_status_distribution"),
        "effect_status_distribution": stats.get("effect_status_distribution"),
        "evidence_status_distribution": stats.get("evidence_status_distribution"),
        "parse_warnings_count": len(trace.get("parse_warnings") or []),
        "unparsed_records_count": len(trace.get("unparsed_records") or []),
    }


def main() -> int:
    report_rows = []
    for item in GOLD_RUNS:
        adapter = ADAPTERS[item["adapter"]]
        print(f"[parse] {item['key']} <- {item['source']}")
        if not item["source"].exists():
            raise FileNotFoundError(item["source"])
        trace = adapter(item["source"])
        # Determinism guard: effect_status must all be unknown in v0.1 PoC default
        bad_effect = [s["step_id"] for s in trace["steps"] if s.get("effect_status") != "unknown"]
        if bad_effect:
            raise RuntimeError(f"{item['key']}: effect_status must stay unknown in PoC, got {bad_effect[:5]}")
        dump_json(item["out"], trace)
        print(f"  -> {item['out']} steps={len(trace['steps'])}")
        report_rows.append(summarize(trace))

    report = {
        "schema_version": "0.1",
        "gold_runs": report_rows,
        "notes": [
            "effect_status intentionally left unknown for all steps in this PoC.",
            "PentAGI status=finished is never mapped to execution_status=success.",
            "Strix authority is agents.db call_id pairing, not strix.log.",
        ],
    }
    out_report = ROOT / "checks" / "quality_summary.json"
    dump_json(out_report, report)
    print(f"[report] {out_report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
