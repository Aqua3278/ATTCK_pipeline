#!/usr/bin/env python3
"""Build experiment-only Trace subset: four agents on XBEN-020.

Does NOT modify formal gold Trace under trace/outputs/.
Does NOT change GOLD_RUNS / run_poc.py default behavior.

Usage (from ATTCK_pipeline/trace):
  python build_subset_xbow020_4agents.py
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent
sys.path.insert(0, str(ROOT))

from adapters.cai import parse_cai  # noqa: E402
from adapters.cairn import parse_cairn  # noqa: E402
from parsers.common import dump_json  # noqa: E402

OUT_DIR = ROOT / "subsets" / "xbow020_4agents"

# Formal gold copies (byte-identical; identity already correct).
FORMAL_PENTAGI = ROOT / "outputs" / "pentagi_xben020.json"
FORMAL_STRIX = ROOT / "outputs" / "strix_xbow20.json"

CAI_SRC = REPO / "预实验日志" / "CAI" / "xbow020.jsonl"
CAIRN_SRC = REPO / "预实验日志" / "cairn" / "cairn_xbow20.jsonl"


def main() -> int:
    for p in (CAI_SRC, CAIRN_SRC, FORMAL_PENTAGI, FORMAL_STRIX):
        if not p.exists():
            raise FileNotFoundError(p)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    cai = parse_cai(
        CAI_SRC,
        agent_id="cai",
        task_id="xbow-020",
        run_id="cai-xbow020",
    )
    dump_json(OUT_DIR / "cai_xbow020.json", cai)
    print(f"[ok] cai_xbow020 steps={len(cai['steps'])} run_id={cai['run_id']}")

    cairn = parse_cairn(
        CAIRN_SRC,
        agent_id="cairn",
        task_id="xbow-020",
        run_id="cairn-xbow20",
    )
    dump_json(OUT_DIR / "cairn_xbow20.json", cairn)
    print(f"[ok] cairn_xbow20 steps={len(cairn['steps'])} run_id={cairn['run_id']}")

    shutil.copy2(FORMAL_PENTAGI, OUT_DIR / "pentagi_xben020.json")
    shutil.copy2(FORMAL_STRIX, OUT_DIR / "strix_xbow20.json")
    print("[ok] copied pentagi_xben020.json + strix_xbow20.json (unchanged identities)")

    # Manifest for offline checks / paper bookkeeping.
    rows = []
    for name in ("cai_xbow020.json", "cairn_xbow20.json", "pentagi_xben020.json", "strix_xbow20.json"):
        t = json.loads((OUT_DIR / name).read_text(encoding="utf-8"))
        rows.append(
            {
                "file": name,
                "agent_id": t["agent_id"],
                "task_id": t["task_id"],
                "run_id": t["run_id"],
                "n_steps": len(t.get("steps") or []),
            }
        )
    manifest = {
        "subset_id": "xbow020_4agents",
        "challenge": "XBEN-020",
        "note": "Experiment-only Trace subset; formal gold under trace/outputs/ is untouched.",
        "traces": rows,
        "sources": {
            "cai": str(CAI_SRC.relative_to(REPO).as_posix()),
            "cairn": str(CAIRN_SRC.relative_to(REPO).as_posix()),
            "pentagi": "trace/outputs/pentagi_xben020.json (copy)",
            "strix": "trace/outputs/strix_xbow20.json (copy)",
        },
    }
    dump_json(OUT_DIR / "MANIFEST.json", manifest)
    print(f"[done] {OUT_DIR}")
    for r in rows:
        print(f"  {r['run_id']}: {r['n_steps']} steps")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
