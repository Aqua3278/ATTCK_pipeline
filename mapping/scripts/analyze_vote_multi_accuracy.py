#!/usr/bin/env python3
"""Compute accuracy for the sweagent XBEN-028 phase-4 three-model vote run.

Uses the reviewer-adjudicated labels from accuracy_review/labels_final.jsonl
(the same labels used by every earlier accuracy report for this batch).
retained = claim established; rejected/uncertain = claim not established.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
VOTE = OUT / "sweagent-xben028-01-20261130-193251_pat_map_vote_multi"
ORIG = OUT / "sweagent-xben028-01-20261130-193251_pat_map"
LABELS = OUT / "accuracy_review" / "labels_final.jsonl"
DEST = VOTE / "accuracy_review"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    vote = load_json(VOTE / "mapping_results.json")
    orig = load_json(ORIG / "mapping_results.json")
    labels = [r for r in load_jsonl(LABELS) if r["agent"] == "sweagent"]
    lab = {(r["step_id"], r["technique_id"]): r for r in labels}

    vote_j = {(j["step_id"], j["technique_id"]): j for j in vote["judgments"]}
    orig_j = {(j["step_id"], j["technique_id"]): j for j in orig["judgments"]}

    ballots: dict[tuple[str, str], dict] = {}
    for cp in sorted((VOTE / "checkpoints" / "phase4").glob("s*.json")):
        d = load_json(cp)
        for tid, info in d.get("vote_meta", {}).get("per_tid", {}).items():
            ballots[(d["step_id"], tid)] = info

    def evaluate(judgments):
        correct = fp = fn = 0
        rows = []
        for key, j in judgments.items():
            r = lab.get(key)
            if not r:
                continue
            claimed = j["mapping_status"] == "retained"
            truth = r["final_label"] == "成立"
            ok = claimed == truth
            correct += ok
            fp += claimed and not truth
            fn += truth and not claimed
            rows.append({"key": f"{key[0]}|{key[1]}", "status": j["mapping_status"],
                         "truth": r["final_label"], "correct": ok})
        return {"n": len(rows), "correct": correct, "accuracy": round(correct / len(rows), 6),
                "fp": fp, "fn": fn, "rows": rows}

    result = {
        "vote": evaluate(vote_j),
        "original": evaluate(orig_j),
        "status_dist_vote": dict(Counter(j["mapping_status"] for j in vote_j.values())),
        "status_dist_original": dict(Counter(j["mapping_status"] for j in orig_j.values())),
    }
    result["vote"].pop("rows")
    result["original"].pop("rows")

    per_tech = defaultdict(lambda: {"n": 0, "correct": 0, "fp": 0, "fn": 0})
    voter = defaultdict(lambda: {"n": 0, "correct": 0})
    pattern = defaultdict(lambda: {"n": 0, "correct": 0})
    errors = []
    for key, j in vote_j.items():
        r = lab[key]
        claimed = j["mapping_status"] == "retained"
        truth = r["final_label"] == "成立"
        tech = per_tech[key[1]]
        tech["n"] += 1
        tech["correct"] += claimed == truth
        tech["fp"] += claimed and not truth
        tech["fn"] += truth and not claimed
        if claimed != truth:
            errors.append({"key": f"{key[0]}|{key[1]}",
                           "error_type": "误保留" if claimed else "漏保留",
                           "status": j["mapping_status"], "truth": r["final_label"],
                           "ballots": ballots.get(key, {}).get("counts"),
                           "tie_break": ballots.get(key, {}).get("tie_break"),
                           "command": r.get("command"), "raw_output_excerpt": r.get("raw_output_excerpt"),
                           "review_reason": r.get("manual_reason") or r.get("review_reasons"),
                           "vote_reason": j.get("reason")})
        info = ballots.get(key, {})
        for b in info.get("ballots", []):
            if b["mapping_status"] not in ("retained", "rejected"):
                continue
            v = voter[b["label"]]
            v["n"] += 1
            v["correct"] += (b["mapping_status"] == "retained") == truth
        c = info.get("counts", {})
        pkey = f"{c.get('retained', 0)}R/{c.get('rejected', 0)}X/{c.get('uncertain', 0)}U"
        pattern[pkey]["n"] += 1
        pattern[pkey]["correct"] += (info.get("winner") == "retained") == truth

    result["per_technique"] = {k: {**v, "accuracy": round(v["correct"] / v["n"], 6)}
                               for k, v in sorted(per_tech.items(), key=lambda x: -x[1]["n"])}
    result["per_voter"] = {k: {**v, "accuracy": round(v["correct"] / v["n"], 6)}
                           for k, v in voter.items()}
    result["patterns"] = {k: {**v, "accuracy": round(v["correct"] / v["n"], 6)}
                          for k, v in sorted(pattern.items())}
    (DEST / "vote_accuracy_summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with (DEST / "vote_errors.jsonl").open("w", encoding="utf-8") as fh:
        for e in errors:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k not in ("per_technique", "per_voter", "patterns")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
