#!/usr/bin/env python3
"""A/B/C on sweagent XBEN-028: effect of technique_base attachment and structure.

Same steps, same candidates, same model, same (new) prompt, same decision cards,
same normalize logic. ONLY the technique_base payload changes between arms.

Arms:
  no_base   = current full-change config, no technique_base (== last experiment's `after`)
  full_base = all 238 technique_base cards, ALL enrichment fields passed as judgment fields
  slim_base = all 238 technique_base cards, C-group structural isolation (current card_for_judge)
"""

from __future__ import annotations

import argparse
import json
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
    load_technique_base,
    normalize_judgments,
)

MAP_OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
REVIEW = MAP_OUT / "accuracy_review"
AGENT = "sweagent"
ARMS = ("no_base", "full_base", "slim_base")
GUIDANCE_TO_DROP = (
    "reading_aid_is_reference_only_not_a_judgment_field",
    "reading_aid_behavior_summary_is_not_a_necessary_condition",
    "technique_base_behavior_components_are_objects_only",
    "technique_base_definition_constraints_not_provided_do_not_invent_hard_necessary",
)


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


def build_payload(arm: str, s: dict, parents: dict, cards: dict, base_map: dict) -> str:
    if arm == "no_base":
        return build_judge_user(
            s["beh"], s["cands"], parents,
            decision_cards=cards, technique_base={}, attach_base=False,
        )
    # slim_base is exactly what build_judge_user produces with attach_base=True.
    user = build_judge_user(
        s["beh"], s["cands"], parents,
        decision_cards=cards, technique_base=base_map, attach_base=True,
    )
    if arm == "slim_base":
        return user
    # full_base: replace the slim technique_base with the RAW card; drop reading_aid,
    # and remove the four guidance flags that would contradict a full-field payload.
    payload = json.loads(user)
    for c in payload["candidates"]:
        card = base_map.get(c["technique_id"])
        c["technique_base"] = dict(card) if card else None
        c["reading_aid"] = None
    n_base = sum(1 for c in payload["candidates"] if c["technique_base"])
    payload["guidance"]["technique_base_attached"] = n_base
    for k in GUIDANCE_TO_DROP:
        payload["guidance"].pop(k, None)
    return json.dumps(payload, ensure_ascii=False)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="ab_base_card_sweagent.jsonl")
    ap.add_argument("--max-steps", type=int, default=0, help="0 = all steps")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    env = load_dotenv(ROOT / ".env")
    parents = load_parent_catalog()
    system, _ = load_judge_system_prompt()
    cards = load_decision_cards()
    base_map = load_technique_base()

    all_steps = load_steps()
    steps = all_steps[: args.max_steps] if args.max_steps else all_steps
    print(
        f"steps={len(steps)} candidates={sum(len(s['cands']) for s in steps)} "
        f"model={env['LLM_MODEL']} decision_cards={len(cards)} base_cards={len(base_map)} "
        f"workers={args.workers} arms={ARMS}",
        flush=True,
    )

    out_path = REVIEW / args.out
    lock = threading.Lock()
    log_path = REVIEW / "ab_base_card_llm.jsonl"
    clients: dict[int, LLMClient] = {}

    def get_client() -> LLMClient:
        tid = threading.get_ident()
        with lock:
            if tid not in clients:
                clients[tid] = LLMClient(env, log_path)
            return clients[tid]

    def one_step(s: dict) -> dict:
        res = {}
        for arm in ARMS:
            user = build_payload(arm, s, parents, cards, base_map)
            try:
                parsed, _ = get_client().chat_json(system, user)
                judged = normalize_judgments(parsed, {c["technique_id"] for c in s["cands"]})
            except Exception as e:  # noqa: BLE001
                with lock:
                    print(f"FAIL {s['step_id']}|{arm}: {str(e)[:160]}", flush=True)
                judged = {}
            res[arm] = {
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
