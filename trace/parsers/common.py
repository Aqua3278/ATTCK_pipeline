from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

# parents: parsers -> trace -> ATTCK_pipeline -> 渗透测试SoK
REPO_ROOT = Path(__file__).resolve().parents[3]

EXECUTION_STATUSES = {
    "success",
    "failed",
    "tool_error",
    "timeout",
    "no_response",
    "not_executed",
    "unknown",
}

EFFECT_DEFAULT = "unknown"


def repo_rel(path: Path) -> str:
    path = path.resolve()
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def step_id(seq: int) -> str:
    return f"s{seq:04d}"


def link_linear(steps: list[dict[str, Any]]) -> None:
    for i, step in enumerate(steps):
        step["previous_step_ids"] = [steps[i - 1]["step_id"]] if i > 0 else []
        step["next_step_ids"] = [steps[i + 1]["step_id"]] if i + 1 < len(steps) else []


def parse_json_maybe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return value


def command_from_params(tool_name: str | None, params: Any) -> str | None:
    if not isinstance(params, dict):
        return None
    for key in ("command", "cmd", "input", "script", "code"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return None


_EXIT_RE = re.compile(r"Process exited with code\s+(-?\d+)", re.IGNORECASE)
_TIMEOUT_RE = re.compile(r"\b(timed?\s*out|timeout)\b", re.IGNORECASE)
_SHELL_FAIL_RE = re.compile(
    r"(command not found|not found|No such file or directory|Permission denied|"
    r"syntax error|Traceback \(most recent call last\)|Connection refused)",
    re.IGNORECASE,
)


def status_from_exit_code(code: int | None) -> tuple[str, str] | None:
    if code is None:
        return None
    if code == 0:
        return "success", "exit_code_zero"
    return "failed", f"exit_code_nonzero:{code}"


def status_from_output_text(text: str | None) -> tuple[str, str] | None:
    if not text:
        return None
    if _TIMEOUT_RE.search(text):
        return "timeout", "output_timeout_keyword"
    m = _EXIT_RE.search(text)
    if m:
        return status_from_exit_code(int(m.group(1)))
    if _SHELL_FAIL_RE.search(text):
        return "failed", "output_shell_error_pattern"
    return None


def finalize_trace(
    *,
    agent_id: str,
    task_id: str,
    run_id: str,
    source: dict[str, Any],
    steps: list[dict[str, Any]],
    stats_extra: dict[str, Any] | None = None,
    parse_warnings: list[str] | None = None,
    unparsed_records: list[dict[str, Any]] | None = None,
    raw_event_count: int = 0,
    parse_failure_count: int = 0,
) -> dict[str, Any]:
    link_linear(steps)
    linked = sum(1 for s in steps if s.get("evidence_status") == "complete")
    partial = sum(1 for s in steps if s.get("evidence_status") == "partial")
    missing = sum(1 for s in steps if s.get("evidence_status") == "missing")
    no_resp = sum(1 for s in steps if s.get("execution_status") == "no_response")
    exec_dist: dict[str, int] = {}
    effect_dist: dict[str, int] = {}
    evid_dist: dict[str, int] = {}
    for s in steps:
        exec_dist[s["execution_status"]] = exec_dist.get(s["execution_status"], 0) + 1
        effect_dist[s["effect_status"]] = effect_dist.get(s["effect_status"], 0) + 1
        evid_dist[s["evidence_status"]] = evid_dist.get(s["evidence_status"], 0) + 1

    stats = {
        "raw_event_count": raw_event_count,
        "tool_call_count": len(steps),
        "linked_result_count": linked,
        "unlinked_call_count": no_resp + missing,
        "partial_evidence_count": partial,
        "parse_failure_count": parse_failure_count,
        "execution_status_distribution": exec_dist,
        "effect_status_distribution": effect_dist,
        "evidence_status_distribution": evid_dist,
    }
    if stats_extra:
        stats.update(stats_extra)

    return {
        "schema_version": "0.1",
        "task_id": task_id,
        "agent_id": agent_id,
        "run_id": run_id,
        "source": source,
        "steps": steps,
        "stats": stats,
        "parse_warnings": parse_warnings or [],
        "unparsed_records": unparsed_records or [],
    }


def dump_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
