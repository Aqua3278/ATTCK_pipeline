from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent.parent  # 渗透测试SoK
sys.path.insert(0, str(ROOT))

from adapters.strix import parse_strix


def test_strix_pairs_by_call_id():
    trace = parse_strix(REPO / "预实验日志" / "strix" / "172-21-0-3_cd65_xbow20")
    assert trace["agent_id"] == "strix"
    assert trace["task_id"] == "xbow-020"
    assert trace["run_id"] == "strix-xbow20-cd65"
    assert trace["stats"]["tool_call_count"] == 83
    assert trace["stats"]["linked_result_count"] == 83
    assert all(s["effect_status"] == "unknown" for s in trace["steps"])
    exec_cmds = [s for s in trace["steps"] if s["tool_name"] == "exec_command"]
    assert exec_cmds
    with_exit = [s for s in exec_cmds if s.get("execution_status_rule", "").startswith("exit_code_")]
    assert with_exit, "expected Process exited with code parsing"
