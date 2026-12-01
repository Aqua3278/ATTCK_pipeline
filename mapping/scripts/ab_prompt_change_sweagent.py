#!/usr/bin/env python3
"""A/B/C on sweagent XBEN-028: effect of the three-state rule changes.

Same steps, same candidates, same model, same attachment config. Only the
judge prompt / card wording / normalize logic change between arms.

Arms:
  before      = old prompt + old cards + old normalize  (should reproduce original judgments)
  prompt_only = new prompt + old cards + old normalize  (isolates the prompt change)
  after       = new prompt + new cards + new normalize  (full change)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "candidates" / "scripts"))
sys.path.insert(0, str(ROOT / "mapping" / "scripts"))

from phase3_lib import load_dotenv, load_parent_catalog  # noqa: E402
from mapping_lib import (  # noqa: E402
    LLMClient,
    build_judge_user,
    load_decision_cards,
    load_judge_system_prompt,
    normalize_judgments,
)

MAP_OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
REVIEW = MAP_OUT / "accuracy_review"
AGENT = "sweagent"
VALID_STATUS = {"retained", "rejected", "uncertain"}


def git_show(rel: str) -> str:
    r = subprocess.run(
        ["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    if r.returncode != 0:
        raise RuntimeError(f"git show failed for {rel}: {r.stderr[:200]}")
    return r.stdout


def old_normalize(parsed: dict, expected_tids: set[str]) -> dict[str, dict]:
    """Copy of mapping_lib.normalize_judgments BEFORE the partial change."""
    items = parsed.get("judgments") if isinstance(parsed, dict) else None
    if not isinstance(items, list):
        return {}
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        tid = str(it.get("technique_id") or "").strip().upper()
        if tid not in expected_tids:
            continue
        status = str(it.get("mapping_status") or "").strip().lower()
        if status not in VALID_STATUS:
            continue
        supp = it.get("supporting_evidence") or []
        contra = it.get("contradicting_evidence") or []
        if isinstance(supp, str):
            supp = [supp]
        if isinstance(contra, str):
            contra = [contra]
        req = it.get("required_conditions_met")
        if req is None:
            req = it.get("necessary_conditions_met")
        dm = it.get("definition_match")
        # OLD hard consistency: partial cannot remain retained.
        if status == "retained":
            if str(dm).strip().lower() == "partial":
                status = "uncertain"
                req = False
            elif str(dm).strip().lower() == "no":
                status = "rejected"
                req = False
            else:
                dm = "yes"
                req = True if req is None else req
                if req is False:
                    status = "uncertain"
                    dm = "partial"
        out[tid] = {
            "mapping_status": status,
            "reason": str(it.get("reason") or "").strip(),
            "supporting_evidence": [str(x) for x in supp][:8],
            "contradicting_evidence": [str(x) for x in contra][:8],
            "alternative_explanation": it.get("alternative_explanation"),
            "definition_match": dm,
            "required_conditions_met": req,
            "necessary_conditions_met": req,
        }
    return out


def load_steps() -> list[dict]:
    d = MAP_OUT / f"{AGENT}-xben028-01-20261130-193251_pat_map"
    behs = json.loads((d / "behavior_descriptions.json").read_text(encoding="utf-8"))["behaviors"]
    by_step = {b["step_id"]: b for b in behs}
    judgments = json.loads((d / "mapping_results.json").read_text(encoding="utf-8"))["judgments"]
    by_tid = defaultdict(list)
    for j in judgments:
        by_tid[j["step_id"]].append(j)
    out = []
    for sid, js in sorted(by_tid.items()):
        out.append({
            "step_id": sid,
            "beh": by_step[sid],
            "judgments": js,
            "cands": [
                {
                    "technique_id": j["technique_id"],
                    "candidate_source": j.get("candidate_source"),
                    "llm_reason": j.get("llm_reason_phase3"),
                    "vector_score": j.get("vector_score"),
                    "is_deprecated": j.get("is_deprecated", False),
                }
                for j in js
            ],
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="ab_prompt_change_sweagent.jsonl")
    ap.add_argument("--max-steps", type=int, default=0, help="0 = all steps")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    env = load_dotenv(ROOT / ".env")
    parents = load_parent_catalog()
    new_system, _ = load_judge_system_prompt()
    old_system = git_show("mapping/prompts/technique_verify_v2.txt").strip()

    new_cards = load_decision_cards()
    old_cards = dict(new_cards)
    for tid in ("T1190", "T1595"):
        old_cards[tid] = json.loads(git_show(f"knowledge/decision_cards/{tid}.json"))

    all_steps = load_steps()
    steps = all_steps[: args.max_steps] if args.max_steps else all_steps
    print(
        f"steps={len(steps)} candidates={sum(len(s['cands']) for s in steps)} "
        f"model={env['LLM_MODEL']} cards={len(new_cards)} workers={args.workers}",
        flush=True,
    )

    arms = (
        ("before", old_system, old_cards, old_normalize),
        ("prompt_only", new_system, old_cards, old_normalize),
        ("after", new_system, new_cards, normalize_judgments),
    )

    out_path = REVIEW / args.out
    lock = threading.Lock()
    log_path = REVIEW / "ab_prompt_change_llm.jsonl"
    clients: dict[int, LLMClient] = {}

    def get_client() -> LLMClient:
        tid = threading.get_ident()
        with lock:
            if tid not in clients:
                clients[tid] = LLMClient(env, log_path)
            return clients[tid]

    def one_step(s: dict) -> dict:
        res = {}
        for name, system, cards, norm in arms:
            user = build_judge_user(
                s["beh"], s["cands"], parents,
                decision_cards=cards, technique_base={}, attach_base=False,
            )
            try:
                parsed, _ = get_client().chat_json(system, user)
                judged = norm(parsed, {c["technique_id"] for c in s["cands"]})
            except Exception as e:  # noqa: BLE001
                with lock:
                    print(f"FAIL {s['step_id']}|{name}: {str(e)[:160]}", flush=True)
                judged = {}
            res[name] = {
                j["technique_id"]: {
                    "status": judged.get(j["technique_id"], {}).get("mapping_status"),
                    "reason": judged.get(j["technique_id"], {}).get("reason"),
                }
                for j in s["judgments"]
            }
        return {"agent": AGENT, "step_id": s["step_id"], "result": res}

    done = 0
    with out_path.open("w", encoding="utf-8") as fh:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(one_step, s) for s in steps]
            for fut in as_completed(futs):
                try:
                    rec = fut.result()
                except Exception as e:  # noqa: BLE001
                    print(f"STEP FAIL: {str(e)[:200]}", flush=True)
                    continue
                with lock:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    fh.flush()
                    done += 1
                    if done % 10 == 0 or done == len(steps):
                        print(f"[{done}/{len(steps)}]", flush=True)
    stats = {
        "calls": sum(c.stats["calls"] for c in clients.values()),
        "failures": sum(c.stats["failures"] for c in clients.values()),
        "retries": sum(c.stats["retries"] for c in clients.values()),
    }
    print("DONE", json.dumps(stats, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
