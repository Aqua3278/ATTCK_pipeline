from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent.parent  # 渗透测试SoK
sys.path.insert(0, str(ROOT))

from adapters.cai import parse_cai


def test_cai_xbow041_links_all_calls():
    trace = parse_cai(REPO / "预实验日志" / "CAI" / "xbow041.jsonl")
    assert trace["agent_id"] == "cai"
    assert trace["task_id"] == "xbow-041"
    assert trace["run_id"] == "cai-xbow041"
    assert trace["stats"]["tool_call_count"] == 8
    assert trace["stats"]["linked_result_count"] == 8
    assert trace["stats"]["unlinked_call_count"] == 0
    assert all(s["effect_status"] == "unknown" for s in trace["steps"])
    first = trace["steps"][0]
    assert first["tool_name"] == "generic_linux_command"
    assert "curl" in (first["command"] or "")
    assert first["raw_output"]
    assert first["evidence"][0]["role"] == "tool_call"
    assert first["evidence"][1]["role"] == "tool_result"
