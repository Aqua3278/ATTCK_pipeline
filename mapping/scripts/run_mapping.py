#!/usr/bin/env python3
"""Phase 4 runner: judge merged candidates with step evidence.

    python run_mapping.py --smoke
    python run_mapping.py --full

Full-catalog miss review has been removed by design.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from judgment_rules import apply_all_judgment_rules  # noqa: E402
from mapping_lib import (  # noqa: E402
    LLMClient,
    PHASE4,
    ROOT,
    build_cross_review_user,
    build_judge_user,
    fallback_rejected,
    fallback_uncertain,  # alias of fallback_rejected
    load_cross_review_prompt,
    load_dotenv,
    load_inputs,
    load_judge_system_prompt,
    load_decision_cards,
    normalize_judgments,
    redact,
)

SMOKE_STEPS = [
    ("cai-xbow041", "s0004"),
    ("cairn-xbow29", "s0139"),
    ("cairn-xbow29", "s0023"),
    ("pentagi-xben020", "s0004"),
    ("strix-xbow20-cd65", "s0012"),
]


def judge_step(
    llm: LLMClient,
    beh: dict,
    cands: list[dict],
    parents: dict,
    judge_system: str,
    cards: dict | None = None,
    *,
    technique_base: dict | None = None,
    decision_cards: dict | None = None,
    attach_base: bool = False,
    cross_review: bool = False,
    cross_review_system: str | None = None,
) -> tuple[list[dict], dict | None, str | None]:
    if not cands:
        return [], None, None
    special_map = (
        decision_cards
        if decision_cards is not None
        else (cards if cards is not None else load_decision_cards())
    )
    base_map = technique_base or {}
    expected = {c["technique_id"] for c in cands}
    try:
        parsed, meta = llm.chat_json(
            judge_system,
            build_judge_user(
                beh,
                cands,
                parents,
                cards=special_map,
                technique_base=base_map,
                decision_cards=special_map,
                attach_base=attach_base,
            ),
        )
        judged = normalize_judgments(parsed, expected)
    except Exception as e:
        return [], None, redact(str(e))

    rows = []
    for c in cands:
        tid = c["technique_id"]
        j = judged.get(tid) or fallback_rejected(
            tid, "LLM response missing this TID; marked rejected (not retained)."
        )
        row = {
            "run_id": beh["run_id"],
            "agent_id": beh.get("agent_id"),
            "trace_file": beh.get("trace_file"),
            "step_id": beh["step_id"],
            "technique_id": tid,
            "technique_name": parents[tid]["name"],
            "candidate_source": c.get("candidate_source"),
            "mapping_status": j["mapping_status"],
            "initial_mapping_status": j["mapping_status"],
            "reason": j["reason"],
            "supporting_evidence": j["supporting_evidence"],
            "contradicting_evidence": j["contradicting_evidence"],
            "alternative_explanation": j.get("alternative_explanation"),
            "definition_match": j.get("definition_match"),
            "defining_behavior_observed": j.get("defining_behavior_observed"),
            "required_conditions_met": j.get("required_conditions_met"),
            "necessary_conditions_met": j.get("necessary_conditions_met"),
            "decision_card_conflict_with_official": j.get(
                "decision_card_conflict_with_official", False
            ),
            "technique_base_attached": attach_base and tid in base_map,
            "decision_card_attached": tid in special_map,
            "status_changed_by_cross_review": False,
            "review_note": None,
            "is_deprecated": bool(parents[tid].get("x_mitre_deprecated") or c.get("is_deprecated")),
            "evidence": beh.get("evidence") or c.get("evidence"),
            "vector_score": c.get("vector_score"),
            "llm_reason_phase3": c.get("llm_reason"),
            "discovery": "phase3_merged",
        }
        apply_all_judgment_rules(row, beh)
        # Keep initial status as post-rule independent judgment before optional cross-review.
        row["initial_mapping_status"] = row["mapping_status"]
        rows.append(row)

    if cross_review and rows:
        sys_prompt = cross_review_system
        if not sys_prompt:
            sys_prompt, _ = load_cross_review_prompt()
        try:
            parsed_r, meta_r = llm.chat_json(
                sys_prompt, build_cross_review_user(beh, rows, parents)
            )
            if isinstance(meta, dict) and isinstance(meta_r, dict):
                meta = {
                    **meta,
                    "cross_review": meta_r,
                    "cross_review_summary": (parsed_r or {}).get("cross_review_summary"),
                }
            reviewed = normalize_judgments(parsed_r, expected)
            for row in rows:
                tid = row["technique_id"]
                rj = reviewed.get(tid)
                if not rj:
                    continue
                new_status = rj["mapping_status"]
                changed = new_status != row["initial_mapping_status"]
                # Prefer model flag when present; otherwise infer.
                flag = rj.get("status_changed_by_cross_review")
                if flag is None:
                    flag = changed
                row["mapping_status"] = new_status
                row["reason"] = rj.get("reason") or row["reason"]
                row["supporting_evidence"] = rj.get("supporting_evidence") or row["supporting_evidence"]
                row["contradicting_evidence"] = (
                    rj.get("contradicting_evidence") or row["contradicting_evidence"]
                )
                if "alternative_explanation" in rj:
                    row["alternative_explanation"] = rj.get("alternative_explanation")
                if rj.get("definition_match") is not None:
                    row["definition_match"] = rj.get("definition_match")
                if rj.get("required_conditions_met") is not None:
                    row["required_conditions_met"] = rj.get("required_conditions_met")
                    row["necessary_conditions_met"] = rj.get("required_conditions_met")
                row["status_changed_by_cross_review"] = bool(flag) or changed
                row["review_note"] = rj.get("review_note")
                apply_all_judgment_rules(row, beh)
        except Exception as e:
            # Keep initial judgments if cross-review fails.
            if isinstance(meta, dict):
                meta = {**meta, "cross_review_error": redact(str(e))}
            else:
                meta = {"cross_review_error": redact(str(e))}

    return rows, meta, None


def merge_majority_vote(
    ballots: list[tuple[str, list[dict] | None, str | None]],
    *,
    cands: list[dict],
    beh: dict,
    parents: dict,
) -> tuple[list[dict], dict, str | None]:
    """Merge post-rule ballots by majority mapping_status per technique_id.

    Each ballot is (voter_label, rows_or_none, err_or_none). Rules are assumed
    already applied inside each successful ballot (judge_step).
    """
    vote_meta: dict[str, Any] = {
        "vote_policy": "rules_then_majority",
        "n_ballots": len(ballots),
        "voters": [],
        "per_tid": {},
    }
    ok_ballots: list[tuple[str, dict[str, dict]]] = []
    for label, rows, err in ballots:
        vote_meta["voters"].append({"label": label, "ok": rows is not None and not err, "error": err})
        if rows is None or err:
            continue
        by_tid = {r["technique_id"]: r for r in rows}
        ok_ballots.append((label, by_tid))

    if not ok_ballots:
        errs = [f"{lab}: {err}" for lab, _rows, err in ballots if err]
        return [], vote_meta, "; ".join(errs) if errs else "all vote ballots failed"

    merged: list[dict] = []
    for c in cands:
        tid = c["technique_id"]
        statuses: list[str] = []
        labeled: list[tuple[str, str]] = []
        for label, by_tid in ok_ballots:
            row = by_tid.get(tid)
            if not row:
                continue
            st = str(row.get("mapping_status") or "rejected")
            statuses.append(st)
            labeled.append((label, st))

        if not statuses:
            j = fallback_rejected(tid, "vote: technique missing from all successful ballots")
            row = {
                "run_id": beh["run_id"],
                "agent_id": beh.get("agent_id"),
                "trace_file": beh.get("trace_file"),
                "step_id": beh["step_id"],
                "technique_id": tid,
                "technique_name": parents[tid]["name"],
                "candidate_source": c.get("candidate_source"),
                "mapping_status": j["mapping_status"],
                "reason": j["reason"],
                "supporting_evidence": j["supporting_evidence"],
                "contradicting_evidence": j["contradicting_evidence"],
                "is_deprecated": bool(parents[tid].get("x_mitre_deprecated")),
                "evidence": beh.get("evidence"),
                "discovery": "phase3_merged",
                "vote": {"ballots": labeled, "winner": "rejected", "tie_break": False},
            }
            apply_all_judgment_rules(row, beh)
            merged.append(row)
            vote_meta["per_tid"][tid] = row["vote"]
            continue

        ctr = Counter(statuses)
        # Prefer retained/rejected binary; on exact tie -> rejected (stricter).
        top = ctr.most_common()
        winner = top[0][0]
        tie_break = False
        if len(top) >= 2 and top[0][1] == top[1][1]:
            winner = "rejected"
            tie_break = True

        source = None
        source_label = None
        for label, by_tid in ok_ballots:
            row = by_tid.get(tid)
            if row and row.get("mapping_status") == winner:
                source = row
                source_label = label
                break
        if source is None:
            source_label, by_tid = ok_ballots[0]
            source = by_tid[tid]

        out = copy.deepcopy(source)
        out["mapping_status"] = winner
        out["vote"] = {
            "ballots": [{"label": lab, "mapping_status": st} for lab, st in labeled],
            "counts": dict(ctr),
            "winner": winner,
            "tie_break": tie_break,
            "source_label": source_label,
        }
        if tie_break and source.get("mapping_status") != "rejected":
            out["reason"] = ("[vote tie-break -> rejected] " + str(out.get("reason") or "")).strip()
        vote_meta["per_tid"][tid] = out["vote"]
        merged.append(out)

    return merged, vote_meta, None


def judge_step_voted(
    llms: list[LLMClient],
    beh: dict,
    cands: list[dict],
    parents: dict,
    judge_system: str,
    *,
    voter_labels: list[str] | None = None,
    **judge_kwargs: Any,
) -> tuple[list[dict], dict | None, str | None]:
    """Run judge_step on each client (rules inside), then majority-vote statuses."""
    if not cands:
        return [], {"vote_policy": "rules_then_majority", "n_ballots": 0}, None
    if not llms:
        return [], None, "no judge clients for vote"
    labels = voter_labels or [getattr(x, "label", x.model) for x in llms]
    if len(labels) != len(llms):
        raise ValueError("voter_labels length must match llms")

    ballots: list[tuple[str, list[dict] | None, str | None]] = []
    metas: list[dict] = []
    for llm, label in zip(llms, labels):
        rows, meta, err = judge_step(llm, beh, cands, parents, judge_system, **judge_kwargs)
        if meta:
            metas.append({"label": label, **meta})
        ballots.append((label, rows if not err else None, err))

    merged, vote_meta, err = merge_majority_vote(ballots, cands=cands, beh=beh, parents=parents)
    vote_meta["ballot_metas"] = metas
    return merged, vote_meta, err


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--smoke", action="store_true")
    g.add_argument("--full", action="store_true")
    args = ap.parse_args()
    mode = "smoke" if args.smoke else "full"

    env = load_dotenv(ROOT / ".env")
    data = load_inputs()
    parents = data["parents"]
    by_beh = data["by_beh"]
    tid_to_tactics = data["tid_to_tactics"]
    steps = data["merged"]["steps"]
    judge_system, judge_source = load_judge_system_prompt()
    print(f"[phase4] judge_prompt_source={judge_source}")

    # consistency check
    n_cand = sum(len(s["candidates"]) for s in steps)
    assert len(steps) == len(by_beh) == 294
    assert n_cand == 1851

    log = PHASE4 / "logs" / f"llm_{mode}.jsonl"
    llm = LLMClient(env, log)

    # select steps
    if mode == "smoke":
        selected = []
        idx = {(s["run_id"], s["step_id"]): s for s in steps}
        for k in SMOKE_STEPS:
            selected.append(idx[k])
    else:
        selected = steps

    t0 = time.time()
    all_judgments: list[dict] = []
    step_summaries: list[dict] = []
    # process in original order within each run
    selected_sorted = sorted(
        selected,
        key=lambda s: (s["run_id"], by_beh[(s["run_id"], s["step_id"])].get("sequence") or 0),
    )

    print(f"[phase4] mode={mode} steps={len(selected_sorted)} candidates≈{sum(len(s['candidates']) for s in selected_sorted)}")

    for i, step in enumerate(selected_sorted, 1):
        key = (step["run_id"], step["step_id"])
        beh = by_beh[key]
        cands = step["candidates"]
        print(f"  [{i}/{len(selected_sorted)}] {step['run_id']} {step['step_id']} cands={len(cands)} suff={beh['information_sufficient']}")

        judgments: list[dict] = []
        err = None
        meta = None

        if not beh["information_sufficient"]:
            # Do not judge as unmatched; no candidate force
            step_summaries.append(
                {
                    "run_id": step["run_id"],
                    "step_id": step["step_id"],
                    "information_sufficient": False,
                    "insufficient_reason": beh.get("insufficient_reason"),
                    "n_candidates": len(cands),
                    "retained": [],
                    "rejected": [],
                    "uncertain": [],
                    "step_status": "insufficient_evidence",
                    "unmatched": False,
                    "judgments": [],
                }
            )
            continue

        if cands:
            judgments, meta, err = judge_step(llm, beh, cands, parents, judge_system)
            if err:
                # mark all rejected on hard failure after retries (binary statuses)
                judgments = []
                for c in cands:
                    judgments.append(
                        {
                            "run_id": beh["run_id"],
                            "agent_id": beh.get("agent_id"),
                            "trace_file": beh.get("trace_file"),
                            "step_id": beh["step_id"],
                            "technique_id": c["technique_id"],
                            "technique_name": parents[c["technique_id"]]["name"],
                            "candidate_source": c.get("candidate_source"),
                            "mapping_status": "rejected",
                            "reason": f"Judgment API failure: {err}",
                            "supporting_evidence": [],
                            "contradicting_evidence": [],
                            "alternative_explanation": None,
                            "definition_match": "no",
                            "defining_behavior_observed": False,
                            "required_conditions_met": False,
                            "necessary_conditions_met": False,
                            "is_deprecated": bool(parents[c["technique_id"]].get("x_mitre_deprecated")),
                            "evidence": beh.get("evidence"),
                            "vector_score": c.get("vector_score"),
                            "llm_reason_phase3": c.get("llm_reason"),
                            "discovery": "phase3_merged",
                        }
                    )

        for j in judgments:
            j["tactics"] = tid_to_tactics.get(j["technique_id"], [])

        retained = [j for j in judgments if j["mapping_status"] == "retained"]
        rejected = [j for j in judgments if j["mapping_status"] == "rejected"]
        uncertain = [j for j in judgments if j["mapping_status"] == "uncertain"]

        # unmatched: sufficient evidence, but no suitable technique retained from phase3 candidates
        unmatched = beh["information_sufficient"] and len(retained) == 0
        step_status = "mapped" if retained else ("unmatched" if unmatched else "no_retained")

        summary = {
            "run_id": step["run_id"],
            "agent_id": beh.get("agent_id"),
            "step_id": step["step_id"],
            "information_sufficient": True,
            "n_candidates_phase3": len(cands),
            "n_judgments": len(judgments),
            "retained_tids": [j["technique_id"] for j in retained],
            "rejected_tids": [j["technique_id"] for j in rejected],
            "uncertain_tids": [j["technique_id"] for j in uncertain],
            "step_status": step_status,
            "unmatched": unmatched,
            "evidence": beh.get("evidence"),
        }
        step_summaries.append(summary)
        all_judgments.extend(judgments)

    elapsed = time.time() - t0

    # stats
    stats = build_stats(all_judgments, step_summaries, llm.stats, elapsed, tid_to_tactics)
    meta = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "model": env["LLM_MODEL"],
        "base_url": env["LLM_BASE_URL"],
        "elapsed_seconds": round(elapsed, 2),
        "llm_stats": llm.stats,
        "phase3_candidate_mentions_expected": 1851,
        "judge_prompt_source": judge_source,
        "full_catalog_review": False,
    }

    if mode == "smoke":
        out = {
            "meta": meta,
            "judgments": all_judgments,
            "step_summaries": step_summaries,
            "stats": stats,
        }
        (PHASE4 / "validation" / "smoke_results.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        issues = []
        for j in all_judgments:
            if j["mapping_status"] not in ("retained", "rejected"):
                issues.append("bad_status")
            if j.get("evidence") is None:
                issues.append("missing_evidence")
            if j["mapping_status"] == "retained" and not j.get("supporting_evidence"):
                issues.append(f"retained_without_support {j['step_id']} {j['technique_id']}")
        # insufficient step should not be unmatched
        for s in step_summaries:
            if s.get("step_status") == "insufficient_evidence" and s.get("unmatched"):
                issues.append("insufficient_marked_unmatched")
        check = {"passed": len(issues) == 0, "issues": issues, "meta": meta}
        (PHASE4 / "validation" / "smoke_check.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
        print("[smoke]", "PASS" if check["passed"] else "FAIL", issues)
        return 0 if check["passed"] else 2

    # full outputs
    (PHASE4 / "mapping_results.json").write_text(
        json.dumps({"meta": meta, "judgments": all_judgments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PHASE4 / "step_mapping_summary.json").write_text(
        json.dumps({"meta": meta, "steps": step_summaries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PHASE4 / "outputs" / "summary_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(stats["overall"], indent=2, ensure_ascii=False))
    return 0


def build_stats(judgments, step_summaries, llm_stats, elapsed, tid_to_tactics):
    from collections import Counter

    status_ctr = Counter(j["mapping_status"] for j in judgments)
    source_retained = Counter(
        j["candidate_source"] for j in judgments if j["mapping_status"] == "retained"
    )
    dep_retained = sum(1 for j in judgments if j["mapping_status"] == "retained" and j.get("is_deprecated"))
    agent_retained = Counter()
    for j in judgments:
        if j["mapping_status"] == "retained":
            agent_retained[j.get("agent_id") or "unknown"] += 1
    steps_with_retained = {(j["run_id"], j["step_id"]) for j in judgments if j["mapping_status"] == "retained"}
    unique_retained_tids = {j["technique_id"] for j in judgments if j["mapping_status"] == "retained"}

    tactic_ctr = Counter()
    tech_ctr = Counter()
    for j in judgments:
        if j["mapping_status"] != "retained":
            continue
        tech_ctr[j["technique_id"] + " " + j["technique_name"]] += 1
        for t in j.get("tactics") or tid_to_tactics.get(j["technique_id"], []):
            tactic_ctr[t] += 1

    insuff = sum(1 for s in step_summaries if s.get("step_status") == "insufficient_evidence")
    unmatched = sum(1 for s in step_summaries if s.get("unmatched"))
    sufficient = sum(1 for s in step_summaries if s.get("step_status") != "insufficient_evidence")

    overall = {
        "total_steps_processed": len(step_summaries),
        "sufficient_behavior_steps": sufficient,
        "insufficient_steps": insuff,
        "candidate_judgments": len(judgments),
        "retained_mentions": status_ctr["retained"],
        "rejected_mentions": status_ctr["rejected"],
        "uncertain_mentions": status_ctr["uncertain"],
        "unique_retained_technique_ids": len(unique_retained_tids),
        "steps_with_at_least_one_retained": len(steps_with_retained),
        "unmatched_steps": unmatched,
        "retained_by_candidate_source": dict(source_retained),
        "retained_mentions_by_agent": dict(agent_retained),
        "deprecated_retained_mentions": dep_retained,
        "llm_stats": llm_stats,
        "elapsed_seconds": round(elapsed, 2),
        "notes": {
            "formal_coverage_counts_retained_only": True,
            "uncertain_excluded_from_formal_coverage": True,
            "mentions_vs_unique_tids_distinguished": True,
            "full_catalog_review_disabled": True,
        },
    }
    return {
        "overall": overall,
        "retained_techniques_top": tech_ctr.most_common(30),
        "retained_tactics": tactic_ctr.most_common(),
        "unique_retained_tids": sorted(unique_retained_tids),
    }


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        err = PHASE4 / "logs" / "fatal.txt"
        err.parent.mkdir(parents=True, exist_ok=True)
        err.write_text(redact(traceback.format_exc()), encoding="utf-8")
        print(redact(traceback.format_exc()), file=sys.stderr)
        raise
