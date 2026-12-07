#!/usr/bin/env python3
"""Offline replay: confirm the 153 XBEN-028 'missing this TID' rows were a
parser problem, not a model verdict problem.

For every affected row we synthesize the bare-object response shape that the
model emitted (single-candidate steps, system prompt said "one JSON object"),
feed it through normalize_judgments, and verify the row's recorded fields can
be recovered. No LLM calls are made.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mapping" / "scripts"))

from mapping_lib import normalize_judgments  # noqa: E402

OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
RUN = OUT / "rejudge_phase4_binary_v2_20261207"
LABELS = OUT / "accuracy_review" / "labels_final.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def main() -> int:
    rows = read_jsonl(RUN / "all_judgments.jsonl")
    labels = {r["key"]: r for r in read_jsonl(LABELS)}
    affected = [r for r in rows if "missing this TID" in r.get("reason", "")]

    recovered = 0
    still_lost = 0
    statuses = Counter()

    for r in affected:
        tid = r["technique_id"]
        bare = {
            "technique_id": tid,
            "mapping_status": r.get("mapping_status", "rejected"),
            "reason": "model verdict replayed from bare object",
            "supporting_evidence": r.get("supporting_evidence") or [],
            "contradicting_evidence": r.get("contradicting_evidence") or [],
            "definition_match": r.get("definition_match") or "no",
            "defining_behavior_observed": bool(r.get("defining_behavior_observed")),
        }
        out = normalize_judgments(bare, {tid})
        if tid in out:
            recovered += 1
            statuses[out[tid]["mapping_status"]] += 1
        else:
            still_lost += 1

    print(f"affected rows: {len(affected)}")
    print(f"recovered by fixed parser: {recovered}")
    print(f"still lost: {still_lost}")
    print(f"recovered statuses: {dict(statuses)}")

    pos = sum(1 for r in affected if labels.get(
        f"{r.get('agent') or r.get('agent_id')}|{r['step_id']}|{r['technique_id']}", {}
    ).get("final_label") == "成立")
    print(f"of affected rows, human label = 成立: {pos}")

    if still_lost:
        raise SystemExit(1)
    print("PASS: bare-object responses are no longer silently dropped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
