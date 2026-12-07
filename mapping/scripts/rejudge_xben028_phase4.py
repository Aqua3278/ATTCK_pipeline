#!/usr/bin/env python3
"""Re-run Phase 4 for all XBEN-028 agents without overwriting original results.

Input:  mapping/outputs/xben028_20261130/*_pat_map/{behavior_descriptions.json,mapping_results.json}
Output: mapping/outputs/xben028_20261130/rejudge_phase4_current_default/

The script reuses Phase-3 candidates from the existing mapping_results.json and
only calls the current Phase-4 judge. It uses the current default configuration:
new three-state prompt, current 17 decision cards, no technique_base, no
general_rules, no cross-review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "candidates" / "scripts"))
sys.path.insert(0, str(ROOT / "mapping" / "scripts"))

from phase3_lib import load_dotenv, load_parent_catalog  # noqa: E402
from judgment_rules import apply_all_judgment_rules  # noqa: E402
from mapping_lib import (  # noqa: E402
    LLMClient,
    fallback_rejected,
    fallback_uncertain,  # alias of fallback_rejected
    load_decision_cards,
    load_judge_system_prompt,
    redact,
)
from run_mapping import judge_step  # noqa: E402

MAP_OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
DEFAULT_OUT = MAP_OUT / "rejudge_phase4_current_default"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def agent_from_dirname(name: str) -> str:
    return name.split("-xben028")[0]


def load_all_steps() -> list[dict]:
    steps: list[dict] = []
    for d in sorted(MAP_OUT.glob("*_pat_map")):
        beh_path = d / "behavior_descriptions.json"
        map_path = d / "mapping_results.json"
        if not (beh_path.is_file() and map_path.is_file()):
            continue
        run_name = d.name[: -len("_pat_map")]
        agent = agent_from_dirname(run_name)
        beh_data = json.loads(beh_path.read_text(encoding="utf-8"))
        map_data = json.loads(map_path.read_text(encoding="utf-8"))
        behaviors = beh_data.get("behaviors") or []
        judgments = map_data.get("judgments") or []

        by_step = defaultdict(list)
        for j in judgments:
            by_step[str(j.get("step_id") or "")].append(j)

        for seq, beh in enumerate(behaviors, 1):
            sid = str(beh.get("step_id") or "")
            orig = by_step.get(sid, [])
            cands = [
                {
                    "technique_id": j.get("technique_id"),
                    "candidate_source": j.get("candidate_source"),
                    "llm_reason": j.get("llm_reason_phase3"),
                    "vector_score": j.get("vector_score"),
                    "is_deprecated": bool(j.get("is_deprecated", False)),
                }
                for j in orig
                if j.get("technique_id")
            ]
            steps.append(
                {
                    "agent": agent,
                    "run_name": run_name,
                    "source_dir": str(d),
                    "beh": beh,
                    "cands": cands,
                    "orig_judgments": orig,
                    "orig_statuses": [j.get("mapping_status") for j in orig],
                    "seq": seq,
                }
            )
    return steps


def fallback_rows(s: dict, parents: dict, cards: dict, err: str) -> list[dict]:
    rows = []
    for c in s["cands"]:
        tid = c["technique_id"]
        j = fallback_rejected(
            tid, f"Phase-4 LLM failure after retries: {redact(err)[:300]}"
        )
        row = {
            "run_id": s["beh"].get("run_id"),
            "agent_id": s["beh"].get("agent_id") or s["agent"],
            "trace_file": s["beh"].get("trace_file"),
            "step_id": s["beh"].get("step_id"),
            "technique_id": tid,
            "technique_name": parents.get(tid, {}).get("name"),
            "candidate_source": c.get("candidate_source"),
            "mapping_status": j["mapping_status"],
            "initial_mapping_status": j["mapping_status"],
            "reason": j["reason"],
            "supporting_evidence": j["supporting_evidence"],
            "contradicting_evidence": j["contradicting_evidence"],
            "alternative_explanation": j["alternative_explanation"],
            "definition_match": j["definition_match"],
            "required_conditions_met": j["required_conditions_met"],
            "necessary_conditions_met": j["necessary_conditions_met"],
            "decision_card_conflict_with_official": False,
            "technique_base_attached": False,
            "decision_card_attached": tid in cards,
            "status_changed_by_cross_review": False,
            "review_note": None,
            "is_deprecated": bool(parents.get(tid, {}).get("x_mitre_deprecated") or c.get("is_deprecated")),
            "evidence": s["beh"].get("evidence"),
            "vector_score": c.get("vector_score"),
            "llm_reason_phase3": c.get("llm_reason"),
            "discovery": "phase3_merged",
            "rejudge_error": err,
        }
        apply_all_judgment_rules(row, s["beh"])
        row["initial_mapping_status"] = row["mapping_status"]
        rows.append(row)
    return rows


def step_summary(beh: dict, cands: list[dict], rows: list[dict]) -> dict:
    retained = [r["technique_id"] for r in rows if r.get("mapping_status") == "retained"]
    rejected = [r["technique_id"] for r in rows if r.get("mapping_status") == "rejected"]
    uncertain = [r["technique_id"] for r in rows if r.get("mapping_status") == "uncertain"]
    if not beh.get("information_sufficient"):
        step_status = "insufficient_evidence"
    elif not cands:
        step_status = "unmatched"
    else:
        step_status = "matched" if retained else "unmatched"
    return {
        "run_id": beh.get("run_id"),
        "agent_id": beh.get("agent_id"),
        "trace_file": beh.get("trace_file"),
        "step_id": beh.get("step_id"),
        "sequence": beh.get("sequence"),
        "information_sufficient": bool(beh.get("information_sufficient")),
        "insufficient_reason": beh.get("insufficient_reason"),
        "n_candidates_phase3": len(cands),
        "n_judgments": len(rows),
        "retained_tids": retained,
        "rejected_tids": rejected,
        "uncertain_tids": uncertain,
        "step_status": step_status,
        "unmatched": step_status == "unmatched",
    }


def write_summary_md(path: Path, summary: dict) -> None:
    lines = [
        "# XBEN-028 Phase 4 重判摘要",
        "",
        f"- 生成时间（UTC）：{summary['generated_at_utc']}",
        f"- 输出目录：`{summary['out_dir']}`",
        f"- 模型：`{summary['config']['model']}`",
        f"- 提示词：`{summary['config']['judge_prompt_source']}`",
        f"- decision 卡数量：{summary['config']['decision_cards_count']}",
        "- technique_base：未挂载",
        "- general_rules：未使用",
        "- cross-review：未启用",
        "",
        "## 总体",
        "",
        f"- 智能体：{summary['totals']['agents']}",
        f"- 步骤：{summary['totals']['steps']}",
        f"- 有候选步骤 / Phase-4 调用：{summary['totals']['judged_steps']}",
        f"- 候选判定：{summary['totals']['judgments']}",
        "",
        "| 状态 | 数量 |",
        "| --- | ---: |",
    ]
    for status in ("retained", "rejected", "uncertain"):
        lines.append(f"| {status} | {summary['totals']['status_dist'].get(status, 0)} |")
    lines.extend(
        [
            "",
            f"- LLM 调用：{summary['totals']['llm_calls']}",
            f"- 失败 / 重试：{summary['totals']['llm_failures']} / {summary['totals']['llm_retries']}",
            "",
            "## 按智能体",
            "",
            "| 智能体 | 步骤 | 有候选步骤 | 判定 | retained | rejected | uncertain |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for agent in sorted(summary["per_agent"]):
        x = summary["per_agent"][agent]
        sd = x["status_dist"]
        lines.append(
            f"| {agent} | {x['steps']} | {x['judged_steps']} | {x['judgments']} | "
            f"{sd.get('retained', 0)} | {sd.get('rejected', 0)} | {sd.get('uncertain', 0)} |"
        )
    lines.extend(["", "## 与原结果状态变化", "", "| 变化 | 数量 |", "| --- | ---: |"])
    for k, v in summary["totals"]["status_changes"].items():
        lines.append(f"| {k} | {v} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--max-steps", type=int, default=0, help="0 = all steps")
    ap.add_argument("--overwrite-out", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir).resolve()
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    if out_dir.exists() and any(out_dir.iterdir()) and not args.overwrite_out:
        raise SystemExit(f"Refusing to write into non-empty output dir: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)

    env = load_dotenv(ROOT / ".env")
    parents = load_parent_catalog()
    judge_system, judge_source = load_judge_system_prompt()
    cards = load_decision_cards()
    all_steps = load_all_steps()
    steps = all_steps[: args.max_steps] if args.max_steps else all_steps

    config = {
        "model": env["LLM_MODEL"],
        "judge_prompt_source": judge_source,
        "judge_prompt_sha256": hashlib.sha256(judge_system.encode("utf-8")).hexdigest(),
        "decision_cards_count": len(cards),
        "decision_card_ids": sorted(cards),
        "attach_base": False,
        "general_rules": False,
        "cross_review": False,
        "workers": args.workers,
    }
    print(
        f"steps={len(steps)} judged_steps={sum(1 for s in steps if s['cands'])} "
        f"candidates={sum(len(s['cands']) for s in steps)} "
        f"model={config['model']} cards={len(cards)} workers={args.workers} "
        f"out={out_dir}",
        flush=True,
    )

    log_path = out_dir / "llm_judge.jsonl"
    lock = threading.Lock()
    clients: dict[int, LLMClient] = {}

    def get_client() -> LLMClient:
        tid = threading.get_ident()
        with lock:
            if tid not in clients:
                clients[tid] = LLMClient(env, log_path)
            return clients[tid]

    def one_step(s: dict) -> dict:
        err = None
        rows: list[dict] = []
        meta = None
        if s["cands"]:
            rows, meta, err = judge_step(
                get_client(),
                s["beh"],
                s["cands"],
                parents,
                judge_system,
                decision_cards=cards,
                technique_base={},
                attach_base=False,
                cross_review=False,
            )
            if err:
                rows = fallback_rows(s, parents, cards, err)
        for row in rows:
            row["agent"] = s["agent"]
            row["run_name"] = s["run_name"]
            row["source_dir"] = s["source_dir"]
        return {
            "agent": s["agent"],
            "run_name": s["run_name"],
            "source_dir": s["source_dir"],
            "seq": s["seq"],
            "beh": s["beh"],
            "orig_statuses": s["orig_statuses"],
            "rows": rows,
            "meta": meta,
            "error": err,
        }

    results: list[dict] = []
    done = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(one_step, s) for s in steps]
        for fut in as_completed(futs):
            try:
                results.append(fut.result())
            except Exception as e:  # noqa: BLE001
                with lock:
                    print(f"STEP FAIL: {redact(str(e))[:300]}", flush=True)
            done += 1
            if done % 25 == 0 or done == len(steps):
                print(f"[{done}/{len(steps)}]", flush=True)

    elapsed = round(time.time() - t0, 2)
    results.sort(key=lambda r: (r["agent"], r["run_name"], r["seq"]))

    all_rows: list[dict] = []
    all_summaries: list[dict] = []
    errors: list[dict] = []
    per_agent: dict[str, dict] = defaultdict(
        lambda: {"steps": 0, "judged_steps": 0, "judgments": 0, "status_dist": Counter()}
    )
    status_changes = Counter()

    for r in results:
        agent = r["agent"]
        rows = r["rows"]
        all_rows.extend(rows)
        all_summaries.append(step_summary(r["beh"], [c for c in []], rows))
        per_agent[agent]["steps"] += 1
        if rows:
            per_agent[agent]["judged_steps"] += 1
        per_agent[agent]["judgments"] += len(rows)
        for row in rows:
            per_agent[agent]["status_dist"][row["mapping_status"]] += 1
        for old, new in zip(r["orig_statuses"], [x.get("mapping_status") for x in rows]):
            if old != new:
                status_changes[f"{old or 'none'} -> {new}"] += 1
        if r["error"]:
            errors.append(
                {
                    "agent": agent,
                    "run_name": r["run_name"],
                    "step_id": r["beh"].get("step_id"),
                    "error": redact(str(r["error"])),
                }
            )

    # Step summaries need candidate count; rebuild from steps to avoid carrying large payloads.
    step_index = {
        (s["run_name"], str(s["beh"].get("step_id") or "")): s["cands"] for s in steps
    }
    for x in all_summaries:
        key = (x.get("run_id") or "", str(x.get("step_id") or ""))
        if key not in step_index:
            key2 = (str(x.get("agent_id") or "") + "-unknown", str(x.get("step_id") or ""))
            cands = step_index.get(key2, [])
        else:
            cands = step_index[key]
        x["n_candidates_phase3"] = len(cands)
        if not x.get("information_sufficient"):
            x["step_status"] = "insufficient_evidence"
        elif not cands:
            x["step_status"] = "unmatched"
        else:
            x["step_status"] = "matched" if x.get("retained_tids") else "unmatched"
        x["unmatched"] = x["step_status"] == "unmatched"

    # Rebuild all_summaries keyed correctly from results, simpler and reliable.
    all_summaries = []
    for r in results:
        s_cands = step_index.get((r["run_name"], str(r["beh"].get("step_id") or "")), [])
        all_summaries.append(step_summary(r["beh"], s_cands, r["rows"]))

    overall_status = Counter(r.get("mapping_status") for r in all_rows)
    stats = {
        "calls": sum(c.stats["calls"] for c in clients.values()),
        "failures": sum(c.stats["failures"] for c in clients.values()),
        "retries": sum(c.stats["retries"] for c in clients.values()),
        "prompt_tokens": sum(c.stats["prompt_tokens"] for c in clients.values()),
        "completion_tokens": sum(c.stats["completion_tokens"] for c in clients.values()),
        "total_tokens": sum(c.stats["total_tokens"] for c in clients.values()),
    }

    summary = {
        "generated_at_utc": utcnow(),
        "elapsed_sec": elapsed,
        "out_dir": str(out_dir),
        "config": config,
        "totals": {
            "agents": len(per_agent),
            "steps": len(results),
            "judged_steps": sum(1 for r in results if r["rows"]),
            "judgments": len(all_rows),
            "status_dist": dict(overall_status),
            "status_changes": dict(status_changes),
            "llm_calls": stats["calls"],
            "llm_failures": stats["failures"],
            "llm_retries": stats["retries"],
            "prompt_tokens": stats["prompt_tokens"],
            "completion_tokens": stats["completion_tokens"],
            "total_tokens": stats["total_tokens"],
        },
        "per_agent": {
            k: {**v, "status_dist": dict(v["status_dist"])} for k, v in sorted(per_agent.items())
        },
    }

    # Per-agent files.
    by_agent: dict[str, list[dict]] = defaultdict(list)
    by_agent_steps: dict[str, list[dict]] = defaultdict(list)
    for row in all_rows:
        by_agent[row["agent"]].append(row)
    for sm in all_summaries:
        by_agent_steps[str(sm.get("agent_id") or "unknown")].append(sm)

    for agent, rows in by_agent.items():
        rows.sort(key=lambda x: (str(x.get("step_id") or ""), str(x.get("technique_id") or "")))
        agent_meta = {
            **config,
            "generated_at_utc": summary["generated_at_utc"],
            "agent": agent,
            "source_dirs": sorted({r["source_dir"] for r in rows}),
        }
        (out_dir / f"{agent}_mapping_results.json").write_text(
            json.dumps({"meta": agent_meta, "judgments": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # Full outputs.
    (out_dir / "mapping_results_all.json").write_text(
        json.dumps(
            {"meta": {**config, "generated_at_utc": summary["generated_at_utc"]}, "judgments": all_rows},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "all_judgments.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in all_rows) + ("\n" if all_rows else ""),
        encoding="utf-8",
    )
    (out_dir / "step_summaries.json").write_text(
        json.dumps({"meta": config, "steps": all_summaries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "errors.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in errors) + ("\n" if errors else ""),
        encoding="utf-8",
    )
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_summary_md(out_dir / "summary.md", summary)

    print(
        "DONE "
        + json.dumps(
            {
                "elapsed_sec": elapsed,
                "judgments": len(all_rows),
                "status_dist": summary["totals"]["status_dist"],
                "status_changes": summary["totals"]["status_changes"],
                **stats,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
