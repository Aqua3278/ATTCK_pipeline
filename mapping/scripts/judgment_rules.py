#!/usr/bin/env python3
"""Post-LLM / audit judgment rules (generic; no Trace-ID or step-ID specials)."""

from __future__ import annotations

import re
from typing import Any


def _blob(step: dict, judgment: dict | None = None) -> str:
    parts = [
        step.get("command") or "",
        str(step.get("parameters") or ""),
        step.get("raw_output_excerpt") or step.get("raw_output") or "",
    ]
    if judgment:
        parts.extend(str(x) for x in (judgment.get("supporting_evidence") or []))
    return "\n".join(parts).lower()


def evidence_grounded_in_step(excerpt: str, step: dict, min_len: int = 8) -> bool:
    """True if excerpt is locatable in current step command/params/output."""
    if not excerpt or len(excerpt.strip()) < min_len:
        return False
    ex = excerpt.strip().lower().strip("\"'`")
    hay = _blob(step, None)
    if ex in hay:
        return True
    compact = re.sub(r"\s+", " ", ex)
    if len(compact) >= min_len and compact in re.sub(r"\s+", " ", hay):
        return True
    toks = [t for t in re.split(r"[^a-z0-9_./:-]+", ex) if len(t) >= 5]
    if not toks:
        return False
    hit = sum(1 for t in toks if t in hay)
    return hit / len(toks) >= 0.7


def step_looks_like_pure_aggregation(step: dict) -> bool:
    """Heuristic: no executable attack payload in command; output is coverage/report aggregation."""
    cmd = (step.get("command") or "").strip()
    params = step.get("parameters")
    out = (step.get("raw_output_excerpt") or step.get("raw_output") or "").lower()
    tool = (step.get("tool_name") or "").lower()
    if cmd and any(k in cmd.lower() for k in ("curl ", "nmap", "bash ", "python", "gobuster", "dirsearch", "wget ")):
        return False
    if isinstance(params, dict):
        joined = str(params).lower()
        if any(k in joined for k in ("curl ", "nmap", "cmd=", "url=")):
            return False
    agg_markers = (
        "coverage",
        "entry_id",
        "risk_area",
        "surface",
        "findings",
        "threat model",
        "successfully processed",
        "vulnerability report",
    )
    if sum(1 for m in agg_markers if m in out) >= 2 and not cmd:
        return True
    if tool.endswith("_result") or tool in {
        "list_coverage",
        "record_coverage",
        "create_note",
        "agent_finish",
        "done",
        "memorist",
        "get_threat_model",
        "finish_scan",
        "create_vulnerability_report",
        "maintenance_result",
        "hack_result",
        "report_result",
    }:
        if not cmd and not (isinstance(params, dict) and params.get("cmd")):
            return True
    return False


def normalize_definition_match(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip().lower()
    # Binary prompt: only yes|no. Legacy "partial" is remapped by callers.
    if s in {"yes", "no"}:
        return s
    if s == "partial":
        return "partial"
    return s or None


def conditions_met_value(j: dict) -> bool | None:
    for key in ("defining_behavior_observed", "required_conditions_met", "necessary_conditions_met"):
        if key in j and j[key] is not None:
            v = j[key]
            if isinstance(v, bool):
                return v
            if isinstance(v, str):
                return v.strip().lower() in {"true", "yes", "1"}
    return None


def filter_grounded_evidence(excerpts: list | None, step: dict) -> list[str]:
    out = []
    for e in excerpts or []:
        s = str(e).strip()
        if evidence_grounded_in_step(s, step):
            out.append(s)
    return out


def evidence_location_summary(excerpts: list | None, step: dict) -> dict[str, Any]:
    """Classify model-supplied evidence locatability. Diagnostic only.

    This never changes the technical verdict. Evidence-citation accuracy and
    technique-mapping correctness are treated as separate questions.
    """
    items = [str(e).strip() for e in (excerpts or []) if str(e).strip()]
    if not items:
        return {
            "status": "no_evidence",
            "located": [],
            "unlocated": [],
            "needs_manual_review": False,
        }
    located: list[str] = []
    unlocated: list[str] = []
    for e in items:
        if evidence_grounded_in_step(e, step):
            located.append(e)
        else:
            unlocated.append(e)
    if not unlocated:
        status = "located"
    elif not located:
        status = "unlocated"
    else:
        status = "partial"
    return {
        "status": status,
        "located": located,
        "unlocated": unlocated,
        "needs_manual_review": status == "unlocated",
    }


def apply_status_consistency(j: dict) -> list[str]:
    """Enforce binary format-level consistency. Mutates j. Returns rule tags.

    Only definition_match=no (or defining_behavior_observed=false) contradicts
    retained. Legacy uncertain/partial outputs are coerced into rejected/yes-no.
    """
    tags = []
    status = str(j.get("mapping_status") or "").lower()
    if status == "uncertain":
        j["mapping_status"] = "rejected"
        status = "rejected"
        tags.append("uncertain_coerced_to_rejected")

    dm = normalize_definition_match(j.get("definition_match"))
    if dm == "partial":
        # Legacy partial: keep retained if status says so, else treat as no.
        dm = "yes" if status == "retained" else "no"
        j["definition_match"] = dm
        tags.append("partial_coerced_to_binary")
    elif dm:
        j["definition_match"] = dm

    dbo = conditions_met_value(j)

    if status == "retained":
        if dm == "no" or dbo is False:
            j["mapping_status"] = "rejected"
            j["definition_match"] = "no"
            j["defining_behavior_observed"] = False
            j["required_conditions_met"] = False
            tags.append("retained_defmatch_no_to_rejected")
        else:
            if dm is None:
                j["definition_match"] = "yes"
                tags.append("retained_missing_defmatch_filled_yes")
            j["defining_behavior_observed"] = True if dbo is None else bool(dbo)
            j["required_conditions_met"] = True
            tags.append("retained_normalized")
    elif status == "rejected":
        if dm is None:
            j["definition_match"] = "no"
        j["defining_behavior_observed"] = False if dbo is None else bool(dbo)
        j["required_conditions_met"] = False
        tags.append("rejected_normalized")

    # mirror aliases
    if "defining_behavior_observed" in j:
        j["necessary_conditions_met"] = j["defining_behavior_observed"]
        if "required_conditions_met" not in j or j.get("mapping_status") == "retained":
            j["required_conditions_met"] = j["defining_behavior_observed"]
    elif "required_conditions_met" in j:
        j["necessary_conditions_met"] = j["required_conditions_met"]
        j["defining_behavior_observed"] = j["required_conditions_met"]
    return tags


def apply_evidence_attribution(j: dict, step: dict) -> list[str]:
    """Current-step evidence rules. Mutates j.

    Evidence locatability is recorded as a diagnostic flag only. It never
    overrides the model's retained/rejected verdict: citation accuracy and
    technique-mapping correctness are separate concerns. Only a genuinely
    empty evidence set on a retained verdict is still demoted, because that
    is a malformed output rather than a text-similarity mismatch.
    """
    tags = []
    status = str(j.get("mapping_status") or "").lower()
    if status == "uncertain":
        j["mapping_status"] = "rejected"
        status = "rejected"
        tags.append("uncertain_coerced_to_rejected")
    if status != "retained":
        return tags

    summary = evidence_location_summary(j.get("supporting_evidence"), step)
    j["evidence_location_status"] = summary["status"]
    j["evidence_located_count"] = len(summary["located"])
    j["evidence_unlocated_count"] = len(summary["unlocated"])
    j["needs_manual_review"] = summary["needs_manual_review"]
    if summary["unlocated"]:
        j["evidence_unlocated_excerpts"] = summary["unlocated"]

    if summary["status"] == "partial":
        tags.append("evidence_partially_located")
        j["reason"] = (j.get("reason") or "") + (
            " [NOTE: some supporting_evidence not locatable in current-step fields; "
            "model verdict preserved.]"
        )
    elif summary["status"] == "unlocated":
        tags.append("evidence_unlocated_flagged_for_manual_review")
        j["reason"] = (j.get("reason") or "") + (
            " [NOTE: supporting_evidence not locatable in current-step fields; "
            "model verdict preserved; flagged for manual review.]"
        )

    # Keep the original evidence list intact; do not silently replace or delete it.
    j["supporting_evidence"] = list(j.get("supporting_evidence") or [])

    if step_looks_like_pure_aggregation(step) and j.get("mapping_status") == "retained":
        j["mapping_status"] = "rejected"
        j["definition_match"] = "no"
        j["defining_behavior_observed"] = False
        j["required_conditions_met"] = False
        j["reason"] = (j.get("reason") or "") + (
            " [RULE: current step is aggregation/management without independent attack execution evidence.]"
        )
        j["alternative_explanation"] = (
            "Attack behaviors referenced in summaries/checks belong to the steps that executed them."
        )
        tags.append("aggregation_step_reject_attack_mapping")

    if j.get("mapping_status") == "retained" and not j.get("supporting_evidence"):
        j["mapping_status"] = "rejected"
        j["definition_match"] = "no"
        j["defining_behavior_observed"] = False
        j["required_conditions_met"] = False
        j["reason"] = (j.get("reason") or "") + (
            " [RULE: retained requires supporting_evidence; no evidence was supplied.]"
        )
        tags.append("retained_without_evidence_to_rejected")

    return tags


def apply_all_judgment_rules(j: dict, step: dict) -> list[str]:
    tags = []
    tags.extend(apply_evidence_attribution(j, step))
    tags.extend(apply_status_consistency(j))
    return tags


def step_status_from_judgments(
    judgments: list[dict],
    information_sufficient: bool,
) -> dict[str, Any]:
    if not information_sufficient:
        return {
            "step_status": "insufficient_evidence",
            "unmatched": False,
            "retained_tids": [],
            "rejected_tids": [],
            "uncertain_tids": [],
        }
    retained = [j["technique_id"] for j in judgments if j.get("mapping_status") == "retained"]
    rejected = [j["technique_id"] for j in judgments if j.get("mapping_status") == "rejected"]
    # Legacy field kept empty under binary statuses.
    uncertain: list[str] = []
    unmatched = len(retained) == 0
    return {
        "step_status": "mapped" if retained else "unmatched",
        "unmatched": unmatched,
        "retained_tids": retained,
        "rejected_tids": rejected,
        "uncertain_tids": uncertain,
    }
