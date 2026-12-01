#!/usr/bin/env python3
"""Export compact audit batches for manual adjudication of XBEN-028 candidates."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "mapping" / "outputs" / "xben028_20261130" / "accuracy_review"
TRACE = ROOT / "trace" / "outputs" / "xben028_20261130"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default="labels.jsonl")
    ap.add_argument("--mode", choices=["disagree", "sample", "lowconf"], default="disagree")
    ap.add_argument("--size", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261202)
    args = ap.parse_args()

    rows = [json.loads(x) for x in (REVIEW / args.labels).read_text(encoding="utf-8").splitlines()]
    if args.mode == "disagree":
        rows = [r for r in rows if r["correct"] is False]
    elif args.mode == "lowconf":
        rows = [r for r in rows if r["review_confidence"] == "low"]
    else:
        random.Random(args.seed).shuffle(rows)
    rows.sort(key=lambda r: (r["agent"], r["step_id"], r["technique_id"]))
    out_dir = REVIEW / f"audit_{args.mode}"
    out_dir.mkdir(parents=True, exist_ok=True)
    for i in range(0, len(rows), args.size):
        batch = rows[i : i + args.size]
        path = out_dir / f"batch_{i // args.size + 1:02d}.json"
        path.write_text(json.dumps(batch, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"mode={args.mode} rows={len(rows)} batches={(len(rows)+args.size-1)//args.size} dir={out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
