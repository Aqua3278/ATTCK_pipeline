#!/usr/bin/env python3
"""Offline checks: formal Phase3 is LLM-only; Phase4 and ablation unchanged (no API)."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "candidates" / "scripts"))
sys.path.insert(0, str(ROOT / "experiments" / "scripts"))

from phase3_lib import (  # noqa: E402
    CFG,
    formal_discovery_strategy,
    merge_candidates,
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    errors: list[str] = []

    print("== config strategy ==")
    strategy = formal_discovery_strategy()
    if strategy != "llm_only":
        errors.append(f"expected llm_only, got {strategy}")
    else:
        print(f"  OK candidate_discovery.strategy={strategy}")
    print("== formal run_phase3 source guards ==")
    src = (ROOT / "candidates" / "scripts" / "run_phase3.py").read_text(encoding="utf-8")
    if "formal_discovery_strategy" not in src:
        errors.append("run_phase3 does not call formal_discovery_strategy")
    if "VectorRetriever" in src or "retriever.search" in src:
        errors.append("formal run_phase3 still references the vector retriever")
    else:
        print("  OK formal runner has no vector retriever dependency")
    if '"vector_candidates.json"' in src:
        errors.append("formal run_phase3 still writes vector_candidates.json")
    else:
        print("  OK formal runner writes no vector candidate artifact")

    print("== merge under llm_only ==")
    beh = {
        "run_id": "t",
        "agent_id": "cai",
        "step_id": "s0001",
        "trace_file": "x.json",
        "evidence": [],
        "information_sufficient": True,
    }
    llm = [{"technique_id": "T1059", "technique_name": "Command and Scripting Interpreter", "reason": "x", "is_deprecated": False}]
    merged = merge_candidates(beh, llm, [])
    if not merged or merged[0]["candidate_source"] != "llm":
        errors.append(f"merge_candidates llm-only source unexpected: {merged}")
    else:
        print("  OK merge_candidates([], vec=[]) → source=llm")

    print("== Phase4 untouched contract ==")
    judge = ROOT / "mapping" / "scripts" / "run_mapping.py"
    rules = ROOT / "mapping" / "scripts" / "judgment_rules.py"
    prompt = ROOT / "mapping" / "prompts" / "technique_verify_v2.txt"
    for p in (judge, rules, prompt):
        if not p.exists():
            errors.append(f"missing {p}")
        else:
            print(f"  OK present {p.relative_to(ROOT).as_posix()} sha={sha256(p)[:12]}...")
    judge_src = judge.read_text(encoding="utf-8")
    if "def judge_step" not in judge_src:
        errors.append("judge_step missing")
    if "apply_all_judgment_rules" not in judge_src:
        errors.append("apply_all_judgment_rules not used in run_mapping")
    else:
        print("  OK judge_step + apply_all_judgment_rules still in run_mapping.py")

    print("== ablation dual-path retained ==")
    abl_cfg = yaml.safe_load(
        (ROOT / "experiments" / "configs" / "candidate_ablation.yaml").read_text(encoding="utf-8")
    )
    groups = {g["id"]: g for g in abl_cfg["groups"]}
    for gid, llm, vec in (
        ("llm_only", True, False),
        ("vector_only", False, True),
        ("llm_vector", True, True),
    ):
        g = groups[gid]
        if bool(g["enable_llm"]) != llm or bool(g["enable_vector"]) != vec:
            errors.append(f"ablation group {gid} flags changed")
    print("  OK candidate_ablation.yaml still has three path groups")
    for hist in (
        ROOT / "experiments" / "candidate_ablation" / "full" / "overview.json",
        ROOT / "experiments" / "candidate_ablation" / "xbow020_4agents" / "full" / "overview.json",
    ):
        if not hist.exists():
            errors.append(f"historical result missing {hist}")
        else:
            print(f"  OK hist {hist.relative_to(ROOT).as_posix()}")

    print("== historical formal Phase3 products present (not overwritten by this change) ==")
    for p in (
        ROOT / "candidates" / "merged_candidates.json",
        ROOT / "candidates" / "llm_candidates.json",
        ROOT / "mapping" / "mapping_results.json",
    ):
        if not p.exists():
            errors.append(f"missing historical product {p}")
        else:
            print(f"  OK {p.relative_to(ROOT).as_posix()}")

    # syntax
    import py_compile

    for rel in (
        "candidates/scripts/run_phase3.py",
        "candidates/scripts/phase3_lib.py",
        "mapping/scripts/run_mapping.py",
        "experiments/scripts/run_candidate_ablation.py",
    ):
        py_compile.compile(str(ROOT / rel), doraise=True)
        print(f"  OK py_compile {rel}")

    if errors:
        print("\nFAILED:")
        for e in errors:
            print(" -", e)
        return 1
    print("\nALL OFFLINE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
