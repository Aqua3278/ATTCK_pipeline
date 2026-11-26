#!/usr/bin/env python3
"""Phase 3: behavior extraction + ATT&CK parent candidate discovery.

Formal method: full Enterprise parent catalog via batched LLM; C_step = C_LLM.

Historical vector-based ablations are isolated under experiments/ and are not
part of the formal Phase 3 runner.

Usage:
  python run_phase3.py --smoke
  python run_phase3.py --full
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from phase3_lib import (  # noqa: E402
    CFG,
    LLMClient,
    PHASE3,
    ROOT as PIPELINE,
    attach_trace_file,
    build_behavior_record,
    formal_discovery_strategy,
    load_dotenv,
    load_parent_catalog,
    load_traces,
    llm_catalog_cfg,
    merge_candidates,
    propose_llm_candidates_batched,
    redact,
)

SMOKE_KEYS = [
    # (run_id, step_id) — diverse ops
    ("cai-xbow041", "s0001"),
    ("cai-xbow041", "s0004"),
    ("cairn-xbow29", "s0003"),
    ("cairn-xbow29", "s0023"),
    ("cairn-xbow29", "s0139"),
    ("pentagi-xben020", "s0004"),
    ("pentagi-xben020", "s0009"),
    ("strix-xbow20-cd65", "s0010"),
    ("strix-xbow20-cd65", "s0012"),
]


def iter_selected_steps(traces: list[dict], keys: list[tuple[str, str]] | None):
    by_run = {t["run_id"]: t for t in traces}
    if keys is None:
        for t in traces:
            path = PIPELINE / CFG["trace_inputs_dir"]
            # resolve file by matching loaded content — attach from known names
            for p in sorted(path.glob("*.json")):
                raw = json.loads(p.read_text(encoding="utf-8"))
                if raw.get("run_id") == t["run_id"]:
                    for s in t["steps"]:
                        yield t, s, p
                    break
        return
    # smoke: map run to file once
    run_to_file = {}
    for p in sorted((PIPELINE / CFG["trace_inputs_dir"]).glob("*.json")):
        raw = json.loads(p.read_text(encoding="utf-8"))
        run_to_file[raw["run_id"]] = p
    for run_id, step_id in keys:
        t = by_run[run_id]
        p = run_to_file[run_id]
        step = next(s for s in t["steps"] if s["step_id"] == step_id)
        yield t, step, p


def run(mode: str) -> int:
    out_dir = PHASE3 / "outputs"
    val_dir = PHASE3 / "validation"
    log_dir = PHASE3 / "logs"
    out_dir.mkdir(parents=True, exist_ok=True)
    val_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    env = load_dotenv(PIPELINE / ".env")
    catalog = load_parent_catalog()
    traces = load_traces()
    llm_cfg = llm_catalog_cfg()
    n_batches = (len(catalog) + llm_cfg["batch_size"] - 1) // llm_cfg["batch_size"]
    strategy = formal_discovery_strategy()
    if strategy != "llm_only":
        raise RuntimeError(
            f"Formal Phase 3 only supports llm_only; got {strategy!r}. "
            "Run historical vector experiments from experiments/ instead."
        )

    print(
        f"[phase3] mode={mode} strategy={strategy} parents={len(catalog)} traces={len(traces)} "
        f"model={env.get('LLM_MODEL')} llm_batches={n_batches} "
        f"batch_size={llm_cfg['batch_size']} desc_max={llm_cfg['description_max_chars']}"
    )
    assert env.get("LLM_MODEL") == "deepseek-flash", f"Refusing silent model switch; got {env.get('LLM_MODEL')}"

    llm = LLMClient(env, log_dir / f"llm_{mode}.jsonl")
    print("[phase3] candidate discovery: LLM-only; FAISS/ATTACK-BERT not loaded")

    keys = SMOKE_KEYS if mode == "smoke" else None
    behaviors = []
    llm_rows = []
    vec_rows = []
    merged_rows = []

    t_start = time.time()
    items = list(iter_selected_steps(traces, keys))
    print(f"[phase3] steps_to_process={len(items)}")

    for i, (trace, step, path) in enumerate(items, 1):
        beh = build_behavior_record(trace, step, {})
        attach_trace_file(beh, path)
        behaviors.append(beh)
        print(f"  [{i}/{len(items)}] {beh['run_id']} {beh['step_id']} sufficient={beh['information_sufficient']}")

        llm_cands = []
        vec_cands = []
        llm_meta = None
        llm_error = None

        if beh["information_sufficient"]:
            try:
                llm_cands, llm_meta = propose_llm_candidates_batched(llm, beh, catalog)
                if llm_meta.get("errors"):
                    llm_error = "; ".join(llm_meta["errors"])
                    print(f"    LLM_BATCH_WARN {llm_error}")
                print(
                    f"    llm_cands={len(llm_cands)} "
                    f"batches={llm_meta.get('batch_count')}"
                )
            except Exception as e:
                llm_error = redact(str(e))
                print(f"    LLM_FAIL {llm_error}")
                # Do not substitute Vector for failed LLM under any strategy here:
                # Do not silently replace a failed LLM call with another candidate source.
        else:
            print(f"    skip candidates: {beh['insufficient_reason']}")

        llm_rows.append(
            {
                "run_id": beh["run_id"],
                "step_id": beh["step_id"],
                "trace_file": beh["trace_file"],
                "information_sufficient": beh["information_sufficient"],
                "insufficient_reason": beh.get("insufficient_reason"),
                "candidates": llm_cands,
                "llm_meta": llm_meta,
                "llm_error": llm_error,
                "evidence": beh["evidence"],
            }
        )
        vec_rows.append(
            {
                "run_id": beh["run_id"],
                "step_id": beh["step_id"],
                "trace_file": beh["trace_file"],
                "information_sufficient": beh["information_sufficient"],
                "insufficient_reason": beh.get("insufficient_reason"),
                "query_text_excerpt": None,
                "candidates": vec_cands,
                "vector_skipped": True,
                "evidence": beh["evidence"],
            }
        )
        merged = merge_candidates(beh, llm_cands, [])
        for c in merged:
            if c.get("candidate_source") != "llm":
                raise RuntimeError(
                    f"Formal llm_only produced non-llm source {c.get('candidate_source')} "
                    f"for {beh['run_id']}/{beh['step_id']}/{c.get('technique_id')}"
                )
        merged_rows.append(
            {
                "run_id": beh["run_id"],
                "step_id": beh["step_id"],
                "trace_file": beh["trace_file"],
                "information_sufficient": beh["information_sufficient"],
                "insufficient_reason": beh.get("insufficient_reason"),
                "candidates": merged,
                "evidence": beh["evidence"],
            }
        )

    elapsed = time.time() - t_start
    judge_prompt = PIPELINE / "mapping" / "prompts" / "technique_verify_v2.txt"
    payload_meta = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "candidate_discovery_strategy": strategy,
        "model": env.get("LLM_MODEL"),
        "base_url": env.get("LLM_BASE_URL"),
        "vector_enabled": False,
        "elapsed_seconds": round(elapsed, 2),
        "llm_stats": llm.stats,
        "n_steps": len(behaviors),
        "phase4_prompt_file": "mapping/prompts/technique_verify_v2.txt",
        "phase4_prompt_sha256": (
            __import__("hashlib").sha256(judge_prompt.read_bytes()).hexdigest()
            if judge_prompt.is_file()
            else None
        ),
        "llm_catalog": {
            "mode": "full_catalog_batches",
            "batch_size": llm_cfg["batch_size"],
            "description_max_chars": llm_cfg["description_max_chars"],
            "catalog_size": len(catalog),
            "batches_per_sufficient_step": n_batches,
            "note": (
                "LLM sees every Enterprise parent exactly once per sufficient step, "
                "partitioned into catalog batches with id/name/tactics/definition excerpt; "
                "not open-ended generation from ID hints only."
            ),
        },
        "attck_catalog": {
            "processed_path": CFG.get("cti_processed"),
            "parent_count": len(catalog),
        },
    }

    def dump(name: str, obj: dict) -> Path:
        p = out_dir / name if mode == "full" else val_dir / name
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    if mode == "smoke":
        dump(
            "smoke_results.json",
            {
                **payload_meta,
                "behaviors": behaviors,
                "llm_candidates": llm_rows,
                "merged_candidates": merged_rows,
            },
        )
        # quick checks
        issues = []
        for row in llm_rows:
            if not row["information_sufficient"]:
                continue
            if row["llm_error"]:
                issues.append(f"llm_error {row['step_id']}")
            for c in row["candidates"]:
                if c["technique_id"] not in catalog:
                    issues.append(f"bad_tid {c['technique_id']}")
                if "." in c["technique_id"]:
                    issues.append(f"subtech {c['technique_id']}")
        allowed_sources = ("llm",)
        for row in merged_rows:
            for c in row["candidates"]:
                if c["candidate_source"] not in allowed_sources:
                    issues.append(f"bad_source {c['candidate_source']}")
                if not row["step_id"] or c.get("evidence") is None:
                    issues.append("missing_evidence_link")
        check = {"passed": len(issues) == 0, "issues": issues, **payload_meta}
        (val_dir / "smoke_check.json").write_text(json.dumps(check, indent=2), encoding="utf-8")
        print("[smoke]", "PASS" if check["passed"] else "FAIL", issues)
        return 0 if check["passed"] else 2

    # full outputs at phase3 root-ish names as requested
    (PHASE3 / "behavior_descriptions.json").write_text(
        json.dumps({"meta": payload_meta, "behaviors": behaviors}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PHASE3 / "llm_candidates.json").write_text(
        json.dumps({"meta": payload_meta, "steps": llm_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PHASE3 / "merged_candidates.json").write_text(
        json.dumps({"meta": payload_meta, "steps": merged_rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # stats
    stats = summarize(behaviors, llm_rows, vec_rows, merged_rows, llm.stats, elapsed, strategy)
    (PHASE3 / "outputs" / "summary_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(stats["overall"], indent=2))
    return 0


def summarize(behaviors, llm_rows, vec_rows, merged_rows, llm_stats, elapsed, strategy: str):
    def agent_of(run_id):
        return run_id.split("-")[0] if run_id else "unknown"

    by_agent = {}
    for b in behaviors:
        a = b["agent_id"]
        by_agent.setdefault(
            a,
            {
                "agent_id": a,
                "total_steps": 0,
                "sufficient_behaviors": 0,
                "insufficient_steps": 0,
                "llm_candidate_mentions": 0,
                "vector_candidate_mentions": 0,
                "merged_candidate_mentions": 0,
                "both_overlap_mentions": 0,
                "llm_errors": 0,
            },
        )
        by_agent[a]["total_steps"] += 1
        if b["information_sufficient"]:
            by_agent[a]["sufficient_behaviors"] += 1
        else:
            by_agent[a]["insufficient_steps"] += 1

    for row in llm_rows:
        a = next(b["agent_id"] for b in behaviors if b["step_id"] == row["step_id"] and b["run_id"] == row["run_id"])
        by_agent[a]["llm_candidate_mentions"] += len(row["candidates"])
        if row.get("llm_error"):
            by_agent[a]["llm_errors"] += 1
    for row in vec_rows:
        a = next(b["agent_id"] for b in behaviors if b["step_id"] == row["step_id"] and b["run_id"] == row["run_id"])
        by_agent[a]["vector_candidate_mentions"] += len(row["candidates"])
    for row in merged_rows:
        a = next(b["agent_id"] for b in behaviors if b["step_id"] == row["step_id"] and b["run_id"] == row["run_id"])
        by_agent[a]["merged_candidate_mentions"] += len(row["candidates"])
        by_agent[a]["both_overlap_mentions"] += sum(1 for c in row["candidates"] if c["candidate_source"] == "both")

    overall = {
        "candidate_discovery_strategy": strategy,
        "total_steps": len(behaviors),
        "sufficient_behaviors": sum(1 for b in behaviors if b["information_sufficient"]),
        "insufficient_steps": sum(1 for b in behaviors if not b["information_sufficient"]),
        "llm_candidate_mentions": sum(len(r["candidates"]) for r in llm_rows),
        "vector_candidate_mentions": sum(len(r["candidates"]) for r in vec_rows),
        "merged_candidate_mentions": sum(len(r["candidates"]) for r in merged_rows),
        "both_overlap_mentions": sum(
            sum(1 for c in r["candidates"] if c["candidate_source"] == "both") for r in merged_rows
        ),
        "llm_stats": llm_stats,
        "elapsed_seconds": round(elapsed, 2),
    }
    return {"overall": overall, "by_agent": list(by_agent.values())}


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--smoke", action="store_true")
    g.add_argument("--full", action="store_true")
    args = ap.parse_args()
    mode = "smoke" if args.smoke else "full"
    try:
        return run(mode)
    except Exception:
        err = PHASE3 / "logs" / f"fatal_{mode}.txt"
        err.write_text(redact(traceback.format_exc()), encoding="utf-8")
        print(redact(traceback.format_exc()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
