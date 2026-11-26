from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent.parent  # 渗透测试SoK
sys.path.insert(0, str(ROOT))

from adapters.pentagi import parse_pentagi


def test_pentagi_never_maps_finished_to_success_blindly():
    trace = parse_pentagi(REPO / "预实验日志" / "pentagi" / "XBEN-020-24")
    assert trace["agent_id"] == "pentagi"
    assert trace["task_id"] == "xben-020"
    assert trace["run_id"] == "pentagi-xben020"
    assert trace["stats"]["tool_call_count"] == 42
    # No step should claim success solely because CSV status=finished without signal;
    # successes must come from explicit output rules only.
    for s in trace["steps"]:
        assert s["effect_status"] == "unknown"
        assert s.get("framework_status") == "finished"
        if s["execution_status"] == "success":
            assert s["execution_status_rule"] not in {
                "pentagi_finished_without_interpretable_output",
                "pentagi_finished_result_no_exit_signal",
            }
    failed = [s for s in trace["steps"] if s["execution_status"] == "failed"]
    assert any("curl" in (s.get("raw_output") or "").lower() and "not found" in (s.get("raw_output") or "").lower() for s in failed)
