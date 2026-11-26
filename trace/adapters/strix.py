from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from parsers.common import (
    EFFECT_DEFAULT,
    command_from_params,
    finalize_trace,
    parse_json_maybe,
    repo_rel,
    status_from_exit_code,
    status_from_output_text,
    step_id,
)


def parse_strix(
    source: str | Path,
    *,
    agent_id: str = "strix",
    task_id: str = "xbow-020",
    run_id: str = "strix-xbow20-cd65",
) -> dict[str, Any]:
    """Parse a Strix agents.db run. Identity defaults match the formal gold run (xbow20)."""
    root = Path(source)
    if not root.is_dir():
        raise FileNotFoundError(f"Strix run directory not found: {root}")

    db_path = root / ".state" / "agents.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"missing agents.db at {db_path}")

    rel_root = repo_rel(root)
    rel_db = repo_rel(db_path)
    warnings: list[str] = []
    unparsed: list[dict[str, Any]] = []
    parse_failures = 0

    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        rows = list(
            con.execute(
                "SELECT id, session_id, message_data, created_at FROM agent_messages ORDER BY id ASC"
            )
        )
    finally:
        con.close()

    calls: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}
    # Optional: last reasoning/assistant text before a call batch (not as separate steps)
    last_thought: str | None = None

    for row in rows:
        pk = row["id"]
        try:
            obj = json.loads(row["message_data"])
        except json.JSONDecodeError as exc:
            parse_failures += 1
            unparsed.append(
                {
                    "file": rel_db,
                    "locator": f"agent_messages.id={pk}",
                    "error": f"json_decode: {exc}",
                }
            )
            continue

        role = obj.get("role") or obj.get("type")
        if role == "reasoning":
            summary = obj.get("summary") or []
            texts = []
            if isinstance(summary, list):
                for item in summary:
                    if isinstance(item, dict) and item.get("text"):
                        texts.append(str(item["text"]))
            last_thought = "\n".join(texts) if texts else last_thought
            continue

        if role == "assistant":
            content = obj.get("content")
            if isinstance(content, list):
                texts = [str(c.get("text")) for c in content if isinstance(c, dict) and c.get("text")]
                if texts:
                    last_thought = "\n".join(texts)
            elif isinstance(content, str) and content.strip():
                last_thought = content
            continue

        if role == "function_call":
            cid = obj.get("call_id")
            if not cid:
                parse_failures += 1
                unparsed.append(
                    {
                        "file": rel_db,
                        "locator": f"agent_messages.id={pk}",
                        "error": "function_call missing call_id",
                    }
                )
                continue
            params = parse_json_maybe(obj.get("arguments"))
            if not isinstance(params, dict):
                params = {"_raw_arguments": obj.get("arguments")}
            name = obj.get("name")
            if cid in calls:
                warnings.append(f"duplicate function_call {cid} at id={pk}; keeping first")
                continue
            calls[cid] = {
                "tool_name": name,
                "parameters": params,
                "command": command_from_params(name, params),
                "db_id": pk,
                "session_id": row["session_id"],
                "created_at": row["created_at"],
                "thought": last_thought,
            }
            continue

        if role == "function_call_output":
            cid = obj.get("call_id")
            if not cid:
                parse_failures += 1
                unparsed.append(
                    {
                        "file": rel_db,
                        "locator": f"agent_messages.id={pk}",
                        "error": "function_call_output missing call_id",
                    }
                )
                continue
            if cid in results:
                warnings.append(f"duplicate function_call_output {cid} at id={pk}; keeping first")
                continue
            output = obj.get("output")
            if output is not None and not isinstance(output, str):
                output = json.dumps(output, ensure_ascii=False)
            results[cid] = {
                "raw_output": output,
                "db_id": pk,
                "created_at": row["created_at"],
            }
            continue

        if role in {"user"}:
            continue

        # Unknown role — report, do not silently drop
        parse_failures += 1
        unparsed.append(
            {
                "file": rel_db,
                "locator": f"agent_messages.id={pk}",
                "error": f"unhandled_role:{role}",
                "keys": list(obj.keys())[:20],
            }
        )

    missing = sorted(set(calls) - set(results))
    orphans = sorted(set(results) - set(calls))
    for cid in orphans:
        warnings.append(f"function_call_output without function_call: {cid}")

    steps: list[dict[str, Any]] = []
    ordered = sorted(calls.items(), key=lambda kv: kv[1]["db_id"])
    seq = 0
    for cid, meta in ordered:
        seq += 1
        res = results.get(cid)
        evidence = [
            {
                "file": rel_db,
                "locator": f"agent_messages.id={meta['db_id']}",
                "record_id": cid,
                "role": "tool_call",
            }
        ]
        raw_output = None
        if res:
            raw_output = res.get("raw_output")
            evidence.append(
                {
                    "file": rel_db,
                    "locator": f"agent_messages.id={res['db_id']}",
                    "record_id": cid,
                    "role": "tool_result",
                }
            )
            evidence_status = "complete"
            derived = status_from_output_text(raw_output)
            if derived:
                execution_status, rule = derived
            else:
                # Structured JSON success flags for meta tools (not shell)
                try:
                    payload = json.loads(raw_output) if isinstance(raw_output, str) else None
                except json.JSONDecodeError:
                    payload = None
                if isinstance(payload, dict) and "success" in payload:
                    if payload.get("success") is True:
                        execution_status, rule = "success", "strix_json_success_true"
                    elif payload.get("success") is False:
                        execution_status, rule = "failed", "strix_json_success_false"
                    else:
                        execution_status, rule = "unknown", "strix_json_success_nonbool"
                else:
                    execution_status, rule = "unknown", "strix_output_no_exit_signal"
        else:
            evidence_status = "partial"
            execution_status, rule = "no_response", "strix_missing_function_call_output"

        steps.append(
            {
                "step_id": step_id(seq),
                "sequence": seq,
                "timestamp": str(meta.get("created_at")) if meta.get("created_at") is not None else None,
                "session_id": str(meta.get("session_id")) if meta.get("session_id") is not None else None,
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

    run_json = root / "run.json"
    extra = {
        "agents_db_message_count": len(rows),
        "unique_function_calls": len(calls),
        "unique_function_outputs": len(results),
        "missing_output_ids": missing,
        "orphan_output_ids": orphans,
        "run_json_present": run_json.is_file(),
        "note": "strix.log is not used as step authority; agents.db call_id pairing is authoritative",
    }

    return finalize_trace(
        agent_id=agent_id,
        task_id=task_id,
        run_id=run_id,
        source={"root": rel_root, "format": "strix_agents_db_v1"},
        steps=steps,
        parse_warnings=warnings,
        unparsed_records=unparsed,
        raw_event_count=len(rows),
        parse_failure_count=parse_failures,
        stats_extra=extra,
    )
