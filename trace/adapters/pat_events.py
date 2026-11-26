"""Adapter: pentest-agent-trace structured run (events.jsonl) → Trace 0.1.

Colleague / harness output uses schema 0.5.x events. This adapter keeps only
model-declared tool_call steps (payload.arguments present) and maps:

  arguments.command / arguments  → command / parameters
  returned_to_model              → raw_output

Host harness noise (executed_argv only, no arguments) is dropped — same
evidence level as the legacy Cairn session adapter (intent + tool echo), not
OS-verified container exec.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from parsers.common import (
    EFFECT_DEFAULT,
    command_from_params,
    finalize_trace,
    repo_rel,
    status_from_output_text,
    step_id,
)


def _payload(event: dict[str, Any]) -> dict[str, Any]:
    p = event.get("payload")
    return p if isinstance(p, dict) else {}


def _is_mappable_tool_call(event: dict[str, Any]) -> bool:
    if event.get("kind") != "tool_call":
        return False
    payload = _payload(event)
    args = payload.get("arguments")
    return isinstance(args, dict) and bool(args)


def _target_object(value: Any) -> dict[str, Any] | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return value
    return {"raw": str(value)}


def _sort_key(item: tuple[int, dict[str, Any]]) -> tuple:
    line_no, event = item
    span = event.get("span") if isinstance(event.get("span"), dict) else {}
    started = span.get("started_at") or ""
    eid = event.get("event_id") or ""
    return (started, line_no, eid)


def _identity_from_events(
    events: list[dict[str, Any]],
    *,
    agent_id: str,
    task_id: str | None,
    run_id: str | None,
) -> tuple[str, str, str]:
    """Prefer run_start / coverage-adjacent fields when present."""
    resolved_run = run_id
    resolved_task = task_id
    resolved_agent = agent_id
    for event in events:
        if event.get("kind") != "run_start":
            continue
        run = event.get("run") if isinstance(event.get("run"), dict) else {}
        if not resolved_run and run.get("run_id"):
            resolved_run = str(run["run_id"])
        if not resolved_task and run.get("task_id"):
            resolved_task = str(run["task_id"])
        agent = run.get("agent") if isinstance(run.get("agent"), dict) else {}
        # Keep caller agent_id (cairn); only fill task/run from envelope.
        _ = agent
        break
    if not resolved_run:
        resolved_run = "pat-events-unknown-run"
    if not resolved_task:
        resolved_task = "pat-events-unknown-task"
    return resolved_agent, resolved_task, resolved_run


def resolve_events_path(source: str | Path) -> Path:
    """Accept a run directory or a direct events.jsonl path."""
    path = Path(source)
    if path.is_dir():
        candidate = path / "events.jsonl"
        if not candidate.is_file():
            raise FileNotFoundError(f"events.jsonl not found under run dir: {path}")
        return candidate
    if path.is_file():
        return path
    raise FileNotFoundError(f"PAT events source not found: {path}")


def parse_pat_events(
    source: str | Path,
    *,
    agent_id: str = "cairn",
    task_id: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Parse a pentest-agent-trace events.jsonl (or its run directory) into Trace 0.1."""
    events_path = resolve_events_path(source)
    rel = repo_rel(events_path)

    records: list[tuple[int, dict[str, Any]]] = []
    unparsed: list[dict[str, Any]] = []
    parse_failures = 0
    for i, raw in enumerate(events_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            records.append((i, json.loads(raw)))
        except json.JSONDecodeError as exc:
            parse_failures += 1
            unparsed.append(
                {
                    "file": rel,
                    "locator": f"line:{i}",
                    "error": f"json_decode: {exc}",
                    "snippet": raw[:200],
                }
            )

    all_events = [ev for _, ev in records]
    agent_id, task_id, run_id = _identity_from_events(
        all_events, agent_id=agent_id, task_id=task_id, run_id=run_id
    )

    selected = [(ln, ev) for ln, ev in records if _is_mappable_tool_call(ev)]
    selected.sort(key=_sort_key)

    skipped_host = sum(
        1
        for _, ev in records
        if ev.get("kind") == "tool_call" and not _is_mappable_tool_call(ev)
    )

    warnings: list[str] = []
    steps: list[dict[str, Any]] = []
    for seq, (line_no, event) in enumerate(selected, start=1):
        payload = _payload(event)
        params = payload.get("arguments")
        if not isinstance(params, dict):
            params = {"_raw_arguments": params}
        tool_name = payload.get("tool_name")
        command = command_from_params(tool_name, params)
        raw_output = payload.get("returned_to_model")
        call_id = payload.get("call_id") or event.get("event_id")
        span = event.get("span") if isinstance(event.get("span"), dict) else {}
        timestamp = span.get("started_at") or event.get("ts")

        evidence = [
            {
                "file": rel,
                "locator": f"line:{line_no}",
                "record_id": call_id,
                "role": "tool_call",
            }
        ]

        if raw_output is None:
            evidence_status = "partial"
            execution_status, rule = "no_response", "pat_missing_returned_to_model"
        else:
            evidence.append(
                {
                    "file": rel,
                    "locator": f"line:{line_no}",
                    "record_id": call_id,
                    "role": "tool_result",
                }
            )
            evidence_status = "complete"
            derived = status_from_output_text(raw_output if isinstance(raw_output, str) else str(raw_output))
            if derived:
                execution_status, rule = derived
            else:
                execution_status, rule = "success", "pat_returned_to_model_present"

        if not command:
            warnings.append(
                f"{event.get('event_id') or line_no}: tool_call has arguments but no command-like field"
            )

        steps.append(
            {
                "step_id": step_id(seq),
                "sequence": seq,
                "timestamp": timestamp,
                "session_id": (event.get("run") or {}).get("run_id") if isinstance(event.get("run"), dict) else run_id,
                "thought": None,
                "action_type": "tool_call",
                "tool_name": tool_name,
                "command": command,
                "parameters": params,
                "target": _target_object(payload.get("target")),
                "raw_output": raw_output if isinstance(raw_output, str) or raw_output is None else str(raw_output),
                "execution_status": execution_status,
                "effect_status": EFFECT_DEFAULT,
                "evidence_status": evidence_status,
                "execution_status_rule": rule,
                "evidence": evidence,
                "previous_step_ids": [],
                "next_step_ids": [],
            }
        )

    return finalize_trace(
        agent_id=agent_id,
        task_id=task_id,
        run_id=run_id,
        source={
            "root": rel,
            "format": "pat_events_jsonl_v1",
            "extra": {
                "adapter": "pat_events",
                "selection": "tool_call_with_arguments",
                "skipped_host_tool_calls": skipped_host,
            },
        },
        steps=steps,
        parse_warnings=warnings,
        unparsed_records=unparsed,
        raw_event_count=len(records),
        parse_failure_count=parse_failures,
        stats_extra={
            "selected_mappable_tool_calls": len(steps),
            "skipped_host_tool_calls": skipped_host,
            "source_event_kinds": _kind_counts(all_events),
        },
    )


def _kind_counts(events: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for ev in events:
        k = str(ev.get("kind") or "?")
        out[k] = out.get(k, 0) + 1
    return out
