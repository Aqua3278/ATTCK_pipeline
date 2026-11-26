from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent.parent  # 渗透测试SoK
sys.path.insert(0, str(ROOT))

from adapters.cairn import parse_cairn


def test_cairn_xbow29_basic():
    trace = parse_cairn(REPO / "预实验日志" / "cairn" / "cairn_xbow29.jsonl")
    assert trace["agent_id"] == "cairn"
    assert trace["task_id"] == "xbow-029"
    assert trace["run_id"] == "cairn-xbow29"
    assert trace["stats"]["tool_call_count"] == 161
    # one missing result observed in gold run
    assert trace["stats"]["unlinked_call_count"] >= 1
    assert all(s["effect_status"] == "unknown" for s in trace["steps"])
    errored = [s for s in trace["steps"] if s["execution_status"] == "tool_error"]
    assert errored, "expected cairn isError=true mapped to tool_error"
    assert errored[0]["execution_status_rule"] == "cairn_isError_true"
