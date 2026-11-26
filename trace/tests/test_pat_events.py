from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent.parent  # 渗透测试SoK
sys.path.insert(0, str(ROOT))

from adapters.pat_events import parse_pat_events, resolve_events_path

DEMO_DIR = (
    REPO
    / "demo-cairn-xben045-1119-2207(1).tar"
    / "demo-cairn-xben045-1119-2207(1)"
)


def test_resolve_run_dir_and_file():
    events = resolve_events_path(DEMO_DIR)
    assert events.name == "events.jsonl"
    assert resolve_events_path(events) == events


def test_demo_cairn_xben045_basic():
    assert DEMO_DIR.is_dir(), f"missing demo package: {DEMO_DIR}"
    trace = parse_pat_events(DEMO_DIR, agent_id="cairn", task_id="xben-045")
    assert trace["schema_version"] == "0.1"
    assert trace["agent_id"] == "cairn"
    assert trace["task_id"] == "xben-045"
    assert trace["run_id"].startswith("run-20261119")
    assert (trace.get("source") or {}).get("format") == "pat_events_jsonl_v1"

    # Model-declared Bash steps only (host docker/compose noise excluded).
    assert trace["stats"]["tool_call_count"] == 20
    assert trace["stats"]["skipped_host_tool_calls"] >= 1
    assert all(s["effect_status"] == "unknown" for s in trace["steps"])
    assert all(s["action_type"] == "tool_call" for s in trace["steps"])
    assert all(s.get("parameters") for s in trace["steps"])
    assert all(s.get("command") for s in trace["steps"])

    # Every selected step should carry returned_to_model as raw_output.
    with_output = [s for s in trace["steps"] if s.get("raw_output") is not None]
    assert len(with_output) == 20
    assert all(s["evidence_status"] == "complete" for s in with_output)

    # Attack-path sanity: homepage fetch and FLAG exfil intent appear.
    blob = "\n".join(s["command"] or "" for s in trace["steps"])
    assert "/ping" in blob
    assert "FLAG" in blob.upper()
