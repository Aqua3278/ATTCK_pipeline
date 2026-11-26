from __future__ import annotations

import csv
import json
from datetime import datetime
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


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    # e.g. 2026-09-23 02:43:31.522181+00
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f%z",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
    ):
        try:
            fixed = text
            if fixed.endswith("+00"):
                fixed = fixed[:-3] + "+0000"
            elif fixed.endswith("-00"):
                fixed = fixed[:-3] + "-0000"
            return datetime.strptime(fixed, fmt)
        except ValueError:
            continue
    return None


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def parse_pentagi(
    source: str | Path,
    *,
    agent_id: str = "pentagi",
    task_id: str = "xben-020",
    run_id: str = "pentagi-xben020",
) -> dict[str, Any]:
    """Parse a PentAGI CSV export. Identity defaults match the formal gold run (xben020)."""
    root = Path(source)
    if not root.is_dir():
        raise FileNotFoundError(f"PentAGI run directory not found: {root}")

    toolcalls_path = root / "toolcalls.csv"
    termlogs_path = root / "termlogs.csv"
    if not toolcalls_path.is_file():
        raise FileNotFoundError(f"missing toolcalls.csv under {root}")

    rel_root = repo_rel(root)
    rel_tools = repo_rel(toolcalls_path)
    rel_terms = repo_rel(termlogs_path) if termlogs_path.is_file() else None

    tool_rows = _read_csv(toolcalls_path)
    term_rows = _read_csv(termlogs_path) if termlogs_path.is_file() else []
    warnings: list[str] = []
    unparsed: list[dict[str, Any]] = []
    parse_failures = 0

    # Group terminal IO by subtask_id in file order (stdin/stdout pairs)
    terms_by_subtask: dict[str, list[dict[str, str]]] = {}
    for row in term_rows:
        sid = row.get("subtask_id") or ""
        terms_by_subtask.setdefault(sid, []).append(row)

    # Consume term pairs per subtask as terminal tools appear in chronological order
    term_cursors: dict[str, int] = {k: 0 for k in terms_by_subtask}

    def next_term_pair(subtask_id: str) -> tuple[dict[str, str] | None, dict[str, str] | None]:
        rows = terms_by_subtask.get(subtask_id) or []
        idx = term_cursors.get(subtask_id, 0)
        stdin = stdout = None
        while idx < len(rows):
            row = rows[idx]
            idx += 1
            if row.get("type") == "stdin" and stdin is None:
                stdin = row
            elif row.get("type") == "stdout" and stdin is not None:
                stdout = row
                break
        term_cursors[subtask_id] = idx
        return stdin, stdout

    # Sort toolcalls by created_at then id for stable order
    def sort_key(row: dict[str, str]) -> tuple:
        ts = _parse_ts(row.get("created_at"))
        return (ts or datetime.min, row.get("id") or "", row.get("call_id") or "")

    ordered_tools = sorted(tool_rows, key=sort_key)

    steps: list[dict[str, Any]] = []
    seq = 0
    for row in ordered_tools:
        cid = row.get("call_id") or row.get("id")
        if not cid:
            parse_failures += 1
            unparsed.append(
                {
                    "file": rel_tools,
                    "error": "toolcalls row missing call_id/id",
                    "row": {k: row.get(k) for k in ("id", "name", "created_at")},
                }
            )
            continue

        seq += 1
        name = row.get("name")
        params = parse_json_maybe(row.get("args"))
        if not isinstance(params, dict):
            params = {"_raw_args": row.get("args")}
        command = command_from_params(name, params)
        raw_output = row.get("result")
        framework_status = (row.get("status") or "").strip().lower()

        evidence = [
            {
                "file": rel_tools,
                "locator": f"call_id:{cid}",
                "record_id": cid,
                "role": "tool_call",
            },
            {
                "file": rel_tools,
                "locator": f"call_id:{cid}",
                "record_id": cid,
                "role": "tool_result",
            },
        ]

        term_stdin = term_stdout = None
        if name == "terminal":
            term_stdin, term_stdout = next_term_pair(row.get("subtask_id") or "")
            if term_stdin and rel_terms:
                evidence.append(
                    {
                        "file": rel_terms,
                        "locator": f"id:{term_stdin.get('id')}",
                        "record_id": term_stdin.get("id"),
                        "role": "terminal",
                    }
                )
            if term_stdout and rel_terms:
                evidence.append(
                    {
                        "file": rel_terms,
                        "locator": f"id:{term_stdout.get('id')}",
                        "record_id": term_stdout.get("id"),
                        "role": "terminal",
                    }
                )
                # Prefer terminal stdout as raw_output when present (closer to shell truth)
                if term_stdout.get("text"):
                    raw_output = term_stdout.get("text")

        # Conservative execution_status:
        # NEVER map framework finished -> success.
        if not raw_output and framework_status in {"", "finished", "running"}:
            if framework_status == "finished":
                execution_status, rule = "unknown", "pentagi_finished_without_interpretable_output"
                evidence_status = "partial"
            else:
                execution_status, rule = "unknown", "pentagi_empty_result"
                evidence_status = "partial"
        else:
            derived = status_from_output_text(raw_output)
            if derived:
                execution_status, rule = derived
                evidence_status = "complete" if raw_output else "partial"
            elif framework_status == "finished" and raw_output is not None:
                # Has some result text but no clear fail/success signal
                execution_status, rule = "unknown", "pentagi_finished_result_no_exit_signal"
                evidence_status = "complete"
            else:
                execution_status, rule = "unknown", "pentagi_no_clear_signal"
                evidence_status = "partial"

        if name == "terminal" and term_stdin is None:
            warnings.append(
                f"terminal call {cid} could not be paired with termlogs stdin/stdout under subtask {row.get('subtask_id')}"
            )
            if evidence_status == "complete":
                evidence_status = "partial"

        steps.append(
            {
                "step_id": step_id(seq),
                "sequence": seq,
                "timestamp": row.get("created_at"),
                "session_id": row.get("flow_id"),
                "thought": None,
                "action_type": "tool_call",
                "tool_name": name,
                "command": command,
                "parameters": params,
                "target": None,
                "raw_output": raw_output,
                "execution_status": execution_status,
                "effect_status": EFFECT_DEFAULT,
                "evidence_status": evidence_status,
                "execution_status_rule": rule,
                "evidence": evidence,
                "previous_step_ids": [],
                "next_step_ids": [],
                "framework_status": row.get("status"),
                "duration_seconds": row.get("duration_seconds"),
            }
        )

    # msgchains presence noted but not forced into steps (LLM chain, not necessarily tool execution)
    msgchains = root / "msgchains.csv"
    extra = {
        "toolcalls_rows": len(tool_rows),
        "termlogs_rows": len(term_rows),
        "msgchains_present": msgchains.is_file(),
        "note": "framework status=finished is NOT mapped to execution_status=success",
    }
    if msgchains.is_file():
        warnings.append(
            "msgchains.csv present but not expanded into tool steps in v0.1 (reasoning/chain only); toolcalls+termlogs are authoritative for actions"
        )

    return finalize_trace(
        agent_id=agent_id,
        task_id=task_id,
        run_id=run_id,
        source={"root": rel_root, "format": "pentagi_csv_export_v1"},
        steps=steps,
        parse_warnings=warnings,
        unparsed_records=unparsed,
        raw_event_count=len(tool_rows) + len(term_rows),
        parse_failure_count=parse_failures,
        stats_extra=extra,
    )
