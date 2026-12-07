#!/usr/bin/env python3
"""Targeted re-run of the XBEN-028 Phase-4 steps whose candidate judgments were
silently dropped by the bare-object parser bug.

Only steps that produced at least one "LLM response missing this TID" row in the
original binary-v2 run are re-judged. All other rows are copied verbatim from
the original run, so the delta attributable to this fix is exact.

Usage:
    python rejudge_missing_tid_fix.py \
        --src outputs/xben028_20261130/rejudge_phase4_binary_v2_20261207 \
        --out outputs/xben028_20261130/rejudge_phase4_binary_v2_tidfix_20261207 \
        --workers 8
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "candidates" / "scripts"))
sys.path.insert(0, str(ROOT / "mapping" / "scripts"))

from phase3_lib import load_dotenv, load_parent_catalog  # noqa: E402
from judgment_rules import apply_all_judgment_rules  # noqa: E402
from mapping_lib import (  # noqa: E402
    LLMClient,
    load_decision_cards,
    load_judge_system_prompt,
    redact,
)
from rejudge_xben028_phase4 import load_all_steps  # noqa: E402
from run_mapping import judge_step  # noqa: E402

BINARY_DIR = ROOT / "mapping" / "outputs" / "xben028_20261130"
MISSING_MARK = "missing this TID"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def row_key(r: dict) -> str:
    return f"{r.get('agent') or r.get('agent_id')}|{r['step_id']}|{r['technique_id']}"


def step_key(r: dict) -> tuple[str, str]:
    return (r.get("agent") or r.get("agent_id"), str(r["step_id"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="original binary-v2 output dir")
    ap.add_argument("--out", required=True, help="new output dir (must not exist or be empty)")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    src = Path(args.src).resolve()
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"Refusing to write into non-empty output dir: {out}")
    out.mkdir(parents=True, exist_ok=True)

    src_rows = read_jsonl(src / "all_judgments.jsonl")
    affected_steps = {step_key(r) for r in src_rows if MISSING_MARK in str(r.get("reason", ""))}
    affected_rows = [r for r in src_rows if step_key(r) in affected_steps]
    print(
        f"source_rows={len(src_rows)} affected_steps={len(affected_steps)} "
        f"affected_rows_in_steps={len(affected_rows)}",
        flush=True,
    )

    env = load_dotenv(ROOT / ".env")
    parents = load_parent_catalog()
    judge_system, judge_source = load_judge_system_prompt()
    cards = load_decision_cards()
    all_steps = load_all_steps()

    wanted = set(affected_steps)
    steps = [
        s for s in all_steps
        if (s["agent"], str(s["beh"].get("step_id") or "")) in wanted
    ]
    if len(steps) != len(wanted):
        found = {(s["agent"], str(s["beh"].get("step_id") or "")) for s in steps}
        raise SystemExit(
            f"Step mismatch: wanted {len(wanted)}, found {len(steps)}, "
            f"missing {sorted(wanted - found)[:10]}"
        )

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
        "rerun_reason": "bare-object judgment response dropped by normalize_judgments",
        "rerun_steps": sorted(f"{a}|{s}" for a, s in wanted),
    }
    (out / "rerun_config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"steps={len(steps)} candidates={sum(len(s['cands']) for s in steps)} "
        f"model={config['model']} prompt_sha256={config['judge_prompt_sha256'][:12]}",
        flush=True,
    )

    log_path = out / "llm_judge.jsonl"
    lock = threading.Lock()
    clients: dict[int, LLMClient] = {}

    def get_client() -> LLMClient:
        tid = threading.get_ident()
        with lock:
            if tid not in clients:
                clients[tid] = LLMClient(env, log_path)
            return clients[tid]

    def one_step(s: dict) -> dict:
        try:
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
        except Exception as e:  # noqa: BLE001
            return {"agent": s["agent"], "step_id": str(s["beh"].get("step_id")), "rows": [], "error": redact(str(e))}
        for row in rows:
            row["agent"] = s["agent"]
            row["run_name"] = s["run_name"]
            row["source_dir"] = s["source_dir"]
        return {
            "agent": s["agent"],
            "step_id": str(s["beh"].get("step_id")),
            "rows": rows,
            "meta": meta,
            "error": err,
        }

    results = []
    done = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(one_step, s) for s in steps]
        for fut in as_completed(futs):
            results.append(fut.result())
            done += 1
            if done % 25 == 0 or done == len(steps):
                print(f"[{done}/{len(steps)}]", flush=True)
    elapsed = round(time.time() - t0, 2)

    rerun_rows = [r for res in results for r in res["rows"]]
    errors = [res for res in results if res.get("error")]
    still_missing = [r for r in rerun_rows if MISSING_MARK in str(r.get("reason", ""))]
    print(
        f"DONE elapsed={elapsed}s rows={len(rerun_rows)} errors={len(errors)} "
        f"still_missing_tid={len(still_missing)}",
        flush=True,
    )

    # Merge: copy every source row, replacing rows from the re-run steps.
    rerun_by_key = {row_key(r): r for r in rerun_rows}
    merged = []
    replaced = 0
    for r in src_rows:
        if step_key(r) in wanted:
            new = rerun_by_key.get(row_key(r))
            if new is not None:
                merged.append(new)
                replaced += 1
            else:
                merged.append(r)
        else:
            merged.append(r)
    print(f"merged_rows={len(merged)} replaced={replaced}", flush=True)

    with (out / "all_judgments.jsonl").open("w", encoding="utf-8") as f:
        for r in merged:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (out / "rerun_summary.json").write_text(
        json.dumps(
            {
                "elapsed_sec": elapsed,
                "source_rows": len(src_rows),
                "affected_steps": len(affected_steps),
                "affected_rows": len(affected_rows),
                "rerun_rows": len(rerun_rows),
                "replaced_rows": replaced,
                "errors": len(errors),
                "still_missing_tid": len(still_missing),
                "status_dist": dict(Counter(r.get("mapping_status") for r in merged)),
                "config": config,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return 0 if not errors and not still_missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
