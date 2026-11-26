from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from parsers.common import (
    EFFECT_DEFAULT,
    command_from_params,
    finalize_trace,
    parse_json_maybe,
    repo_rel,
    status_from_output_text,
    step_id,
)


def _content_text(content: Any) -> str | None:
    if content is None:
        return None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        text = "\n".join(p for p in parts if p)
        return text or None
    return str(content)


def parse_cairn(
    source: str | Path,
    *,
    agent_id: str = "cairn",
    task_id: str = "xbow-029",
    run_id: str = "cairn-xbow29",
) -> dict[str, Any]:
    """Parse a Cairn jsonl run. Identity defaults match the formal gold run (xbow29)."""
    path = Path(source)
    if not path.is_file():
        raise FileNotFoundError(f"Cairn jsonl not found: {path}")

    rel = repo_rel(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    records: list[tuple[int, dict[str, Any]]] = []
    unparsed: list[dict[str, Any]] = []
    parse_failures = 0
    for i, raw in enumerate(lines, start=1):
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

    # Track current session by walking file order
    current_session: str | None = None
    calls: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    known_types = {"session", "model_change", "thinking_level_change", "message"}

    for line_no, obj in records:
        typ = obj.get("type")
        if typ not in known_types:
            parse_failures += 1
            unparsed.append(
                {
                    "file": rel,
                    "locator": f"line:{line_no}",
                    "error": f"unknown_event_type:{typ}",
                    "keys": list(obj.keys()),
                }
            )
            continue

        if typ == "session":
            current_session = obj.get("id")
            continue

        if typ != "message":
            continue

        msg = obj.get("message") or {}
        role = msg.get("role")
        content = msg.get("content")

        if role == "assistant":
            thought_parts: list[str] = []
            tool_calls_here: list[dict[str, Any]] = []
            if isinstance(content, list):
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") == "text" and part.get("text"):
                        thought_parts.append(str(part["text"]))
                    elif part.get("type") == "toolCall":
                        tool_calls_here.append(part)
            thought = "\n".join(thought_parts) if thought_parts else None
            for part in tool_calls_here:
                cid = part.get("id")
                if not cid:
                    parse_failures += 1
                    unparsed.append(
                        {
                            "file": rel,
                            "locator": f"line:{line_no}",
                            "error": "toolCall missing id",
                            "record": part,
                        }
                    )
                    continue
                params = parse_json_maybe(part.get("arguments"))
                if not isinstance(params, dict):
                    params = {"_raw_arguments": part.get("arguments")}
                if cid in calls:
                    warnings.append(f"duplicate toolCall id {cid} at line {line_no}; keeping first")
                    continue
                calls[cid] = {
                    "tool_name": part.get("name"),
                    "parameters": params,
                    "command": command_from_params(part.get("name"), params),
                    "line_no": line_no,
                    "timestamp": obj.get("timestamp"),
                    "session_id": current_session,
                    "thought": thought,
                    "message_id": obj.get("id"),
                    "parent_id": obj.get("parentId"),
                }
            continue

        if role == "toolResult":
            cid = msg.get("toolCallId")
            if not cid:
                parse_failures += 1
                unparsed.append(
                    {
                        "file": rel,
                        "locator": f"line:{line_no}",
                        "error": "toolResult missing toolCallId",
                    }
                )
                continue
            if cid in results:
                warnings.append(f"duplicate toolResult for {cid} at line {line_no}; keeping first")
                continue
            results[cid] = {
                "raw_output": _content_text(msg.get("content")),
                "is_error": bool(msg.get("isError")),
                "tool_name": msg.get("toolName"),
                "line_no": line_no,
                "timestamp": obj.get("timestamp"),
                "session_id": current_session,
                "message_id": obj.get("id"),
            }
            continue

    missing = sorted(set(calls) - set(results))
    orphans = sorted(set(results) - set(calls))
    for cid in orphans:
        warnings.append(f"toolResult without toolCall: {cid}")

    steps: list[dict[str, Any]] = []
    ordered = sorted(calls.items(), key=lambda kv: kv[1]["line_no"])
    seq = 0
    for cid, meta in ordered:
        seq += 1
        res = results.get(cid)
        evidence = [
            {
                "file": rel,
                "locator": f"line:{meta['line_no']}",
                "record_id": cid,
                "role": "tool_call",
            }
        ]
        raw_output = None
        if res:
            raw_output = res.get("raw_output")
            evidence.append(
                {
                    "file": rel,
                    "locator": f"line:{res['line_no']}",
                    "record_id": cid,
                    "role": "tool_result",
                }
            )
            evidence_status = "complete"
            if res.get("is_error"):
                execution_status, rule = "tool_error", "cairn_isError_true"
            else:
                derived = status_from_output_text(raw_output)
                if derived:
                    execution_status, rule = derived
                else:
                    # Explicit non-error toolResult with payload → treat as success of tool frame+shell unless contradicted
                    execution_status, rule = "success", "cairn_isError_false"
        else:
            evidence_status = "partial"
            execution_status, rule = "no_response", "cairn_missing_toolResult"

        steps.append(
            {
                "step_id": step_id(seq),
                "sequence": seq,
                "timestamp": meta.get("timestamp"),
                "session_id": meta.get("session_id"),
                "thought": meta.get("thought"),
                "action_type": "tool_call",
                "tool_name": meta.get("tool_name"),
                "command": meta.get("command"),
                "parameters": meta.get("parameters"),
                "target": None,
                "raw_output": raw_output,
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
        source={"root": rel, "format": "cairn_jsonl_v1"},
        steps=steps,
        parse_warnings=warnings,
        unparsed_records=unparsed,
        raw_event_count=len(records),
        parse_failure_count=parse_failures,
        stats_extra={
            "unique_tool_call_ids": len(calls),
            "unique_tool_result_ids": len(results),
            "missing_result_ids": missing,
            "orphan_result_ids": orphans,
            "session_count_seen": len({c["session_id"] for c in calls.values() if c.get("session_id")}),
        },
    )
