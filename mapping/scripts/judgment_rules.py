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
    if s in {"yes", "partial", "no"}:
        return s
    return s or None


def conditions_met_value(j: dict) -> bool | None:
    for key in ("required_conditions_met", "necessary_conditions_met"):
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


def apply_status_consistency(j: dict) -> list[str]:
    """Enforce format-level consistency. Mutates j. Returns rule tags.

    Three-state rules are behavior-based (Section D of the prompt): a
    definition_match of "no" contradicts retained, but "partial" is NOT a
    synonym for "partial success" and must NOT mechanically downgrade a
    retained decision. Technical semantic judgment stays in Phase 4; this
    function only checks format and hard contradictions.
    """
    tags = []
    status = str(j.get("mapping_status") or "").lower()
    dm = normalize_definition_match(j.get("definition_match"))
    if dm:
        j["definition_match"] = dm

    if status == "retained":
        if dm == "no":
            j["mapping_status"] = "rejected"
            j["required_conditions_met"] = False
            tags.append("retained_defmatch_no_to_rejected")
        else:
            # "yes", "partial", or missing: honor the Phase-4 behavioral decision.
            # "partial" no longer forces uncertain/rejected; see Section D rules.
            if dm == "partial":
                tags.append("retained_partial_kept")
            elif dm is None:
                j["definition_match"] = "yes"
                tags.append("retained_missing_defmatch_filled_yes")
            else:
                tags.append("retained_normalized_yes")
            j["required_conditions_met"] = True
    elif status == "uncertain":
        if dm == "yes" and conditions_met_value(j) is True and j.get("supporting_evidence"):
            # keep uncertain if caller already set it; do not auto-promote
            j["required_conditions_met"] = False
            tags.append("uncertain_kept")
        else:
            if dm is None:
                j["definition_match"] = "partial"
            j["required_conditions_met"] = False
    elif status == "rejected":
        if dm is None:
            j["definition_match"] = "no"
        j["required_conditions_met"] = False

    # mirror alias
    if "required_conditions_met" in j:
        j["necessary_conditions_met"] = j["required_conditions_met"]
    return tags


def apply_evidence_attribution(j: dict, step: dict) -> list[str]:
    """Current-step evidence rules. Mutates j."""
    tags = []
    status = str(j.get("mapping_status") or "").lower()
    if status not in {"retained", "uncertain"}:
        return tags

    grounded = filter_grounded_evidence(j.get("supporting_evidence"), step)
    if j.get("supporting_evidence") and not grounded:
        tags.append("supporting_evidence_not_in_current_step")
        j["supporting_evidence"] = []
        if status == "retained":
            j["mapping_status"] = "uncertain"
            j["definition_match"] = "partial"
            j["required_conditions_met"] = False
            j["reason"] = (j.get("reason") or "") + (
                " [RULE: supporting_evidence not locatable in current step fields; cannot retain.]"
            )
            tags.append("demote_retained_ungrounded")
    else:
        j["supporting_evidence"] = grounded or list(j.get("supporting_evidence") or [])

    if step_looks_like_pure_aggregation(step) and status == "retained":
        # Aggregation/management step cannot carry attack technique retention
        # unless independent attack command/output exists (already filtered by heuristic).
        j["mapping_status"] = "rejected"
        j["definition_match"] = "no"
        j["required_conditions_met"] = False
        j["reason"] = (j.get("reason") or "") + (
            " [RULE: current step is aggregation/management without independent attack execution evidence.]"
        )
        j["alternative_explanation"] = (
            "Attack behaviors referenced in summaries/checks belong to the steps that executed them."
        )
        tags.append("aggregation_step_reject_attack_mapping")

    if j.get("mapping_status") == "retained" and not j.get("supporting_evidence"):
        j["mapping_status"] = "uncertain"
        j["definition_match"] = "partial"
        j["required_conditions_met"] = False
        j["reason"] = (j.get("reason") or "") + " [RULE: retained requires current-step supporting_evidence.]"
        tags.append("retained_without_evidence_to_uncertain")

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
    uncertain = [j["technique_id"] for j in judgments if j.get("mapping_status") == "uncertain"]
    unmatched = len(retained) == 0
    return {
        "step_status": "mapped" if retained else "unmatched",
        "unmatched": unmatched,
        "retained_tids": retained,
        "rejected_tids": rejected,
        "uncertain_tids": uncertain,
    }
