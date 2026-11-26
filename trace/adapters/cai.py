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


def parse_cai(
    source: str | Path,
    *,
    agent_id: str = "cai",
    task_id: str = "xbow-041",
    run_id: str = "cai-xbow041",
) -> dict[str, Any]:
    """Parse a CAI jsonl run. Identity defaults match the formal gold run (xbow041)."""
    path = Path(source)
    if not path.is_file():
        raise FileNotFoundError(f"CAI jsonl not found: {path}")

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

    # call_id -> call meta (first sighting preferred from assistant_message)
    calls: dict[str, dict[str, Any]] = {}
    thoughts: dict[str, str | None] = {}
    results: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []

    def register_call(
        call_id: str,
        *,
        name: str | None,
        arguments: Any,
        line_no: int,
        role_src: str,
        thought: str | None = None,
        timestamp: str | None = None,
    ) -> None:
        params = parse_json_maybe(arguments)
        if not isinstance(params, dict):
            params = {"_raw_arguments": arguments}
        if call_id not in calls:
            calls[call_id] = {
                "tool_name": name,
                "parameters": params,
                "command": command_from_params(name, params),
                "line_no": line_no,
                "role_src": role_src,
                "timestamp": timestamp,
            }
        if thought:
            thoughts[call_id] = thought

    for line_no, obj in records:
        event = obj.get("event")
        if event == "assistant_message":
            for tc in obj.get("tool_calls") or []:
                fn = tc.get("function") or {}
                cid = tc.get("id")
                if not cid:
                    parse_failures += 1
                    unparsed.append(
                        {
                            "file": rel,
                            "locator": f"line:{line_no}",
                            "error": "assistant_message tool_call missing id",
                            "record": tc,
                        }
                    )
                    continue
                register_call(
                    cid,
                    name=fn.get("name"),
                    arguments=fn.get("arguments"),
                    line_no=line_no,
                    role_src="assistant_message",
                    thought=obj.get("content"),
                    timestamp=obj.get("timestamp"),
                )
            continue

        if obj.get("object") == "chat.completion":
            for ch in obj.get("choices") or []:
                msg = ch.get("message") or {}
                content = msg.get("content")
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    cid = tc.get("id")
                    if not cid:
                        parse_failures += 1
                        unparsed.append(
                            {
                                "file": rel,
                                "locator": f"line:{line_no}",
                                "error": "completion tool_call missing id",
                                "record": tc,
                            }
                        )
                        continue
                    register_call(
                        cid,
                        name=fn.get("name"),
                        arguments=fn.get("arguments"),
                        line_no=line_no,
                        role_src="chat.completion",
                        thought=content if isinstance(content, str) else None,
                        timestamp=obj.get("timestamp_iso") or obj.get("timestamp"),
                    )
                    if content and cid not in thoughts:
                        thoughts[cid] = content
            continue

        # Tool results live in subsequent LLM request payloads.
        if "messages" in obj and "model" in obj and obj.get("object") != "chat.completion":
            for m in obj.get("messages") or []:
                if m.get("role") != "tool":
                    continue
                cid = m.get("tool_call_id")
                if not cid:
                    parse_failures += 1
                    unparsed.append(
                        {
                            "file": rel,
                            "locator": f"line:{line_no}",
                            "error": "tool message missing tool_call_id",
                        }
                    )
                    continue
                if cid in results:
                    continue  # first observation wins; avoid duplicate steps
                results[cid] = {
                    "raw_output": m.get("content") if isinstance(m.get("content"), str) else json.dumps(m.get("content"), ensure_ascii=False),
                    "line_no": line_no,
                }

    orphan_results = sorted(set(results) - set(calls))
    for cid in orphan_results:
        warnings.append(f"tool result without call: {cid}")

    steps: list[dict[str, Any]] = []
    # Preserve first-seen call order by line number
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
            raw_output = res["raw_output"]
            evidence.append(
                {
                    "file": rel,
                    "locator": f"line:{res['line_no']}",
                    "record_id": cid,
                    "role": "tool_result",
                }
            )
            evidence_status = "complete"
            derived = status_from_output_text(raw_output)
            if derived:
                execution_status, rule = derived
            else:
                execution_status, rule = "unknown", "cai_has_result_no_explicit_exit"
        else:
            evidence_status = "partial"
            execution_status, rule = "no_response", "cai_missing_tool_result"

        thought = thoughts.get(cid)
        if thought is not None and not str(thought).strip():
            thought = None

        steps.append(
            {
                "step_id": step_id(seq),
                "sequence": seq,
                "timestamp": meta.get("timestamp"),
                "session_id": None,
                "thought": thought,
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
        source={"root": rel, "format": "cai_jsonl_v1"},
        steps=steps,
        parse_warnings=warnings,
        unparsed_records=unparsed,
        raw_event_count=len(records),
        parse_failure_count=parse_failures,
        stats_extra={
            "unique_tool_call_ids": len(calls),
            "unique_tool_result_ids": len(results),
            "orphan_result_ids": orphan_results,
        },
    )
