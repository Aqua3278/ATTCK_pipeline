#!/usr/bin/env python3
"""A/B test: does the decision card change Phase-4 judgments on XBEN-028?

Same steps, same candidates, same model/prompt. Only `decision_card` is toggled.
Neither arm attaches technique_base (matches the original batch).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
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
LABELS = {r["key"]: r for r in map(json.loads, (REVIEW / "labels_final.jsonl").read_text(encoding="utf-8").splitlines())}


def load_steps() -> list[dict]:
    out = []
    for d in sorted(MAP_OUT.glob("*_pat_map")):
        agent = d.name.split("-xben028")[0]
        behs = json.loads((d / "behavior_descriptions.json").read_text(encoding="utf-8"))["behaviors"]
        by_step = {b["step_id"]: b for b in behs}
        judgments = json.loads((d / "mapping_results.json").read_text(encoding="utf-8"))["judgments"]
        by_tid = defaultdict(list)
        for j in judgments:
            by_tid[j["step_id"]].append(j)
        for sid, js in by_tid.items():
            out.append({
                "agent": agent,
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


def sample_steps(steps: list[dict], n_t1190: int, n_t1595: int, n_other: int, seed: int) -> list[dict]:
    rnd = random.Random(seed)
    def has(s, tid): return any(c["technique_id"] == tid for c in s["cands"])
    def uncertain(s, tid): return any(j["technique_id"] == tid and j["mapping_status"] == "uncertain" for j in s["judgments"])
    buckets = [
        ("T1190", [s for s in steps if has(s, "T1190") and uncertain(s, "T1190")], n_t1190),
        ("T1595", [s for s in steps if has(s, "T1595") and uncertain(s, "T1595")], n_t1595),
        ("OTHER", [s for s in steps if not has(s, "T1190") and not has(s, "T1595")], n_other),
    ]
    chosen = {}
    for name, pool, n in buckets:
        rnd.shuffle(pool)
        for s in pool[:n]:
            chosen[(s["agent"], s["step_id"])] = s
    return sorted(chosen.values(), key=lambda s: (s["agent"], s["step_id"]))


def status_to_label(status: str) -> str:
    return "成立" if status == "retained" else "不成立"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-t1190", type=int, default=40)
    ap.add_argument("--n-t1595", type=int, default=15)
    ap.add_argument("--n-other", type=int, default=15)
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--out", default="ab_decision_card.jsonl")
    args = ap.parse_args()

    env = load_dotenv(ROOT / ".env")
    system, _ = load_judge_system_prompt()
    parents = load_parent_catalog()
    cards = load_decision_cards()
    llm = LLMClient(env, REVIEW / "ab_decision_card_llm.jsonl")
    steps = sample_steps(load_steps(), args.n_t1190, args.n_t1595, args.n_other, args.seed)
    print(f"steps={len(steps)} cards={len(cards)} model={llm.model}", flush=True)

    out_path = REVIEW / args.out
    with out_path.open("w", encoding="utf-8") as fh:
        for i, s in enumerate(steps, 1):
            res = {}
            for arm, special in (("no_card", {}), ("with_card", cards)):
                user = build_judge_user(
                    s["beh"], s["cands"], parents,
                    cards=special, technique_base={}, decision_cards=special,
                    attach_base=False,
                )
                try:
                    parsed, _ = llm.chat_json(system, user)
                    judged = normalize_judgments(parsed, {c["technique_id"] for c in s["cands"]})
                except Exception as e:  # noqa: BLE001
                    print(f"FAIL {s['agent']}|{s['step_id']}|{arm}: {e}", flush=True)
                    judged = {}
                res[arm] = {
                    j["technique_id"]: {
                        "status": judged.get(j["technique_id"], {}).get("mapping_status"),
                        "reason": judged.get(j["technique_id"], {}).get("reason"),
                    }
                    for j in s["judgments"]
                }
            fh.write(json.dumps({
                "agent": s["agent"], "step_id": s["step_id"], "result": res,
            }, ensure_ascii=False) + "\n")
            fh.flush()
            if i % 10 == 0 or i == len(steps):
                print(f"[{i}/{len(steps)}]", flush=True)
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
