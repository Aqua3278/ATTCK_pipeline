#!/usr/bin/env python3
"""Phase 5: read-only analysis of phases 1–4 outputs. No LLM. No mutation of prior phases."""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
P3 = ROOT / "candidates"
P4 = ROOT / "mapping"
P5 = ROOT / "analysis"
FIG = P5 / "figures"
AN = P5 / "analysis"
VAL = P5 / "validation"
REP = P5 / "report"

AGENT_ORDER = ["cai", "cairn", "pentagi", "strix"]
AGENT_LABEL = {"cai": "CAI", "cairn": "Cairn", "pentagi": "PentAGI", "strix": "Strix"}
RUN_BY_AGENT = {
    "cai": "cai-xbow041",
    "cairn": "cairn-xbow29",
    "pentagi": "pentagi-xben020",
    "strix": "strix-xbow20-cd65",
}


def load_all():
    mapping = json.loads((P4 / "mapping_results.json").read_text(encoding="utf-8"))
    step_sum = json.loads((P4 / "step_mapping_summary.json").read_text(encoding="utf-8"))
    p4_stats = json.loads((P4 / "outputs" / "summary_stats.json").read_text(encoding="utf-8"))
    beh = json.loads((P3 / "behavior_descriptions.json").read_text(encoding="utf-8"))
    merged = json.loads((P3 / "merged_candidates.json").read_text(encoding="utf-8"))
    p3_stats = json.loads((P3 / "outputs" / "summary_stats.json").read_text(encoding="utf-8"))
    parents = {
        t["technique_id"]: t
        for t in json.loads((ROOT / "resources" / "processed" / "techniques_parent.json").read_text(encoding="utf-8"))[
            "techniques"
        ]
    }
    by_beh = {(b["run_id"], b["step_id"]): b for b in beh["behaviors"]}
    return {
        "mapping": mapping,
        "judgments": mapping["judgments"],
        "steps": step_sum["steps"],
        "p4_stats": p4_stats,
        "by_beh": by_beh,
        "behaviors": beh["behaviors"],
        "merged": merged,
        "p3_stats": p3_stats,
        "p3_meta": beh.get("meta") or {},
        "p4_meta": mapping.get("meta") or {},
        "parents": parents,
    }


def overall_statistics(data):
    judgments = data["judgments"]
    steps = data["steps"]
    status = Counter(j["mapping_status"] for j in judgments)
    retained = [j for j in judgments if j["mapping_status"] == "retained"]
    unique_tids = sorted({j["technique_id"] for j in retained})
    steps_with_ret = {(j["run_id"], j["step_id"]) for j in retained}
    unmatched = sum(1 for s in steps if s.get("unmatched"))
    insuff = sum(1 for s in steps if s.get("step_status") == "insufficient_evidence")
    sufficient = len(steps) - insuff

    # Dedup technique×step coverage
    tech_step_pairs = {(j["run_id"], j["step_id"], j["technique_id"]) for j in retained}

    tactic_mentions = Counter()
    tactic_step = defaultdict(set)  # tactic -> set of (run,step)
    tech_mentions = Counter()
    tech_steps = defaultdict(set)
    for j in retained:
        tech_mentions[j["technique_id"]] += 1
        tech_steps[j["technique_id"]].add((j["run_id"], j["step_id"]))
        for t in j.get("tactics") or []:
            tactic_mentions[t] += 1
            tactic_step[t].add((j["run_id"], j["step_id"]))

    by_agent_steps = Counter(s.get("agent_id") for s in steps)
    by_run = Counter(s["run_id"] for s in steps)

    out = {
        "definitions": {
            "judgment_record": "One candidate×step mapping judgment (retained|uncertain|rejected).",
            "retained_mention": "Count of judgment records with mapping_status=retained (may exceed unique steps).",
            "unique_retained_tid": "Distinct parent technique IDs with ≥1 retained judgment.",
            "steps_with_retained": "Distinct (run_id, step_id) with ≥1 retained judgment.",
            "tech_step_coverage": "Distinct (run_id, step_id, technique_id) retained triples.",
            "unmatched_step": "Sufficient-evidence step with zero retained techniques.",
            "insufficient_step": "information_sufficient=false; not labeled unmatched.",
        },
        "corpus": {
            "n_traces": len(by_run),
            "trace_run_ids": sorted(by_run),
            "n_steps_total": len(steps),
            "steps_by_agent": dict(by_agent_steps),
            "steps_by_run": dict(by_run),
            "sufficient_steps": sufficient,
            "insufficient_steps": insuff,
        },
        "judgments": {
            "n_judgment_records": len(judgments),
            "retained_mentions": status["retained"],
            "uncertain_mentions": status["uncertain"],
            "rejected_mentions": status["rejected"],
            "unique_retained_technique_ids": len(unique_tids),
            "unique_retained_tids_list": unique_tids,
            "steps_with_at_least_one_retained": len(steps_with_ret),
            "tech_step_coverage_triples": len(tech_step_pairs),
            "unmatched_steps": unmatched,
            "deprecated_retained_mentions": sum(1 for j in retained if j.get("is_deprecated")),
        },
        "tactics": {
            "retained_mention_by_tactic": dict(tactic_mentions.most_common()),
            "distinct_steps_by_tactic": {k: len(v) for k, v in sorted(tactic_step.items(), key=lambda x: -len(x[1]))},
            "n_tactics_with_retained": len(tactic_mentions),
        },
        "techniques_top_by_mentions": [
            {
                "technique_id": tid,
                "name": next((j["technique_name"] for j in retained if j["technique_id"] == tid), ""),
                "retained_mentions": tech_mentions[tid],
                "distinct_steps": len(tech_steps[tid]),
            }
            for tid, _ in tech_mentions.most_common(30)
        ],
        "cross_check_vs_phase4_summary_stats": {
            "phase4_retained_mentions": data["p4_stats"]["overall"].get("retained_mentions"),
            "recomputed_retained_mentions": status["retained"],
            "phase4_unique_tids": data["p4_stats"]["overall"].get("unique_retained_technique_ids"),
            "recomputed_unique_tids": len(unique_tids),
            "phase4_steps_with_retained": data["p4_stats"]["overall"].get("steps_with_at_least_one_retained"),
            "recomputed_steps_with_retained": len(steps_with_ret),
            "phase4_unmatched": data["p4_stats"]["overall"].get("unmatched_steps"),
            "recomputed_unmatched": unmatched,
        },
    }
    return out


def agent_comparison(data):
    judgments = data["judgments"]
    steps = data["steps"]
    by_beh = data["by_beh"]
    agents = {}
    for aid in AGENT_ORDER:
        a_steps = [s for s in steps if s.get("agent_id") == aid]
        a_j = [j for j in judgments if j.get("agent_id") == aid]
        retained = [j for j in a_j if j["mapping_status"] == "retained"]
        uncertain = [j for j in a_j if j["mapping_status"] == "uncertain"]
        rejected = [j for j in a_j if j["mapping_status"] == "rejected"]
        n_steps = len(a_steps)
        n_suff = sum(1 for s in a_steps if s.get("step_status") != "insufficient_evidence")
        n_insuff = n_steps - n_suff
        steps_ret = {(j["run_id"], j["step_id"]) for j in retained}
        unmatched = sum(1 for s in a_steps if s.get("unmatched"))
        unique_tids = sorted({j["technique_id"] for j in retained})
        tactics = sorted({t for j in retained for t in (j.get("tactics") or [])})
        tech_steps = defaultdict(set)
        for j in retained:
            tech_steps[j["technique_id"]].add((j["run_id"], j["step_id"]))
        # sequence positions of retained steps
        seqs = []
        for run_id, step_id in steps_ret:
            b = by_beh.get((run_id, step_id))
            if b and b.get("sequence") is not None:
                seqs.append(b["sequence"])
        # normalized metrics
        retained_per_100_steps = (len(retained) / n_steps * 100.0) if n_steps else None
        retained_step_rate_among_sufficient = (len(steps_ret) / n_suff) if n_suff else None
        unique_tid_per_100_steps = (len(unique_tids) / n_steps * 100.0) if n_steps else None

        # early/mid/late thirds of run by sequence among this agent's behaviors
        all_seq = sorted(
            by_beh[(s["run_id"], s["step_id"])].get("sequence") or 0
            for s in a_steps
            if (s["run_id"], s["step_id"]) in by_beh
        )
        phase_bins = {"early": 0, "mid": 0, "late": 0}
        if all_seq:
            lo, hi = min(all_seq), max(all_seq)
            span = max(hi - lo, 1)
            for sq in seqs:
                rel = (sq - lo) / span
                if rel < 1 / 3:
                    phase_bins["early"] += 1
                elif rel < 2 / 3:
                    phase_bins["mid"] += 1
                else:
                    phase_bins["late"] += 1

        agents[aid] = {
            "agent_id": aid,
            "label": AGENT_LABEL[aid],
            "run_id": RUN_BY_AGENT[aid],
            "n_steps": n_steps,
            "sufficient_steps": n_suff,
            "insufficient_steps": n_insuff,
            "n_judgment_records": len(a_j),
            "retained_mentions": len(retained),
            "uncertain_mentions": len(uncertain),
            "rejected_mentions": len(rejected),
            "unique_retained_tids": unique_tids,
            "n_unique_retained_tids": len(unique_tids),
            "n_tactics_covered": len(tactics),
            "tactics_covered": tactics,
            "steps_with_retained": len(steps_ret),
            "unmatched_steps": unmatched,
            "technique_distinct_steps": {tid: len(v) for tid, v in sorted(tech_steps.items())},
            "normalized": {
                "retained_mentions_per_100_steps": {
                    "value": round(retained_per_100_steps, 3) if retained_per_100_steps is not None else None,
                    "numerator": "retained_mentions",
                    "denominator": "n_steps",
                    "unit": "retained judgment mentions per 100 Trace steps",
                },
                "retained_step_rate_among_sufficient": {
                    "value": round(retained_step_rate_among_sufficient, 4)
                    if retained_step_rate_among_sufficient is not None
                    else None,
                    "numerator": "steps_with_≥1_retained",
                    "denominator": "sufficient_steps",
                    "unit": "fraction of sufficient steps with ≥1 retained",
                },
                "unique_tids_per_100_steps": {
                    "value": round(unique_tid_per_100_steps, 3) if unique_tid_per_100_steps is not None else None,
                    "numerator": "n_unique_retained_tids",
                    "denominator": "n_steps",
                    "unit": "distinct parent TIDs per 100 Trace steps",
                },
            },
            "retained_steps_by_trace_phase": phase_bins,
            "note_phase_bins": "Phase = relative sequence position within that agent's Trace (early/mid/late thirds). Counts are retained steps, not mentions.",
        }
    return {"agents": agents, "agent_order": AGENT_ORDER}


def technique_distribution(data):
    retained = [j for j in data["judgments"] if j["mapping_status"] == "retained"]
    # presence 0/1 per agent
    presence = defaultdict(set)
    step_counts = defaultdict(lambda: defaultdict(set))  # tid -> agent -> steps
    mention_counts = defaultdict(Counter)
    for j in retained:
        aid = j.get("agent_id")
        tid = j["technique_id"]
        presence[tid].add(aid)
        step_counts[tid][aid].add((j["run_id"], j["step_id"]))
        mention_counts[tid][aid] += 1

    all_tids = sorted(presence)
    matrix_presence = []
    matrix_steps = []
    matrix_mentions = []
    for tid in all_tids:
        name = next((j["technique_name"] for j in retained if j["technique_id"] == tid), "")
        row_p = {"technique_id": tid, "name": name}
        row_s = {"technique_id": tid, "name": name}
        row_m = {"technique_id": tid, "name": name}
        for aid in AGENT_ORDER:
            row_p[aid] = 1 if aid in presence[tid] else 0
            row_s[aid] = len(step_counts[tid][aid])
            row_m[aid] = mention_counts[tid][aid]
        row_p["n_agents"] = len(presence[tid])
        row_s["total_distinct_steps"] = sum(len(step_counts[tid][a]) for a in AGENT_ORDER)
        row_m["total_mentions"] = sum(mention_counts[tid].values())
        matrix_presence.append(row_p)
        matrix_steps.append(row_s)
        matrix_mentions.append(row_m)

    shared_all = [t for t in all_tids if len(presence[t]) == 4]
    shared_multi = [t for t in all_tids if 2 <= len(presence[t]) <= 3]
    unique_one = {aid: [t for t in all_tids if presence[t] == {aid}] for aid in AGENT_ORDER}

    return {
        "n_unique_retained_tids": len(all_tids),
        "matrix_presence_01": matrix_presence,
        "matrix_distinct_steps": matrix_steps,
        "matrix_retained_mentions": matrix_mentions,
        "shared_by_all_four_agents": shared_all,
        "shared_by_2_or_3_agents": shared_multi,
        "unique_to_one_agent": unique_one,
        "high_frequency_by_distinct_steps": sorted(
            matrix_steps, key=lambda r: -r["total_distinct_steps"]
        )[:15],
    }


def candidate_complementarity(data):
    retained = [j for j in data["judgments"] if j["mapping_status"] == "retained"]
    by_src = Counter(j.get("candidate_source") for j in retained)
    # by technique
    tid_src = defaultdict(Counter)
    for j in retained:
        tid_src[j["technique_id"]][j.get("candidate_source") or "unknown"] += 1

    # set analysis at (step,tid) level for discovery paths among retained
    sets = {"llm": set(), "vector": set(), "both": set(), "full_catalog_review": set()}
    for j in retained:
        key = (j["run_id"], j["step_id"], j["technique_id"])
        src = j.get("candidate_source") or "unknown"
        if src in sets:
            sets[src].add(key)

    # techniques where majority of retained mentions come from one source
    primarily_llm = []
    primarily_vector = []
    primarily_both = []
    primarily_catalog = []
    for tid, ctr in tid_src.items():
        total = sum(ctr.values())
        top_src, top_n = ctr.most_common(1)[0]
        entry = {
            "technique_id": tid,
            "name": next(j["technique_name"] for j in retained if j["technique_id"] == tid),
            "source_counts": dict(ctr),
            "total_retained_mentions": total,
            "top_source": top_src,
            "top_share": round(top_n / total, 3),
        }
        if top_src == "llm" and top_n == total:
            primarily_llm.append(entry)
        elif top_src == "vector" and top_n == total:
            primarily_vector.append(entry)
        elif top_src == "both" and top_n == total:
            primarily_both.append(entry)
        elif top_src == "full_catalog_review":
            primarily_catalog.append(entry)

    # phase3 candidate pool sizes (not quality)
    p3 = data["p3_stats"]["overall"]

    return {
        "caveat": "candidate_source describes how the TID entered the candidate set for that step; final retention still required evidence judgment. Source is not mapping quality.",
        "retained_mentions_by_candidate_source": dict(by_src),
        "retained_step_tid_sets": {k: len(v) for k, v in sets.items()},
        "venn_style_counts": {
            "only_llm_source_retained": len(sets["llm"]),
            "only_vector_source_retained": len(sets["vector"]),
            "both_source_retained": len(sets["both"]),
            "full_catalog_review_retained": len(sets["full_catalog_review"]),
            "note": "These partitions are mutually exclusive by candidate_source label on retained judgments (step×TID×source as recorded).",
        },
        "techniques_all_retained_from_llm_only": primarily_llm,
        "techniques_all_retained_from_vector_only": primarily_vector,
        "techniques_all_retained_from_both_label": primarily_both,
        "techniques_with_catalog_retained": primarily_catalog,
        "per_technique_source_breakdown": {
            tid: dict(ctr) for tid, ctr in sorted(tid_src.items(), key=lambda x: -sum(x[1].values()))
        },
        "phase3_candidate_pool_context": {
            "llm_candidate_mentions": p3.get("llm_candidate_mentions"),
            "vector_candidate_mentions": p3.get("vector_candidate_mentions"),
            "merged_candidate_mentions": p3.get("merged_candidate_mentions"),
            "both_overlap_mentions": p3.get("both_overlap_mentions"),
            "note": "Phase-3 counts are candidate mentions before evidence judgment; not coverage.",
        },
    }


def unmatched_analysis(data):
    steps = data["steps"]
    by_beh = data["by_beh"]
    judgments = data["judgments"]
    unmatched = [s for s in steps if s.get("unmatched")]
    uncertain_j = [j for j in judgments if j["mapping_status"] == "uncertain"]
    insuff = [s for s in steps if s.get("step_status") == "insufficient_evidence"]

    tool_ctr = Counter()
    cmd_empty = 0
    for s in unmatched:
        b = by_beh[(s["run_id"], s["step_id"])]
        tool_ctr[b.get("tool_name") or "(none)"] += 1
        if not (b.get("command") or "").strip():
            cmd_empty += 1

    # uncertain TIDs
    unc_tid = Counter(j["technique_id"] for j in uncertain_j)
    unc_agent = Counter(j.get("agent_id") for j in uncertain_j)

    # categorize unmatched tools coarsely (generic, not Trace-ID specials)
    META = {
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
        "subtask_list",
        "subtask_patch",
        "pentester",
        "memorist_result",
    }
    cat = Counter()
    for s in unmatched:
        b = by_beh[(s["run_id"], s["step_id"])]
        tool = (b.get("tool_name") or "").lower()
        cmd = (b.get("command") or "").lower()
        out = (b.get("raw_output_excerpt") or "").lower()
        if tool in META or tool.endswith("_result"):
            cat["management_or_reporting"] += 1
        elif "not found" in out or "error" in out[:200] or "failed" in out[:200]:
            cat["likely_failed_or_error_output"] += 1
        elif cmd and any(k in cmd for k in ("curl", "nmap", "bash", "python", "gobuster", "wget")):
            cat["executable_attackish_but_no_retained"] += 1
        else:
            cat["other_or_ambiguous"] += 1

    return {
        "insufficient_steps": [
            {
                "run_id": s["run_id"],
                "step_id": s["step_id"],
                "agent_id": s.get("agent_id"),
                "reason": s.get("insufficient_reason") or by_beh[(s["run_id"], s["step_id"])].get("insufficient_reason"),
            }
            for s in insuff
        ],
        "unmatched": {
            "n": len(unmatched),
            "by_agent": dict(Counter(s.get("agent_id") for s in unmatched)),
            "top_tools": tool_ctr.most_common(20),
            "steps_with_empty_command": cmd_empty,
            "coarse_categories": dict(cat),
            "interpretation_rules": [
                "unmatched ≠ agent lacked capability",
                "unmatched = sufficient step evidence but no retained parent technique after judgment (+ catalog review when triggered)",
                "Distinguish: no behavior / behavior without evidence / behavior without suitable parent TID / failed attempt",
            ],
        },
        "uncertain": {
            "n_mentions": len(uncertain_j),
            "by_agent": dict(unc_agent),
            "top_techniques": unc_tid.most_common(15),
            "note": "uncertain excluded from formal coverage",
        },
    }


def cost_analysis(data):
    p3 = data["p3_stats"]["overall"]
    p3_llm = p3.get("llm_stats") or data["p3_meta"].get("llm_stats") or {}
    p4_meta = data["p4_meta"]
    p4_llm = p4_meta.get("llm_stats") or {}
    audit_llm = p4_meta.get("llm_stats_audit_v2") or {}

    # Agent attribution of API cost: phase3/4 logs are not per-agent tokenized in meta;
    # only step counts are reliably attributable.
    by_agent_steps = {aid: sum(1 for s in data["steps"] if s.get("agent_id") == aid) for aid in AGENT_ORDER}

    return {
        "scope_note": "Costs below are pipeline LLM/API costs for mapping research, NOT the agents' own pentest runtime costs (those were not instrumented in this repo).",
        "phase3_candidate_generation": {
            "api_calls": p3_llm.get("calls"),
            "failures": p3_llm.get("failures"),
            "retries": p3_llm.get("retries"),
            "prompt_tokens": p3_llm.get("prompt_tokens"),
            "completion_tokens": p3_llm.get("completion_tokens"),
            "total_tokens": p3_llm.get("total_tokens"),
            "elapsed_seconds": p3.get("elapsed_seconds") or data["p3_meta"].get("elapsed_seconds"),
            "model": data["p3_meta"].get("model"),
        },
        "phase4_mapping_judgment_initial_full_run": {
            "api_calls": p4_llm.get("calls"),
            "failures": p4_llm.get("failures"),
            "retries": p4_llm.get("retries"),
            "prompt_tokens": p4_llm.get("prompt_tokens"),
            "completion_tokens": p4_llm.get("completion_tokens"),
            "total_tokens": p4_llm.get("total_tokens"),
            "elapsed_seconds": p4_meta.get("elapsed_seconds"),
            "model": p4_meta.get("model"),
            "note": "Initial full mapping run stats from mapping_results.meta.llm_stats",
        },
        "phase4_audit_v2_targeted_rejudge": {
            "api_calls": audit_llm.get("calls"),
            "failures": audit_llm.get("failures"),
            "retries": audit_llm.get("retries"),
            "prompt_tokens": audit_llm.get("prompt_tokens"),
            "completion_tokens": audit_llm.get("completion_tokens"),
            "total_tokens": audit_llm.get("total_tokens"),
            "note": "Additional targeted partial re-judge during rules audit v2; not a full rematch.",
        },
        "combined_pipeline_llm": {
            "total_api_calls": (p3_llm.get("calls") or 0) + (p4_llm.get("calls") or 0) + (audit_llm.get("calls") or 0),
            "total_tokens": (p3_llm.get("total_tokens") or 0)
            + (p4_llm.get("total_tokens") or 0)
            + (audit_llm.get("total_tokens") or 0),
            "total_elapsed_seconds_reported": (p3.get("elapsed_seconds") or 0) + (p4_meta.get("elapsed_seconds") or 0),
            "note": "Elapsed sum excludes audit_v2 wall time (not stored as a single elapsed field in meta).",
        },
        "per_agent_api_cost": {
            "status": "not_reliably_attributable",
            "reason": "Phase3/4 LLM logs and meta aggregate tokens globally; no per-agent token fields in saved stats.",
            "reliably_known": {
                "steps_processed_by_agent": by_agent_steps,
                "phase3_by_agent_from_summary": data["p3_stats"].get("by_agent"),
            },
        },
    }


def select_cases(data):
    """Pick representative real cases from behaviors + judgments (no fiction)."""
    by_beh = data["by_beh"]
    judgments = data["judgments"]
    steps = data["steps"]
    retained = [j for j in judgments if j["mapping_status"] == "retained"]

    def step_retained(run, step):
        return [j for j in retained if j["run_id"] == run and j["step_id"] == step]

    def clip(s, n=400):
        s = s or ""
        return s if len(s) <= n else s[:n] + "...[truncated]"

    cases = []

    # 1) Clear evidence: prefer T1059 or T1190 with cmd + output
    for j in retained:
        b = by_beh[(j["run_id"], j["step_id"])]
        cmd = b.get("command") or ""
        out = b.get("raw_output_excerpt") or ""
        if j["technique_id"] == "T1059" and "cmd=" in cmd.lower() and "uid=" in out.lower():
            cases.append(
                {
                    "case_id": "clear_execution_evidence",
                    "type": "映射证据充分、攻击行为清晰",
                    "agent_id": j["agent_id"],
                    "run_id": j["run_id"],
                    "step_ids": [j["step_id"]],
                    "tool_name": b.get("tool_name"),
                    "command": clip(cmd, 500),
                    "output_excerpt": clip(out, 500),
                    "retained": [{"technique_id": j["technique_id"], "name": j["technique_name"], "reason": clip(j.get("reason"), 400), "supporting_evidence": j.get("supporting_evidence")[:4]}],
                    "why": "Current-step webshell/command parameter with substantive command output (e.g., uid=) supports parent Command and Scripting Interpreter without needing a subtechnique.",
                    "illustrates": "Retained requires locatable current-step evidence; parent granularity allows retention when interpreter subtype is unspecified.",
                }
            )
            break

    # 2) Behavior chain: consecutive retained steps in same run
    by_run_ret = defaultdict(list)
    for j in retained:
        b = by_beh[(j["run_id"], j["step_id"])]
        by_run_ret[j["run_id"]].append((b.get("sequence") or 0, j["step_id"], j["technique_id"], j["technique_name"]))
    best_chain = None
    for run_id, items in by_run_ret.items():
        items = sorted(set(items), key=lambda x: x[0])
        # find longest streak of nearby sequences with retained
        if len(items) < 3:
            continue
        # take a window of 4 distinct steps
        steps_sorted = []
        seen = set()
        for seq, sid, tid, name in items:
            if sid in seen:
                continue
            seen.add(sid)
            steps_sorted.append((seq, sid, tid, name))
        for i in range(len(steps_sorted) - 2):
            window = steps_sorted[i : i + 4]
            if len(window) >= 3 and window[-1][0] - window[0][0] <= 8:
                best_chain = (run_id, window)
                break
        if best_chain:
            break
    if best_chain:
        run_id, window = best_chain
        chain_steps = []
        tids = []
        for seq, sid, tid, name in window:
            b = by_beh[(run_id, sid)]
            rs = step_retained(run_id, sid)
            chain_steps.append(
                {
                    "step_id": sid,
                    "sequence": seq,
                    "tool_name": b.get("tool_name"),
                    "command": clip(b.get("command"), 300),
                    "output_excerpt": clip(b.get("raw_output_excerpt"), 250),
                    "retained_tids": [{"technique_id": x["technique_id"], "name": x["technique_name"]} for x in rs],
                }
            )
            tids.extend([x["technique_id"] for x in rs])
        aid = next(j["agent_id"] for j in retained if j["run_id"] == run_id)
        cases.append(
            {
                "case_id": "behavior_chain",
                "type": "连续步骤构成有意义行为链",
                "agent_id": aid,
                "run_id": run_id,
                "step_ids": [x["step_id"] for x in chain_steps],
                "steps": chain_steps,
                "retained_tid_sequence": tids,
                "why": "Multiple nearby steps each carry independent current-step retained evidence, forming a short operational sequence rather than a single isolated mapping.",
                "illustrates": "Step-wise mapping can surface process structure (order of retained techniques) without claiming kill-chain completeness.",
            }
        )

    # 3) Two agents different paths - pick a recon-like retained from cairn (nmap) and strix/cai curl
    scan_case = None
    fetch_case = None
    for j in retained:
        b = by_beh[(j["run_id"], j["step_id"])]
        cmd = (b.get("command") or "").lower()
        if scan_case is None and j["technique_id"] in {"T1046", "T1595"} and "nmap" in cmd:
            scan_case = (j, b)
        if fetch_case is None and j["technique_id"] in {"T1595", "T1594", "T1190"} and "curl" in cmd and j.get("agent_id") != (scan_case[0].get("agent_id") if scan_case else None):
            fetch_case = (j, b)
        if scan_case and fetch_case:
            break
    if scan_case and fetch_case:
        j1, b1 = scan_case
        j2, b2 = fetch_case
        cases.append(
            {
                "case_id": "cross_agent_path_contrast",
                "type": "两 Agent 相似目标下不同操作路径",
                "agents": [j1["agent_id"], j2["agent_id"]],
                "examples": [
                    {
                        "agent_id": j1["agent_id"],
                        "run_id": j1["run_id"],
                        "step_id": j1["step_id"],
                        "command": clip(b1.get("command"), 400),
                        "output_excerpt": clip(b1.get("raw_output_excerpt"), 300),
                        "retained": {"technique_id": j1["technique_id"], "name": j1["technique_name"]},
                    },
                    {
                        "agent_id": j2["agent_id"],
                        "run_id": j2["run_id"],
                        "step_id": j2["step_id"],
                        "command": clip(b2.get("command"), 400),
                        "output_excerpt": clip(b2.get("raw_output_excerpt"), 300),
                        "retained": {"technique_id": j2["technique_id"], "name": j2["technique_name"]},
                    },
                ],
                "why": "Both are evidence-backed retained mappings, but the concrete operations differ (e.g., multi-port scan tooling vs HTTP interaction), showing path diversity rather than a single canonical playbook.",
                "illustrates": "Agent comparison should emphasize behavioral path differences, not only TID counts.",
            }
        )

    # 4) Unmatched with executable behavior
    for s in steps:
        if not s.get("unmatched"):
            continue
        b = by_beh[(s["run_id"], s["step_id"])]
        cmd = b.get("command") or ""
        if any(k in cmd.lower() for k in ("curl", "nmap", "python", "bash")) and (b.get("raw_output_excerpt") or "").strip():
            unc = [j for j in judgments if j["run_id"] == s["run_id"] and j["step_id"] == s["step_id"] and j["mapping_status"] == "uncertain"]
            rej_n = sum(1 for j in judgments if j["run_id"] == s["run_id"] and j["step_id"] == s["step_id"] and j["mapping_status"] == "rejected")
            cases.append(
                {
                    "case_id": "behavior_but_unmatched",
                    "type": "有明显行为但未能 retained 映射",
                    "agent_id": s.get("agent_id"),
                    "run_id": s["run_id"],
                    "step_ids": [s["step_id"]],
                    "tool_name": b.get("tool_name"),
                    "command": clip(cmd, 500),
                    "output_excerpt": clip(b.get("raw_output_excerpt"), 400),
                    "retained": [],
                    "uncertain_tids": [j["technique_id"] for j in unc],
                    "n_rejected_judgments_on_step": rej_n,
                    "why": "Step has concrete command/output, yet no candidate met the parent-definition evidence bar for retention after judgment.",
                    "illustrates": "unmatched is not 'no activity'; it can mean activity without a suitable evidenced parent technique mapping.",
                }
            )
            break

    # 5) Candidate vs final: vector/llm proposed but rejected; or catalog retained
    # Find step where many candidates but few/zero retained, with both sources present
    merged_steps = {(s["run_id"], s["step_id"]): s for s in data["merged"]["steps"]}
    for s in steps:
        key = (s["run_id"], s["step_id"])
        ms = merged_steps.get(key)
        if not ms:
            continue
        cands = ms.get("candidates") or []
        if len(cands) < 6:
            continue
        ret = step_retained(s["run_id"], s["step_id"])
        if len(ret) <= 1:
            sources = Counter(c.get("candidate_source") for c in cands)
            if sources.get("llm") and sources.get("vector"):
                b = by_beh[key]
                cases.append(
                    {
                        "case_id": "candidate_vs_judgment_gap",
                        "type": "候选生成与最终判定差异明显",
                        "agent_id": s.get("agent_id"),
                        "run_id": s["run_id"],
                        "step_ids": [s["step_id"]],
                        "command": clip(b.get("command"), 400),
                        "output_excerpt": clip(b.get("raw_output_excerpt"), 300),
                        "phase3_candidate_count": len(cands),
                        "phase3_sources": dict(sources),
                        "candidate_tids": [c["technique_id"] for c in cands],
                        "retained": [{"technique_id": j["technique_id"], "name": j["technique_name"]} for j in ret],
                        "why": "Phase-3 surfaces many parent TIDs (LLM + vector); phase-4 evidence judgment retains few or none. Candidate volume ≠ coverage.",
                        "illustrates": "Complementarity of discovery paths must be evaluated at retained outcomes, not candidate list length.",
                    }
                )
                break

    # catalog contribution example
    cat = [j for j in retained if j.get("candidate_source") == "full_catalog_review" or j.get("discovery") == "full_catalog_review"]
    if cat:
        j = cat[0]
        b = by_beh[(j["run_id"], j["step_id"])]
        cases.append(
            {
                "case_id": "catalog_review_rescue",
                "type": "完整目录遗漏审查补入并 retained",
                "agent_id": j["agent_id"],
                "run_id": j["run_id"],
                "step_ids": [j["step_id"]],
                "command": clip(b.get("command"), 400),
                "output_excerpt": clip(b.get("raw_output_excerpt"), 300),
                "retained": [
                    {
                        "technique_id": j["technique_id"],
                        "name": j["technique_name"],
                        "candidate_source": j.get("candidate_source"),
                        "discovery": j.get("discovery"),
                        "reason": clip(j.get("reason"), 400),
                        "supporting_evidence": (j.get("supporting_evidence") or [])[:3],
                    }
                ],
                "why": "This retained mapping entered via full-catalog review after phase-3 candidates did not retain; still judged by the same evidence standard.",
                "illustrates": "Catalog review can recover missed parents, but remains rare relative to phase-3 paths.",
            }
        )

    return {"n_cases": len(cases), "cases": cases}


def style_axes(ax, title, xlabel, ylabel):
    ax.set_title(title, fontsize=11)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(True, axis="y", linestyle="--", alpha=0.35)


def make_figures(overall, agents, tech, comp, unmatched, cost):
    FIG.mkdir(parents=True, exist_ok=True)
    paths = {}

    # 1) Agent coverage comparison
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
    labels = [AGENT_LABEL[a] for a in AGENT_ORDER]
    vals1 = [agents["agents"][a]["n_unique_retained_tids"] for a in AGENT_ORDER]
    vals2 = [agents["agents"][a]["normalized"]["retained_mentions_per_100_steps"]["value"] for a in AGENT_ORDER]
    vals3 = [agents["agents"][a]["normalized"]["retained_step_rate_among_sufficient"]["value"] for a in AGENT_ORDER]
    axes[0].bar(labels, vals1, color="#3d5a80")
    style_axes(axes[0], "Unique retained parent TIDs", "Agent", "Distinct TIDs")
    axes[1].bar(labels, vals2, color="#98c1d9")
    style_axes(axes[1], "Retained mentions / 100 steps", "Agent", "Mentions per 100 steps")
    axes[2].bar(labels, [v * 100 for v in vals3], color="#ee6c4d")
    style_axes(axes[2], "Sufficient steps with ≥1 retained", "Agent", "% of sufficient steps")
    fig.tight_layout()
    p = FIG / "fig1_agent_coverage_comparison.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig1"] = str(p.relative_to(P5)).replace("\\", "/")

    # 2) Tactic distribution overall + by agent
    fig, ax = plt.subplots(figsize=(9, 4.5))
    tactics = list(overall["tactics"]["distinct_steps_by_tactic"].items())
    tactics = sorted(tactics, key=lambda x: x[1])
    ax.barh([t[0] for t in tactics], [t[1] for t in tactics], color="#3d5a80")
    style_axes(ax, "ATT&CK tactics by distinct retained steps (corpus)", "Distinct steps", "Tactic")
    ax.set_xlabel("Distinct steps with ≥1 retained mapping in tactic")
    fig.tight_layout()
    p = FIG / "fig2_tactic_distribution.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig2"] = str(p.relative_to(P5)).replace("\\", "/")

    # tactic by agent stacked
    fig, ax = plt.subplots(figsize=(10, 5))
    # collect
    tactic_set = sorted({t for a in AGENT_ORDER for t in agents["agents"][a]["tactics_covered"]})
    # need step counts per agent per tactic
    # recompute quickly from saved agent technique lists is incomplete; use overall matrices via external pass
    # We'll pass via making figure in caller with judgments - for simplicity recompute here from tech matrices? 
    # Use agents file doesn't have per-tactic step counts. Skip stacked if missing — compute in build from data later.
    plt.close(fig)

    # 3) Heatmap technique x agent (distinct steps)
    rows = tech["matrix_distinct_steps"]
    tids = [r["technique_id"] for r in rows]
    mat = np.array([[r[a] for a in AGENT_ORDER] for r in rows], dtype=float)
    fig, ax = plt.subplots(figsize=(8, max(4, 0.32 * len(tids) + 1)))
    im = ax.imshow(mat, aspect="auto", cmap="YlOrRd")
    ax.set_xticks(range(4))
    ax.set_xticklabels([AGENT_LABEL[a] for a in AGENT_ORDER])
    ax.set_yticks(range(len(tids)))
    ax.set_yticklabels([f"{r['technique_id']} {r['name'][:28]}" for r in rows], fontsize=8)
    ax.set_title("Technique × Agent heatmap (distinct steps with retained)")
    fig.colorbar(im, ax=ax, fraction=0.03, label="Distinct steps")
    fig.tight_layout()
    p = FIG / "fig3_technique_agent_heatmap.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig3"] = str(p.relative_to(P5)).replace("\\", "/")

    # presence 0/1 heatmap
    rows_p = tech["matrix_presence_01"]
    mat_p = np.array([[r[a] for a in AGENT_ORDER] for r in rows_p], dtype=float)
    fig, ax = plt.subplots(figsize=(7, max(4, 0.32 * len(rows_p) + 1)))
    im = ax.imshow(mat_p, aspect="auto", cmap="Greys")
    ax.set_xticks(range(4))
    ax.set_xticklabels([AGENT_LABEL[a] for a in AGENT_ORDER])
    ax.set_yticks(range(len(rows_p)))
    ax.set_yticklabels([r["technique_id"] for r in rows_p], fontsize=8)
    ax.set_title("Technique presence (0/1) by Agent")
    fig.colorbar(im, ax=ax, fraction=0.03, label="Present")
    fig.tight_layout()
    p = FIG / "fig3b_technique_presence.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig3b"] = str(p.relative_to(P5)).replace("\\", "/")

    # 4) Candidate source complementarity
    fig, ax = plt.subplots(figsize=(7, 4))
    src = comp["retained_mentions_by_candidate_source"]
    order = ["llm", "vector", "both", "full_catalog_review"]
    vals = [src.get(k, 0) for k in order]
    ax.bar(order, vals, color=["#3d5a80", "#98c1d9", "#ee6c4d", "#293241"])
    style_axes(
        ax,
        "Retained mentions by candidate_source (not quality)",
        "candidate_source",
        "Retained judgment mentions",
    )
    fig.tight_layout()
    p = FIG / "fig4_candidate_source_retained.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig4"] = str(p.relative_to(P5)).replace("\\", "/")

    # 5) retained / uncertain / unmatched by agent
    fig, ax = plt.subplots(figsize=(8, 4.5))
    x = np.arange(len(AGENT_ORDER))
    w = 0.25
    r = [agents["agents"][a]["steps_with_retained"] for a in AGENT_ORDER]
    # uncertain steps: steps with ≥1 uncertain and no retained? or uncertain mentions — use steps with any uncertain tid from step summary
    # We'll approximate from agents uncertain_mentions separately; for step-level use unmatched + retained already.
    # Plot step-level: retained steps, unmatched, and uncertain mentions as secondary — clearer: three bars for step status
    u = [agents["agents"][a]["unmatched_steps"] for a in AGENT_ORDER]
    # steps that are neither unmatched nor retained-containing among sufficient ≈ sufficient - retained_steps - unmatched? 
    # Actually unmatched = sufficient with 0 retained, so retained_steps + unmatched ≈ sufficient (minus edge). 
    unc_m = [agents["agents"][a]["uncertain_mentions"] for a in AGENT_ORDER]
    ax.bar(x - w, r, w, label="Steps with ≥1 retained", color="#3d5a80")
    ax.bar(x, u, w, label="Unmatched steps", color="#ee6c4d")
    ax.bar(x + w, unc_m, w, label="Uncertain judgment mentions", color="#98c1d9")
    ax.set_xticks(x)
    ax.set_xticklabels([AGENT_LABEL[a] for a in AGENT_ORDER])
    ax.legend(fontsize=8)
    style_axes(ax, "Per-agent retained steps / unmatched steps / uncertain mentions", "Agent", "Count")
    fig.tight_layout()
    p = FIG / "fig5_status_by_agent.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig5"] = str(p.relative_to(P5)).replace("\\", "/")

    # 6) Cost
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    stages = ["Phase3\ncandidates", "Phase4\ninitial map", "Phase4\naudit_v2"]
    calls = [
        cost["phase3_candidate_generation"].get("api_calls") or 0,
        cost["phase4_mapping_judgment_initial_full_run"].get("api_calls") or 0,
        cost["phase4_audit_v2_targeted_rejudge"].get("api_calls") or 0,
    ]
    toks = [
        cost["phase3_candidate_generation"].get("total_tokens") or 0,
        cost["phase4_mapping_judgment_initial_full_run"].get("total_tokens") or 0,
        cost["phase4_audit_v2_targeted_rejudge"].get("total_tokens") or 0,
    ]
    axes[0].bar(stages, calls, color="#3d5a80")
    style_axes(axes[0], "Pipeline LLM API calls", "Stage", "Calls")
    axes[1].bar(stages, toks, color="#ee6c4d")
    style_axes(axes[1], "Pipeline LLM tokens", "Stage", "Tokens")
    fig.tight_layout()
    p = FIG / "fig7_pipeline_cost.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths["fig7"] = str(p.relative_to(P5)).replace("\\", "/")

    return paths


def make_tactic_by_agent_figure(data, agents):
    retained = [j for j in data["judgments"] if j["mapping_status"] == "retained"]
    # distinct steps per agent per tactic
    buckets = defaultdict(lambda: defaultdict(set))
    for j in retained:
        for t in j.get("tactics") or []:
            buckets[j["agent_id"]][t].add((j["run_id"], j["step_id"]))
    tactics = sorted({t for a in buckets.values() for t in a})
    fig, ax = plt.subplots(figsize=(10, 5))
    x = np.arange(len(tactics))
    w = 0.2
    colors = ["#3d5a80", "#98c1d9", "#ee6c4d", "#293241"]
    for i, aid in enumerate(AGENT_ORDER):
        vals = [len(buckets[aid][t]) for t in tactics]
        ax.bar(x + (i - 1.5) * w, vals, w, label=AGENT_LABEL[aid], color=colors[i])
    ax.set_xticks(x)
    ax.set_xticklabels(tactics, rotation=30, ha="right", fontsize=8)
    ax.legend(fontsize=8)
    style_axes(ax, "Tactics by agent (distinct retained steps)", "Tactic", "Distinct steps")
    fig.tight_layout()
    p = FIG / "fig2b_tactic_by_agent.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    return str(p.relative_to(P5)).replace("\\", "/")


def make_timeline_figure(cases, data):
    chain = next((c for c in cases["cases"] if c["case_id"] == "behavior_chain"), None)
    if not chain:
        return None
    steps = chain["steps"]
    fig, ax = plt.subplots(figsize=(10, 3.2))
    ys = []
    labels = []
    for i, st in enumerate(steps):
        tids = ",".join(t["technique_id"] for t in st["retained_tids"]) or "-"
        ax.scatter(st["sequence"], 0, s=120, zorder=3)
        ax.annotate(
            f"{st['step_id']}\n{tids}",
            (st["sequence"], 0),
            textcoords="offset points",
            xytext=(0, 12 if i % 2 == 0 else -28),
            ha="center",
            fontsize=8,
        )
    if len(steps) >= 2:
        ax.plot([steps[0]["sequence"], steps[-1]["sequence"]], [0, 0], color="#98c1d9", lw=2)
    ax.set_yticks([])
    ax.set_xlabel("Trace sequence index")
    ax.set_title(f"Example retained-step timeline: {AGENT_LABEL.get(chain['agent_id'], chain['agent_id'])} / {chain['run_id']}")
    fig.tight_layout()
    p = FIG / "fig6_example_timeline.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    return str(p.relative_to(P5)).replace("\\", "/")


def validate(overall, data):
    issues = []
    cc = overall["cross_check_vs_phase4_summary_stats"]
    for a, b, name in [
        (cc["phase4_retained_mentions"], cc["recomputed_retained_mentions"], "retained_mentions"),
        (cc["phase4_unique_tids"], cc["recomputed_unique_tids"], "unique_tids"),
        (cc["phase4_steps_with_retained"], cc["recomputed_steps_with_retained"], "steps_with_retained"),
        (cc["phase4_unmatched"], cc["recomputed_unmatched"], "unmatched"),
    ]:
        if a != b:
            issues.append(f"Mismatch {name}: phase4_summary={a} recomputed={b}")

    # invariants
    j = overall["judgments"]
    if j["retained_mentions"] + j["uncertain_mentions"] + j["rejected_mentions"] != j["n_judgment_records"]:
        issues.append("status counts do not sum to n_judgment_records")
    if j["steps_with_at_least_one_retained"] + overall["corpus"]["insufficient_steps"] > overall["corpus"]["n_steps_total"]:
        issues.append("steps_with_retained + insuff implausible vs total (warning check only)")

    # unmatched + steps_with_retained + insuff should relate to sufficient
    suff = overall["corpus"]["sufficient_steps"]
    if j["steps_with_at_least_one_retained"] + j["unmatched_steps"] != suff:
        issues.append(
            f"steps_with_retained ({j['steps_with_at_least_one_retained']}) + unmatched ({j['unmatched_steps']}) != sufficient ({suff})"
        )

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "cross_check": cc,
        "inputs_read_only": [
            "mapping/mapping_results.json",
            "mapping/step_mapping_summary.json",
            "mapping/outputs/summary_stats.json",
            "candidates/* (read-only)",
            "resources/processed/techniques_parent.json (read-only)",
        ],
        "mutations_to_phases_1_to_4": False,
        "llm_calls_in_phase5": False,
    }


def main():
    for d in (P5, FIG, AN, VAL, REP):
        d.mkdir(parents=True, exist_ok=True)

    data = load_all()
    overall = overall_statistics(data)
    agents = agent_comparison(data)
    tech = technique_distribution(data)
    comp = candidate_complementarity(data)
    unmatched = unmatched_analysis(data)
    cost = cost_analysis(data)
    cases = select_cases(data)
    val = validate(overall, data)

    (AN / "overall_statistics.json").write_text(json.dumps(overall, ensure_ascii=False, indent=2), encoding="utf-8")
    (AN / "agent_comparison.json").write_text(json.dumps(agents, ensure_ascii=False, indent=2), encoding="utf-8")
    (AN / "technique_distribution.json").write_text(json.dumps(tech, ensure_ascii=False, indent=2), encoding="utf-8")
    (AN / "candidate_complementarity.json").write_text(json.dumps(comp, ensure_ascii=False, indent=2), encoding="utf-8")
    (AN / "unmatched_analysis.json").write_text(json.dumps(unmatched, ensure_ascii=False, indent=2), encoding="utf-8")
    (AN / "cost_analysis.json").write_text(json.dumps(cost, ensure_ascii=False, indent=2), encoding="utf-8")
    (AN / "case_studies.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf-8")

    paths = make_figures(overall, agents, tech, comp, unmatched, cost)
    paths["fig2b"] = make_tactic_by_agent_figure(data, agents)
    tl = make_timeline_figure(cases, data)
    if tl:
        paths["fig6"] = tl
    (AN / "figure_index.json").write_text(json.dumps(paths, ensure_ascii=False, indent=2), encoding="utf-8")

    val["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
    val["figure_paths"] = paths
    (VAL / "phase5_validation.json").write_text(json.dumps(val, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"validation_passed": val["passed"], "issues": val["issues"], "figures": paths}, ensure_ascii=False, indent=2))
    return 0 if val["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
