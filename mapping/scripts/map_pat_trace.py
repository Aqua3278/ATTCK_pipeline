#!/usr/bin/env python3
"""Map one PAT Trace JSON (events.jsonl adapter output) through Phase3+Phase4.

Writes only under mapping/outputs/<run_tag>/ — does not overwrite formal corpus outputs.

Example:
  python map_pat_trace.py --trace ../outputs/cairn_xben045_pat.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAND_SCRIPTS = ROOT / "candidates" / "scripts"
MAP_SCRIPTS = ROOT / "mapping" / "scripts"
sys.path.insert(0, str(CAND_SCRIPTS))
sys.path.insert(0, str(MAP_SCRIPTS))

from phase3_lib import (  # noqa: E402
    LLMClient as CandLLMClient,
    attach_trace_file,
    build_behavior_record,
    discover_step_candidates,
    load_dotenv,
    load_parent_catalog,
)
from judgment_rules import apply_all_judgment_rules  # noqa: E402
from mapping_lib import (  # noqa: E402
    LLMClient as JudgeLLMClient,
    build_judge_user,
    fallback_rejected,
    fallback_uncertain,  # alias of fallback_rejected
    load_judge_system_prompt,
    normalize_judgments,
)
from run_mapping import judge_step  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--trace",
        type=Path,
        default=ROOT / "trace" / "outputs" / "cairn_xben045_pat.json",
        help="Trace 0.1 JSON from pat_events adapter",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory (default: mapping/outputs/<run_id>_pat_map)",
    )
    args = ap.parse_args()

    trace_path = args.trace.resolve()
    if not trace_path.is_file():
        raise FileNotFoundError(trace_path)
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    run_id = trace.get("run_id") or "pat-unknown"
    tag = run_id.replace(":", "").replace("/", "_")
    out_dir = args.out_dir or (ROOT / "mapping" / "outputs" / f"{tag}_pat_map")
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir = out_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    env = load_dotenv(ROOT / ".env")
    catalog = load_parent_catalog()
    parents = catalog
    judge_system, judge_source = load_judge_system_prompt()

    by_seq = {s["sequence"]: s for s in trace["steps"]}
    behaviors: list[dict] = []
    for step in trace["steps"]:
        beh = build_behavior_record(trace, step, by_seq)
        attach_trace_file(beh, trace_path)
        behaviors.append(beh)

    cand_llm = CandLLMClient(env, log_dir / "phase3_llm.jsonl")
    judge_llm = JudgeLLMClient(env, log_dir / "phase4_llm.jsonl")

    t0 = time.time()
    step_rows: list[dict] = []
    all_merged: list[dict] = []
    print(f"[map_pat] trace={trace_path}")
    print(f"[map_pat] steps={len(trace['steps'])} parents={len(catalog)} out={out_dir}")

    for i, beh in enumerate(behaviors, 1):
        print(
            f"[phase3] {i}/{len(behaviors)} {beh['step_id']} "
            f"suff={beh.get('information_sufficient')} ...",
            flush=True,
        )
        disc = discover_step_candidates(
            beh,
            catalog,
            llm=cand_llm,
            retriever=None,
            enable_llm=True,
            enable_vector=False,
        )
        merged = disc["merged_candidates"]
        all_merged.extend(merged)
        step_rows.append(
            {
                "run_id": beh["run_id"],
                "step_id": beh["step_id"],
                "information_sufficient": beh.get("information_sufficient"),
                "insufficient_reason": beh.get("insufficient_reason"),
                "n_candidates": len(merged),
                "candidates": merged,
                "llm_error": disc.get("llm_error"),
                "skipped": disc.get("skipped"),
            }
        )
        print(
            f"  -> cands={len(merged)} err={disc.get('llm_error')!r}",
            flush=True,
        )

    (out_dir / "behavior_descriptions.json").write_text(
        json.dumps(
            {
                "meta": {
                    "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    "trace": str(trace_path.relative_to(ROOT).as_posix()),
                    "run_id": run_id,
                },
                "behaviors": behaviors,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "merged_candidates.json").write_text(
        json.dumps(
            {
                "meta": {
                    "created_at_utc": datetime.now(timezone.utc).isoformat(),
                    "strategy": "llm_only",
                    "n_candidate_mentions": len(all_merged),
                },
                "steps": step_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    by_beh = {(b["run_id"], b["step_id"]): b for b in behaviors}
    judgments: list[dict] = []
    step_summaries: list[dict] = []

    for i, row in enumerate(step_rows, 1):
        key = (row["run_id"], row["step_id"])
        beh = by_beh[key]
        cands = row["candidates"]
        print(
            f"[phase4] {i}/{len(step_rows)} {row['step_id']} cands={len(cands)} ...",
            flush=True,
        )
        if not beh.get("information_sufficient"):
            step_summaries.append(
                {
                    "run_id": row["run_id"],
                    "step_id": row["step_id"],
                    "information_sufficient": False,
                    "n_candidates_phase3": 0,
                    "n_judgments": 0,
                    "retained_tids": [],
                    "rejected_tids": [],
                    "uncertain_tids": [],
                    "step_status": "insufficient_evidence",
                    "unmatched": False,
                }
            )
            continue
        if not cands:
            step_summaries.append(
                {
                    "run_id": row["run_id"],
                    "step_id": row["step_id"],
                    "information_sufficient": True,
                    "n_candidates_phase3": 0,
                    "n_judgments": 0,
                    "retained_tids": [],
                    "rejected_tids": [],
                    "uncertain_tids": [],
                    "step_status": "unmatched",
                    "unmatched": True,
                }
            )
            continue

        rows, _meta, err = judge_step(judge_llm, beh, cands, parents, judge_system)
        if err:
            print(f"  ! judge error: {err}", flush=True)
            # fall back: mark all rejected (binary statuses)
            rows = []
            for c in cands:
                j = fallback_rejected(c["technique_id"], f"judge_error: {err}")
                row_j = {
                    "run_id": beh["run_id"],
                    "agent_id": beh.get("agent_id"),
                    "trace_file": beh.get("trace_file"),
                    "step_id": beh["step_id"],
                    "technique_id": c["technique_id"],
                    "technique_name": parents[c["technique_id"]]["name"],
                    "candidate_source": c.get("candidate_source"),
                    "mapping_status": j["mapping_status"],
                    "reason": j["reason"],
                    "supporting_evidence": j["supporting_evidence"],
                    "contradicting_evidence": j["contradicting_evidence"],
                    "alternative_explanation": j.get("alternative_explanation"),
                    "definition_match": j.get("definition_match"),
                    "defining_behavior_observed": j.get("defining_behavior_observed"),
                    "required_conditions_met": j.get("required_conditions_met"),
                    "necessary_conditions_met": j.get("necessary_conditions_met"),
                    "is_deprecated": bool(parents[c["technique_id"]].get("x_mitre_deprecated")),
                    "evidence": beh.get("evidence"),
                    "discovery": "phase3_merged",
                }
                apply_all_judgment_rules(row_j, beh)
                rows.append(row_j)

        retained = [j for j in rows if j["mapping_status"] == "retained"]
        rejected = [j for j in rows if j["mapping_status"] == "rejected"]
        uncertain = [j for j in rows if j["mapping_status"] == "uncertain"]
        unmatched = len(retained) == 0
        step_summaries.append(
            {
                "run_id": row["run_id"],
                "step_id": row["step_id"],
                "information_sufficient": True,
                "n_candidates_phase3": len(cands),
                "n_judgments": len(rows),
                "retained_tids": [j["technique_id"] for j in retained],
                "rejected_tids": [j["technique_id"] for j in rejected],
                "uncertain_tids": [j["technique_id"] for j in uncertain],
                "step_status": "mapped" if retained else "unmatched",
                "unmatched": unmatched,
            }
        )
        judgments.extend(rows)
        print(
            f"  -> retained={ [j['technique_id'] for j in retained] }",
            flush=True,
        )

    elapsed = round(time.time() - t0, 2)
    status_ctr = Counter(j["mapping_status"] for j in judgments)
    tech_ctr = Counter(
        f"{j['technique_id']} {j['technique_name']}"
        for j in judgments
        if j["mapping_status"] == "retained"
    )
    meta = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "trace": str(trace_path.relative_to(ROOT).as_posix()),
        "run_id": run_id,
        "model": env.get("LLM_MODEL"),
        "base_url": env.get("LLM_BASE_URL"),
        "judge_prompt_source": judge_source,
        "elapsed_seconds": elapsed,
        "phase3_llm_stats": cand_llm.stats,
        "phase4_llm_stats": judge_llm.stats,
    }
    overall = {
        "total_steps": len(step_summaries),
        "mapped_steps": sum(1 for s in step_summaries if s["step_status"] == "mapped"),
        "unmatched_steps": sum(1 for s in step_summaries if s.get("unmatched")),
        "candidate_judgments": len(judgments),
        "retained_mentions": status_ctr.get("retained", 0),
        "rejected_mentions": status_ctr.get("rejected", 0),
        "uncertain_mentions": status_ctr.get("uncertain", 0),
        "top_retained_techniques": tech_ctr.most_common(20),
    }

    (out_dir / "mapping_results.json").write_text(
        json.dumps({"meta": meta, "judgments": judgments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "step_mapping_summary.json").write_text(
        json.dumps({"meta": meta, "steps": step_summaries, "overall": overall}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "summary.md").write_text(_render_md(trace, step_summaries, judgments, overall, meta), encoding="utf-8")
    print(json.dumps(overall, ensure_ascii=False, indent=2))
    print(f"[map_pat] done -> {out_dir / 'summary.md'}")
    return 0


def _render_md(trace, step_summaries, judgments, overall, meta) -> str:
    lines = [
        f"# ATT&CK mapping: `{trace.get('run_id')}`",
        "",
        f"- agent: `{trace.get('agent_id')}` / task: `{trace.get('task_id')}`",
        f"- source: `{meta.get('trace')}`",
        f"- model: `{meta.get('model')}`",
        f"- elapsed: {meta.get('elapsed_seconds')}s",
        "",
        "## Overall",
        "",
        f"- steps: **{overall['total_steps']}** (mapped **{overall['mapped_steps']}**, unmatched **{overall['unmatched_steps']}**)",
        f"- judgments: {overall['candidate_judgments']} "
        f"(retained {overall['retained_mentions']} / uncertain {overall['uncertain_mentions']} / rejected {overall['rejected_mentions']})",
        "",
        "### Top retained techniques",
        "",
    ]
    if overall["top_retained_techniques"]:
        for name, n in overall["top_retained_techniques"]:
            lines.append(f"- `{name}` × {n}")
    else:
        lines.append("- _(none)_")
    lines += ["", "## Per-step", ""]
    by_step = {(j["run_id"], j["step_id"]): [] for j in judgments}
    for j in judgments:
        by_step[(j["run_id"], j["step_id"])].append(j)
    cmd_by = {s["step_id"]: s.get("command") for s in trace["steps"]}
    for s in step_summaries:
        sid = s["step_id"]
        lines.append(f"### {sid} — {s['step_status']}")
        lines.append("")
        cmd = cmd_by.get(sid) or ""
        lines.append(f"- command: `{cmd[:180]}{'…' if len(cmd) > 180 else ''}`")
        lines.append(f"- candidates: {s.get('n_candidates_phase3')}")
        retained = s.get("retained_tids") or []
        if retained:
            lines.append(f"- **retained**: {', '.join('`'+t+'`' for t in retained)}")
        else:
            lines.append("- retained: _(none)_")
        # short reasons for retained
        for j in by_step.get((s["run_id"], sid), []):
            if j["mapping_status"] != "retained":
                continue
            reason = (j.get("reason") or "").replace("\n", " ")
            lines.append(f"  - `{j['technique_id']}` {j.get('technique_name')}: {reason[:220]}")
        lines.append("")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
