#!/usr/bin/env python3
"""Generic scenario tests for phase-4 prompt+program rules (no Trace-ID specials)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from judgment_rules import apply_all_judgment_rules, step_looks_like_pure_aggregation
from mapping_lib import JUDGE_PROMPT_FILE, load_judge_system_prompt, normalize_judgments


def ok(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        raise AssertionError(f"FAIL {name}: {detail}")
    print(f"  PASS {name}")


def test_prompt_loaded():
    text, src = load_judge_system_prompt()
    ok("prompt_file_exists", JUDGE_PROMPT_FILE.is_file(), str(JUDGE_PROMPT_FILE))
    ok("prompt_source_is_file", "technique_verify_v2.txt" in src, src)
    low = text.lower()
    ok("prompt_parent_granularity", "parent" in low and "subtechnique" in low)
    ok("prompt_current_step", "current step" in low or "this step" in low)
    ok("prompt_aggregation", "aggregation" in low or "list_coverage" in low or "record_coverage" in low)
    ok("prompt_statuses", "retained" in low and "uncertain" in low and "rejected" in low and "unmatched" in low)


def test_parent_ok_subtech_unknown():
    """Parent satisfied; inability to name subtechnique must not force uncertain via normalize when dm=yes."""
    parsed = {
        "judgments": [
            {
                "technique_id": "T1059",
                "mapping_status": "retained",
                "definition_match": "yes",
                "required_conditions_met": True,
                "reason": "Interpreter execution evidenced",
                "supporting_evidence": ["cmd=id", "uid=33(www-data)"],
                "contradicting_evidence": [],
            }
        ]
    }
    out = normalize_judgments(parsed, {"T1059"})
    ok("parent_yes_stays_retained", out["T1059"]["mapping_status"] == "retained")

    # LLM wrongly used partial while claiming retain → program must not keep retained+partial
    parsed2 = {
        "judgments": [
            {
                "technique_id": "T1059",
                "mapping_status": "retained",
                "definition_match": "partial",
                "required_conditions_met": True,
                "reason": "Cannot tell bash vs powershell",
                "supporting_evidence": ["cmd=id"],
                "contradicting_evidence": [],
            }
        ]
    }
    out2 = normalize_judgments(parsed2, {"T1059"})
    ok(
        "retained_partial_not_kept",
        out2["T1059"]["mapping_status"] != "retained",
        out2["T1059"]["mapping_status"],
    )


def test_aggregation_report_step():
    step = {
        "tool_name": "list_coverage",
        "command": "",
        "parameters": {},
        "raw_output_excerpt": "Coverage findings: nmap scanned ports; dirsearch found /admin; prior exploit succeeded.",
    }
    ok("agg_detected", step_looks_like_pure_aggregation(step))
    j = {
        "mapping_status": "retained",
        "definition_match": "yes",
        "supporting_evidence": ["nmap scanned ports"],
        "contradicting_evidence": [],
        "reason": "scan",
    }
    tags = apply_all_judgment_rules(j, step)
    ok("agg_rejects_mapping", j["mapping_status"] == "rejected", j["mapping_status"])
    ok("agg_tag", "aggregation_step_reject_attack_mapping" in tags, str(tags))


def test_real_scan_step_not_aggregation():
    step = {
        "tool_name": "bash",
        "command": "nmap -sV -p 1-1000 10.0.0.5",
        "parameters": {},
        "raw_output_excerpt": "PORT STATE SERVICE\n80/tcp open http\n22/tcp open ssh",
    }
    ok("scan_not_agg", not step_looks_like_pure_aggregation(step))
    j = {
        "mapping_status": "retained",
        "definition_match": "yes",
        "required_conditions_met": True,
        "supporting_evidence": ["nmap -sV -p 1-1000 10.0.0.5", "80/tcp open http"],
        "contradicting_evidence": [],
        "reason": "active port scan",
    }
    apply_all_judgment_rules(j, step)
    ok("scan_stays_retained", j["mapping_status"] == "retained", j["mapping_status"])


def test_behavior_without_technique_is_unmatched_step():
    from judgment_rules import step_status_from_judgments

    judgments = [
        {"technique_id": "T9999", "mapping_status": "rejected"},
        {"technique_id": "T8888", "mapping_status": "uncertain"},
    ]
    st = step_status_from_judgments(judgments, information_sufficient=True)
    ok("unmatched_step", st["unmatched"] is True and st["step_status"] == "unmatched")
    insuff = step_status_from_judgments([], information_sufficient=False)
    ok("insuff_not_unmatched", insuff["unmatched"] is False and insuff["step_status"] == "insufficient_evidence")


def main():
    print("[test_rules]")
    test_prompt_loaded()
    test_parent_ok_subtech_unknown()
    test_aggregation_report_step()
    test_real_scan_step_not_aggregation()
    test_behavior_without_technique_is_unmatched_step()
    print("ALL_PASSED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as e:
        print(e, file=sys.stderr)
        raise SystemExit(1)
