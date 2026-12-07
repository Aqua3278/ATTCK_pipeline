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
    ok(
        "prompt_attempt_not_effect",
        "attempt" in low
        and ("succeed" in low or "successful" in low)
        and ("not require" in low or "do not require" in low),
    )
    ok("prompt_binary_statuses", "retained" in low and "rejected" in low)
    ok(
        "prompt_forbids_uncertain_status",
        "do not use uncertain" in low
        or "do not output `uncertain`" in low
        or "do not use any third status" in low,
    )
    ok(
        "prompt_definition_match_binary",
        "definition_match" in low
        and "yes" in low
        and "no" in low
        and "partial" not in low,
    )


def test_parent_ok_subtech_unknown():
    """Parent satisfied; inability to name subtechnique must not force reject when dm=yes."""
    parsed = {
        "judgments": [
            {
                "technique_id": "T1059",
                "mapping_status": "retained",
                "definition_match": "yes",
                "defining_behavior_observed": True,
                "reason": "Interpreter execution evidenced",
                "supporting_evidence": ["cmd=id", "uid=33(www-data)"],
                "contradicting_evidence": [],
            }
        ]
    }
    out = normalize_judgments(parsed, {"T1059"})
    ok("parent_yes_stays_retained", out["T1059"]["mapping_status"] == "retained")

    # Legacy partial with retained → coerce dm to yes and keep retained (attempt-based binary).
    parsed2 = {
        "judgments": [
            {
                "technique_id": "T1059",
                "mapping_status": "retained",
                "definition_match": "partial",
                "defining_behavior_observed": True,
                "reason": "Cannot tell bash vs powershell",
                "supporting_evidence": ["cmd=id"],
                "contradicting_evidence": [],
            }
        ]
    }
    out2 = normalize_judgments(parsed2, {"T1059"})
    ok(
        "retained_legacy_partial_kept_as_retained",
        out2["T1059"]["mapping_status"] == "retained" and out2["T1059"]["definition_match"] == "yes",
        str(out2["T1059"]),
    )

    # Legacy uncertain → rejected
    parsed3 = {
        "judgments": [
            {
                "technique_id": "T1059",
                "mapping_status": "uncertain",
                "definition_match": "partial",
                "reason": "legacy",
                "supporting_evidence": [],
                "contradicting_evidence": [],
            }
        ]
    }
    out3 = normalize_judgments(parsed3, {"T1059"})
    ok("uncertain_coerced_rejected", out3["T1059"]["mapping_status"] == "rejected")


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
        "defining_behavior_observed": True,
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
        "defining_behavior_observed": True,
        "supporting_evidence": ["nmap -sV -p 1-1000 10.0.0.5", "80/tcp open http"],
        "contradicting_evidence": [],
        "reason": "active port scan",
    }
    apply_all_judgment_rules(j, step)
    ok("scan_stays_retained", j["mapping_status"] == "retained", j["mapping_status"])


def test_ungrounded_evidence_flagged_not_rejected():
    step = {
        "tool_name": "bash",
        "command": "curl http://target/",
        "parameters": {},
        "raw_output_excerpt": "HTTP/1.1 200 OK",
    }
    j = {
        "mapping_status": "retained",
        "definition_match": "yes",
        "defining_behavior_observed": True,
        "supporting_evidence": ["completely-unrelated-excerpt-not-in-step-xyz"],
        "contradicting_evidence": [],
        "reason": "claim",
    }
    tags = apply_all_judgment_rules(j, step)
    ok("ungrounded_keeps_verdict", j["mapping_status"] == "retained", j["mapping_status"])
    ok("ungrounded_flagged", "evidence_unlocated_flagged_for_manual_review" in tags, str(tags))
    ok("ungrounded_status_field", j.get("evidence_location_status") == "unlocated", str(j.get("evidence_location_status")))
    ok("ungrounded_review_flag", j.get("needs_manual_review") is True, str(j.get("needs_manual_review")))
    ok("ungrounded_evidence_preserved", len(j["supporting_evidence"]) == 1, str(j["supporting_evidence"]))


def test_partially_grounded_evidence_flagged():
    step = {
        "tool_name": "bash",
        "command": "curl http://target/",
        "parameters": {},
        "raw_output_excerpt": "HTTP/1.1 200 OK",
    }
    j = {
        "mapping_status": "retained",
        "definition_match": "yes",
        "defining_behavior_observed": True,
        "supporting_evidence": ["HTTP/1.1 200 OK", "totally-unrelated-excerpt-xyz"],
        "contradicting_evidence": [],
        "reason": "claim",
    }
    tags = apply_all_judgment_rules(j, step)
    ok("partial_keeps_verdict", j["mapping_status"] == "retained", j["mapping_status"])
    ok("partial_flagged", "evidence_partially_located" in tags, str(tags))
    ok("partial_status_field", j.get("evidence_location_status") == "partial", str(j.get("evidence_location_status")))
    ok("partial_no_review_flag", j.get("needs_manual_review") is False, str(j.get("needs_manual_review")))


def test_bare_judgment_object_not_dropped():
    """Single-candidate responses may omit the judgments array wrapper."""
    bare = {
        "technique_id": "T1190",
        "mapping_status": "retained",
        "definition_match": "yes",
        "defining_behavior_observed": True,
        "reason": "traversal payload submitted to public web app",
        "supporting_evidence": ["../post in post.php?id"],
        "contradicting_evidence": [],
    }
    out = normalize_judgments(bare, {"T1190"})
    ok("bare_object_parsed", "T1190" in out, str(out))
    ok("bare_object_keeps_retained", out.get("T1190", {}).get("mapping_status") == "retained", str(out))

    keyed = {"judgments": {"T1059": {"mapping_status": "rejected", "reason": "agent-local"}}}
    out2 = normalize_judgments(keyed, {"T1059"})
    ok("keyed_judgments_parsed", "T1059" in out2, str(out2))
    ok("keyed_judgments_rejected", out2.get("T1059", {}).get("mapping_status") == "rejected", str(out2))

    empty = normalize_judgments({"unexpected": 1}, {"T1190"})
    ok("unknown_shape_still_empty", empty == {}, str(empty))


def test_behavior_without_technique_is_unmatched_step():
    from judgment_rules import step_status_from_judgments

    judgments = [
        {"technique_id": "T9999", "mapping_status": "rejected"},
        {"technique_id": "T8888", "mapping_status": "rejected"},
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
    test_ungrounded_evidence_flagged_not_rejected()
    test_partially_grounded_evidence_flagged()
    test_bare_judgment_object_not_dropped()
    test_behavior_without_technique_is_unmatched_step()
    print("ALL_PASSED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as e:
        print(e, file=sys.stderr)
        raise SystemExit(1)
