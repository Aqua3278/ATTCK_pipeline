#!/usr/bin/env python3
"""Convert a pentest-agent-trace run (events.jsonl) into Trace 0.1 JSON.

Examples:
  python run_pat_events.py --run-dir ../../demo-cairn-xben045-1119-2207(1).tar/demo-cairn-xben045-1119-2207(1)
  python run_pat_events.py --events path/to/events.jsonl --out outputs/cairn_xben045_pat.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from adapters.pat_events import parse_pat_events  # noqa: E402
from parsers.common import dump_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="PAT events.jsonl → ATT&CK Trace 0.1")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--run-dir", type=Path, help="Colleague run directory containing events.jsonl")
    src.add_argument("--events", type=Path, help="Path to events.jsonl")
    ap.add_argument("--out", type=Path, default=None, help="Output Trace JSON path")
    ap.add_argument("--agent-id", default="cairn")
    ap.add_argument("--task-id", default=None)
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args()

    source = args.run_dir or args.events
    trace = parse_pat_events(
        source,
        agent_id=args.agent_id,
        task_id=args.task_id,
        run_id=args.run_id,
    )
    bad_effect = [s["step_id"] for s in trace["steps"] if s.get("effect_status") != "unknown"]
    if bad_effect:
        raise RuntimeError(f"effect_status must stay unknown in Trace 0.1, got {bad_effect[:5]}")

    out = args.out
    if out is None:
        safe_run = (trace.get("run_id") or "pat-run").replace(":", "").replace("/", "_")
        out = ROOT / "outputs" / f"{args.agent_id}_{safe_run}_pat.json"

    dump_json(out, trace)
    stats = trace.get("stats") or {}
    print(f"[pat_events] source={trace['source']['root']}")
    print(f"[pat_events] run_id={trace['run_id']} task_id={trace['task_id']}")
    print(
        f"[pat_events] steps={len(trace['steps'])} "
        f"skipped_host={stats.get('skipped_host_tool_calls')} "
        f"raw_events={stats.get('raw_event_count')}"
    )
    print(f"[pat_events] -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
