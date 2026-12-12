#!/usr/bin/env python3
"""Map one PAT Trace JSON (events.jsonl adapter output) through Phase3+Phase4.

Writes only under mapping/outputs/<run_tag>/ — does not overwrite formal corpus outputs.

Per-step checkpoints land under:
  <out-dir>/checkpoints/phase3/<step_id>.json
  <out-dir>/checkpoints/phase4/<step_id>.json

Resume after interrupt / quota exhaustion:
  python map_pat_trace.py --trace ... --workers 8 --resume

Example:
  python map_pat_trace.py --trace ../outputs/cairn_xben045_pat.json --workers 8
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
    fallback_rejected,
    fallback_uncertain,  # alias of fallback_rejected  # noqa: F401
    load_judge_system_prompt,
)
from run_mapping import judge_step, judge_step_voted  # noqa: E402


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_json(path: Path) -> Any | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _ckpt_path(out_dir: Path, phase: str, step_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in step_id)
    return out_dir / "checkpoints" / phase / f"{safe}.json"


def _phase4_ckpt_usable(cached: dict | None, vote_mode: str = "off") -> bool:
    """True only for complete Phase4 results (not LLM/billing fallbacks)."""
    if not isinstance(cached, dict):
        return False
    if "summary" not in cached or "judgments" not in cached:
        return False
    if cached.get("vote_mode", "off") != vote_mode:
        return False
    for j in cached.get("judgments") or []:
        reason = str(j.get("reason") or "")
        if reason.startswith("judge_error"):
            return False
    return True


def _build_phase4_clients(
    env: dict[str, str],
    log_dir: Path,
    vote_mode: str,
    vote_temp: float,
) -> tuple[list[JudgeLLMClient], list[str]]:
    """Build Phase4 judge client(s). multi uses DeepSeek + GLM + Hiyo."""
    primary = JudgeLLMClient(
        env,
        log_dir / "phase4_llm.jsonl",
        temperature=vote_temp if vote_mode == "self" else 0.0,
        label=f"primary:{env.get('LLM_MODEL', 'unknown')}",
    )
    if vote_mode == "off":
        return [primary], [primary.label]
    if vote_mode == "self":
        # Same credentials/model, three independent calls (temperature > 0).
        clients = [
            JudgeLLMClient(
                env,
                log_dir / "phase4_llm.jsonl",
                temperature=vote_temp,
                label=f"self#{i}:{env.get('LLM_MODEL', 'unknown')}",
            )
            for i in range(1, 4)
        ]
        return clients, [c.label for c in clients]

    # multi: three different models
    glm_key = (env.get("GLM_API_KEY") or "").strip()
    hiyo_key = (env.get("HIYO_API_KEY") or "").strip()
    if not glm_key:
        raise RuntimeError("multi vote requires GLM_API_KEY in .env (Zhipu official)")
    if not hiyo_key:
        raise RuntimeError("multi vote requires HIYO_API_KEY in .env (https://api.hiyo.top)")

    glm = JudgeLLMClient(
        env,
        log_dir / "phase4_llm_glm.jsonl",
        base_url=(env.get("GLM_BASE_URL") or "https://open.bigmodel.cn/api/paas/v4").rstrip("/"),
        model=(env.get("GLM_MODEL") or "glm-4-flash-250414"),
        api_key=glm_key,
        temperature=0.0,
        label=f"glm:{(env.get('GLM_MODEL') or 'glm-4-flash-250414')}",
    )
    hiyo = JudgeLLMClient(
        env,
        log_dir / "phase4_llm_hiyo.jsonl",
        base_url=(env.get("HIYO_BASE_URL") or "https://api.hiyo.top/v1").rstrip("/"),
        model=(env.get("HIYO_MODEL") or "gpt-6.1-terra"),
        api_key=hiyo_key,
        temperature=0.0,
        label=f"hiyo:{(env.get('HIYO_MODEL') or 'gpt-6.1-terra')}",
    )
    # primary deepseek at temperature 0 for multi
    primary0 = JudgeLLMClient(
        env,
        log_dir / "phase4_llm.jsonl",
        temperature=0.0,
        label=f"deepseek:{env.get('LLM_MODEL', 'unknown')}",
    )
    clients = [primary0, glm, hiyo]
    return clients, [c.label for c in clients]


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
    ap.add_argument(
        "--workers",
        type=int,
        default=8,
        help="Parallel steps per phase (default: 8; use 1 to reproduce the old serial run)",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Skip steps that already have checkpoints under <out-dir>/checkpoints/",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="Ignore existing checkpoints and re-run all steps (still writes new checkpoints)",
    )
    ap.add_argument(
        "--vote",
        choices=["off", "self", "multi"],
        default="off",
        help="Phase4 voting: off=single; self=same model x3 majority; multi=3 models majority",
    )
    ap.add_argument(
        "--vote-temp",
        type=float,
        default=0.5,
        help="Temperature for --vote self (default 0.5; multi/off use 0)",
    )
    args = ap.parse_args()
    workers = max(1, int(args.workers))
    resume = bool(args.resume) and not bool(args.force)
    vote_mode = str(args.vote)
    vote_temp = float(args.vote_temp)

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
    ckpt3_dir = out_dir / "checkpoints" / "phase3"
    ckpt4_dir = out_dir / "checkpoints" / "phase4"
    ckpt3_dir.mkdir(parents=True, exist_ok=True)
    ckpt4_dir.mkdir(parents=True, exist_ok=True)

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
    judge_clients, judge_labels = _build_phase4_clients(env, log_dir, vote_mode, vote_temp)
    judge_llm = judge_clients[0]

    t0 = time.time()
    step_rows: list[dict] = []
    all_merged: list[dict] = []
    resume_stats = {"phase3_skipped": 0, "phase3_ran": 0, "phase4_skipped": 0, "phase4_ran": 0}
    print(f"[map_pat] trace={trace_path}")
    print(
        f"[map_pat] steps={len(trace['steps'])} parents={len(catalog)} "
        f"workers={workers} resume={resume} force={bool(args.force)} "
        f"vote={vote_mode} vote_temp={vote_temp} judges={judge_labels} out={out_dir}"
    )

    progress = {"phase3": 0, "phase4": 0}
    prog_lock = threading.Lock()

    def _tick(phase: str, total: int, step_id: str, detail: str = "") -> None:
        with prog_lock:
            progress[phase] += 1
            done = progress[phase]
        print(f"[{phase}] {done}/{total} {step_id} {detail}", flush=True)

    def _phase3_one(beh: dict) -> tuple[list[dict], dict]:
        sid = beh["step_id"]
        ckpt = _ckpt_path(out_dir, "phase3", sid)
        if resume:
            cached = _load_json(ckpt)
            if isinstance(cached, dict) and "row" in cached and "merged" in cached:
                with prog_lock:
                    resume_stats["phase3_skipped"] += 1
                _tick("phase3", len(behaviors), sid, f"resume cands={len(cached['merged'])}")
                return cached["merged"], cached["row"]

        disc = discover_step_candidates(
            beh,
            catalog,
            llm=cand_llm,
            retriever=None,
            enable_llm=True,
            enable_vector=False,
        )
        merged = disc["merged_candidates"]
        row = {
            "run_id": beh["run_id"],
            "step_id": sid,
            "information_sufficient": beh.get("information_sufficient"),
            "insufficient_reason": beh.get("insufficient_reason"),
            "n_candidates": len(merged),
            "candidates": merged,
            "llm_error": disc.get("llm_error"),
            "skipped": disc.get("skipped"),
        }
        _atomic_write_json(
            ckpt,
            {
                "step_id": sid,
                "saved_at_utc": datetime.now(timezone.utc).isoformat(),
                "merged": merged,
                "row": row,
            },
        )
        with prog_lock:
            resume_stats["phase3_ran"] += 1
        _tick(
            "phase3",
            len(behaviors),
            sid,
            f"suff={beh.get('information_sufficient')} cands={len(merged)} err={disc.get('llm_error')!r}",
        )
        return merged, row

    with ThreadPoolExecutor(max_workers=workers) as ex:
        phase3_results = list(ex.map(_phase3_one, behaviors))

    for merged, row in phase3_results:
        all_merged.extend(merged)
        step_rows.append(row)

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
                    "resume": resume,
                    "phase3_skipped": resume_stats["phase3_skipped"],
                    "phase3_ran": resume_stats["phase3_ran"],
                },
                "steps": step_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"[map_pat] phase3 done skipped={resume_stats['phase3_skipped']} "
        f"ran={resume_stats['phase3_ran']}",
        flush=True,
    )

    by_beh = {(b["run_id"], b["step_id"]): b for b in behaviors}

    def _skipped_summary(row: dict, status: str, unmatched: bool) -> dict:
        return {
            "run_id": row["run_id"],
            "step_id": row["step_id"],
            "information_sufficient": status != "insufficient_evidence",
            "n_candidates_phase3": 0,
            "n_judgments": 0,
            "retained_tids": [],
            "rejected_tids": [],
            "uncertain_tids": [],
            "step_status": status,
            "unmatched": unmatched,
        }

    def _phase4_one(row: dict) -> tuple[dict, list[dict]]:
        sid = row["step_id"]
        ckpt = _ckpt_path(out_dir, "phase4", sid)
        if resume:
            cached = _load_json(ckpt)
            if _phase4_ckpt_usable(cached, vote_mode=vote_mode):
                with prog_lock:
                    resume_stats["phase4_skipped"] += 1
                _tick("phase4", len(step_rows), sid, "resume")
                return cached["summary"], cached["judgments"]

        beh = by_beh[(row["run_id"], sid)]
        cands = row["candidates"]
        if not beh.get("information_sufficient"):
            summary, judgments = _skipped_summary(row, "insufficient_evidence", False), []
            _atomic_write_json(
                ckpt,
                {
                    "step_id": sid,
                    "saved_at_utc": datetime.now(timezone.utc).isoformat(),
                    "vote_mode": vote_mode,
                    "summary": summary,
                    "judgments": judgments,
                },
            )
            with prog_lock:
                resume_stats["phase4_ran"] += 1
            _tick("phase4", len(step_rows), sid, "insufficient")
            return summary, judgments
        if not cands:
            summary, judgments = _skipped_summary(row, "unmatched", True), []
            _atomic_write_json(
                ckpt,
                {
                    "step_id": sid,
                    "saved_at_utc": datetime.now(timezone.utc).isoformat(),
                    "vote_mode": vote_mode,
                    "summary": summary,
                    "judgments": judgments,
                },
            )
            with prog_lock:
                resume_stats["phase4_ran"] += 1
            _tick("phase4", len(step_rows), sid, "no candidates")
            return summary, judgments

        if vote_mode == "off":
            rows, _meta, err = judge_step(judge_llm, beh, cands, parents, judge_system)
        else:
            rows, _meta, err = judge_step_voted(
                judge_clients,
                beh,
                cands,
                parents,
                judge_system,
                voter_labels=judge_labels,
            )
        if err:
            # Do NOT checkpoint: resume must re-run LLM failures (e.g. 402 balance).
            # In-memory fallback keeps this process able to finish aggregating.
            rows = []
            for c in cands:
                j = fallback_rejected(c["technique_id"], f"judge_error: {err}")
                row_j = {
                    "run_id": beh["run_id"],
                    "agent_id": beh.get("agent_id"),
                    "trace_file": beh.get("trace_file"),
                    "step_id": sid,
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
            if ckpt.is_file():
                try:
                    ckpt.unlink()
                except OSError:
                    pass
            retained = [j for j in rows if j["mapping_status"] == "retained"]
            summary = {
                "run_id": row["run_id"],
                "step_id": sid,
                "information_sufficient": True,
                "n_candidates_phase3": len(cands),
                "n_judgments": len(rows),
                "retained_tids": [j["technique_id"] for j in retained],
                "rejected_tids": [j["technique_id"] for j in rows if j["mapping_status"] == "rejected"],
                "uncertain_tids": [j["technique_id"] for j in rows if j["mapping_status"] == "uncertain"],
                "step_status": "mapped" if retained else "unmatched",
                "unmatched": len(retained) == 0,
            }
            with prog_lock:
                resume_stats["phase4_ran"] += 1
            _tick("phase4", len(step_rows), sid, f"cands={len(cands)} judge_error={err!r} (no ckpt)")
            return summary, rows

        retained = [j for j in rows if j["mapping_status"] == "retained"]
        rejected = [j for j in rows if j["mapping_status"] == "rejected"]
        uncertain = [j for j in rows if j["mapping_status"] == "uncertain"]
        summary = {
            "run_id": row["run_id"],
            "step_id": sid,
            "information_sufficient": True,
            "n_candidates_phase3": len(cands),
            "n_judgments": len(rows),
            "retained_tids": [j["technique_id"] for j in retained],
            "rejected_tids": [j["technique_id"] for j in rejected],
            "uncertain_tids": [j["technique_id"] for j in uncertain],
            "step_status": "mapped" if retained else "unmatched",
            "unmatched": len(retained) == 0,
        }
        _atomic_write_json(
            ckpt,
            {
                "step_id": sid,
                "saved_at_utc": datetime.now(timezone.utc).isoformat(),
                "vote_mode": vote_mode,
                "vote_meta": _meta,
                "summary": summary,
                "judgments": rows,
            },
        )
        with prog_lock:
            resume_stats["phase4_ran"] += 1
        detail = f"cands={len(cands)} retained={[j['technique_id'] for j in retained]}"
        if vote_mode != "off":
            detail += f" vote={vote_mode}"
        _tick("phase4", len(step_rows), sid, detail)
        return summary, rows

    with ThreadPoolExecutor(max_workers=workers) as ex:
        phase4_results = list(ex.map(_phase4_one, step_rows))

    step_summaries: list[dict] = [s for s, _rows in phase4_results]
    judgments: list[dict] = [j for _s, rows in phase4_results for j in rows]
    print(
        f"[map_pat] phase4 done skipped={resume_stats['phase4_skipped']} "
        f"ran={resume_stats['phase4_ran']}",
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
        "workers": workers,
        "resume": resume,
        "force": bool(args.force),
        "vote_mode": vote_mode,
        "vote_temp": vote_temp if vote_mode == "self" else 0.0,
        "vote_judges": judge_labels,
        "checkpoint_stats": dict(resume_stats),
        "phase3_llm_stats": cand_llm.stats,
        "phase4_llm_stats": [c.stats for c in judge_clients],
        "note": "llm_stats cover this process only; resumed steps are excluded; vote applies rules then majority",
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
