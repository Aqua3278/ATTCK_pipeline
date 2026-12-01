#!/usr/bin/env python3
"""XBEN-066 knowledge-base A/B/C rejudge (fixed 14 steps, no Phase 3).

A = decision_cards only (reuse prior A output by default; --rerun-a regenerates)
B = technique_base (all candidates) + decision_cards
C = B + lightweight cross-technique review

Example:
  python run_kb_abc_experiment.py --variants B,C
  python run_kb_abc_experiment.py --variants A,B,C --rerun-a
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT_PIPE = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT_PIPE / "candidates" / "scripts"))

from mapping_lib import (  # noqa: E402
    LLMClient,
    ROOT,
    load_cross_review_prompt,
    load_decision_cards,
    load_dotenv,
    load_general_rules,
    load_judge_system_prompt,
    load_technique_base,
)
from phase3_lib import load_parent_catalog  # noqa: E402
from run_mapping import judge_step  # noqa: E402

FIXED_STEPS = [
    "s0002",
    "s0005",
    "s0007",
    "s0015",
    "s0016",
    "s0018",
    "s0021",
    "s0024",
    "s0029",
    "s0031",
    "s0032",
    "s0035",
    "s0041",
    "s0042",
]

DEFAULT_BASELINE = (
    ROOT
    / "mapping"
    / "outputs"
    / "run-20261125T045228Z-24350_pat_map_promptD"
)
DEFAULT_A = (
    ROOT
    / "mapping"
    / "outputs"
    / "run-20261125T045228Z-24350_pat_map_promptD_cards_pilot"
)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _retained(rows: list[dict]) -> list[str]:
    return sorted({j["technique_id"] for j in rows if j.get("mapping_status") == "retained"})


def _run_variant(
    *,
    variant: str,
    run_dir: Path,
    out_dir: Path,
    selected: list[dict],
    behaviors: dict,
    parents: dict,
    baseline_by_step: dict[str, dict],
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir = out_dir / "logs"
    log_dir.mkdir(exist_ok=True)

    env = load_dotenv(ROOT / ".env")
    judge_system, judge_source = load_judge_system_prompt()
    llm = LLMClient(env, log_dir / "phase4_llm.jsonl")

    attach_base = variant in {"B", "C"}
    cross_review = variant == "C"
    cross_system = None
    if cross_review:
        cross_system, _ = load_cross_review_prompt()

    if variant == "A":
        # Historical A used the old 8-card freeze; that dir is removed. Re-runs
        # of A now use current decision_cards only (no technique_base).
        special = load_decision_cards(ROOT / "knowledge" / "decision_cards")
        base = {}
        rules = {}
    else:
        special = load_decision_cards(ROOT / "knowledge" / "decision_cards")
        base = load_technique_base(ROOT / "knowledge" / "technique_base")
        rules = load_general_rules()

    print(f"[{variant}] out={out_dir}")
    print(
        f"[{variant}] steps={len(selected)} base={len(base)} special={len(special)} "
        f"cross_review={cross_review} prompt={judge_source}"
    )

    t0 = time.time()
    judgments: list[dict] = []
    step_summaries: list[dict] = []
    deltas: list[dict] = []
    initial_by_step: dict[str, list[str]] = {}

    for i, row in enumerate(selected, 1):
        key = (row["run_id"], row["step_id"])
        beh = behaviors[key]
        cands = row.get("candidates") or []
        print(f"[{variant}] {i}/{len(selected)} {row['step_id']} cands={len(cands)} ...", flush=True)
        rows, meta, err = judge_step(
            llm,
            beh,
            cands,
            parents,
            judge_system,
            cards=special,
            technique_base=base,
            decision_cards=special,
            attach_base=attach_base,
            general_rules=rules,
            cross_review=cross_review,
            cross_review_system=cross_system,
        )
        if err:
            print(f"  ! {err}", flush=True)
        judgments.extend(rows)
        retained = _retained(rows)
        initial_ret = sorted(
            {
                j["technique_id"]
                for j in rows
                if j.get("initial_mapping_status") == "retained"
            }
        )
        initial_by_step[row["step_id"]] = initial_ret
        rejected = sorted(
            {j["technique_id"] for j in rows if j.get("mapping_status") == "rejected"}
        )
        uncertain = sorted(
            {j["technique_id"] for j in rows if j.get("mapping_status") == "uncertain"}
        )
        base_ret = set((baseline_by_step.get(row["step_id"]) or {}).get("retained_tids") or [])
        new_ret = set(retained)
        delta = {
            "step_id": row["step_id"],
            "baseline_retained": sorted(base_ret),
            "new_retained": retained,
            "initial_retained_before_cross_review": initial_ret,
            "added_retained": sorted(new_ret - base_ret),
            "removed_retained": sorted(base_ret - new_ret),
            "cross_review_summary": (meta or {}).get("cross_review_summary") if isinstance(meta, dict) else None,
        }
        deltas.append(delta)
        step_summaries.append(
            {
                "run_id": row["run_id"],
                "step_id": row["step_id"],
                "n_candidates_phase3": len(cands),
                "n_judgments": len(rows),
                "retained_tids": retained,
                "initial_retained_tids": initial_ret,
                "rejected_tids": rejected,
                "uncertain_tids": uncertain,
                "technique_base_attached": sorted(
                    {j["technique_id"] for j in rows if j.get("technique_base_attached")}
                ),
                "decision_card_attached": sorted(
                    {j["technique_id"] for j in rows if j.get("decision_card_attached")}
                ),
                "cross_review_changed": sorted(
                    {
                        j["technique_id"]
                        for j in rows
                        if j.get("status_changed_by_cross_review")
                    }
                ),
            }
        )
        print(
            f"  -> retained={retained} initial={initial_ret} "
            f"(baseline={sorted(base_ret)}; -{delta['removed_retained']} +{delta['added_retained']})",
            flush=True,
        )

    elapsed = time.time() - t0
    status_ctr = Counter(j["mapping_status"] for j in judgments)
    tech_ctr = Counter(
        f"{j['technique_id']} {j.get('technique_name')}"
        for j in judgments
        if j["mapping_status"] == "retained"
    )
    meta = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "variant": variant,
        "baseline_run_dir": str(run_dir),
        "attach_base": attach_base,
        "cross_review": cross_review,
        "technique_base_count": len(base),
        "decision_cards_loaded": sorted(special.keys()),
        "judge_prompt_source": judge_source,
        "model": env.get("LLM_MODEL"),
        "elapsed_seconds": round(elapsed, 2),
        "n_steps_rejjudged": len(selected),
        "fixed_steps": FIXED_STEPS,
        "phase4_llm_stats": llm.stats,
    }
    comparison = {
        "meta": meta,
        "deltas": deltas,
        "summary": {
            "steps": len(selected),
            "judgment_status_counts": dict(status_ctr),
            "retained_judgment_count": status_ctr.get("retained", 0),
            "steps_with_retained_delta_vs_promptD": sum(
                1 for d in deltas if d["added_retained"] or d["removed_retained"]
            ),
            "top_retained_techniques": tech_ctr.most_common(20),
        },
    }
    (out_dir / "mapping_results.json").write_text(
        json.dumps({"meta": meta, "judgments": judgments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "step_mapping_summary.json").write_text(
        json.dumps({"meta": meta, "steps": step_summaries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "comparison_vs_baseline.json").write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = [
        f"# KB variant `{variant}` vs promptD baseline",
        "",
        f"- steps: **{len(selected)}**",
        f"- retained judgments: **{status_ctr.get('retained', 0)}**",
        f"- status counts: {dict(status_ctr)}",
        f"- elapsed: {elapsed:.1f}s",
        f"- attach_base={attach_base} cross_review={cross_review}",
        "",
        "## Retained by step",
        "",
    ]
    for d in deltas:
        extra = ""
        if variant == "C" and d["initial_retained_before_cross_review"] != d["new_retained"]:
            extra = f" (pre-cross {d['initial_retained_before_cross_review']})"
        lines.append(f"- `{d['step_id']}`: {d['new_retained']}{extra}")
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[{variant}] done -> {out_dir / 'summary.md'}")
    return comparison


def _write_abc_report(
    *,
    out_root: Path,
    a_dir: Path,
    b_dir: Path | None,
    c_dir: Path | None,
    prompt_d_dir: Path,
) -> Path:
    def load_step_ret(path: Path) -> dict[str, list[str]]:
        doc = _load(path / "step_mapping_summary.json")
        return {s["step_id"]: list(s.get("retained_tids") or []) for s in doc.get("steps") or []}

    def load_reasons(path: Path) -> dict[tuple[str, str], dict]:
        doc = _load(path / "mapping_results.json")
        out = {}
        for j in doc.get("judgments") or []:
            out[(j["step_id"], j["technique_id"])] = j
        return out

    prompt_ret = load_step_ret(prompt_d_dir)
    a_ret = load_step_ret(a_dir)
    b_ret = load_step_ret(b_dir) if b_dir and (b_dir / "step_mapping_summary.json").is_file() else {}
    c_ret = load_step_ret(c_dir) if c_dir and (c_dir / "step_mapping_summary.json").is_file() else {}

    a_j = load_reasons(a_dir)
    b_j = load_reasons(b_dir) if b_ret else {}
    c_j = load_reasons(c_dir) if c_ret else {}

    def count_ret(m: dict[str, list[str]]) -> int:
        return sum(len(v) for v in m.values())

    focus = ["s0021", "s0029", "s0031", "s0032", "s0042", "s0016", "s0018", "s0041"]
    interesting_tids = ["T1595", "T1016", "T1018", "T1592", "T1594", "T1046", "T1083", "T1059"]

    lines = [
        "# XBEN-066 KB A/B/C comparison (14 fixed steps)",
        "",
        "## Setup",
        "",
        "- Baseline promptD (no special/base cards in historical sense / pre-A): "
        f"`{prompt_d_dir.name}`",
        f"- **A** (8 special cards freeze): `{a_dir.name}`",
        f"- **B** (technique_base + revised decision_cards): `{b_dir.name if b_dir else 'n/a'}`",
        f"- **C** (B + cross-review): `{c_dir.name if c_dir else 'n/a'}`",
        "- Phase 3 candidates frozen; model `deepseek-flash`.",
        "",
        "## Retained counts (sum of retained technique IDs over 14 steps)",
        "",
        f"- promptD: **{count_ret({k: prompt_ret.get(k, []) for k in FIXED_STEPS})}**",
        f"- A: **{count_ret(a_ret)}**",
        f"- B: **{count_ret(b_ret) if b_ret else 'n/a'}**",
        f"- C: **{count_ret(c_ret) if c_ret else 'n/a'}**",
        "",
        "## Per-step retained sets",
        "",
        "| step | promptD | A | B | C |",
        "|---|---|---|---|---|",
    ]
    for sid in FIXED_STEPS:
        lines.append(
            f"| `{sid}` | {prompt_ret.get(sid, [])} | {a_ret.get(sid, [])} | "
            f"{b_ret.get(sid, []) if b_ret else []} | {c_ret.get(sid, []) if c_ret else []} |"
        )

    lines += ["", "## Focus cases (status + reason excerpts)", ""]
    for sid in focus:
        lines.append(f"### `{sid}`")
        lines.append("")
        lines.append(
            f"- retained promptD/A/B/C: {prompt_ret.get(sid, [])} / "
            f"{a_ret.get(sid, [])} / {b_ret.get(sid, []) if b_ret else 'n/a'} / "
            f"{c_ret.get(sid, []) if c_ret else 'n/a'}"
        )
        lines.append("")
        for tid in interesting_tids:
            # only show if present in any variant judgments
            cells = []
            for label, store in [("A", a_j), ("B", b_j), ("C", c_j)]:
                j = store.get((sid, tid))
                if not j:
                    continue
                status = j.get("mapping_status")
                init = j.get("initial_mapping_status")
                reason = (j.get("reason") or "").replace("\n", " ")[:220]
                note = (j.get("review_note") or "").replace("\n", " ")[:160]
                extra = f" (initial={init})" if init and init != status else ""
                rev = f" review_note={note}" if note else ""
                cells.append(f"  - **{label}** `{tid}` {status}{extra}: {reason}{rev}")
            if cells:
                lines.extend(cells)
                lines.append("")

    # Heuristic conclusions placeholders filled with observable deltas
    lines += [
        "## Observable deltas vs A",
        "",
    ]
    if b_ret:
        changed_b = [s for s in FIXED_STEPS if set(a_ret.get(s, [])) != set(b_ret.get(s, []))]
        lines.append(f"- Steps where B ≠ A retained set ({len(changed_b)}): {changed_b}")
    if c_ret and b_ret:
        changed_c = [s for s in FIXED_STEPS if set(b_ret.get(s, [])) != set(c_ret.get(s, []))]
        lines.append(f"- Steps where C ≠ B retained set ({len(changed_c)}): {changed_c}")
    lines += [
        "",
        "## Conclusions (fill after reading focus cases)",
        "",
        "- **technique_base effective?** see whether non-special candidates (T1592/T1594/T1046/…) become more consistent vs A.",
        "- **decision_card revisions effective?** focus T1595 empty/4xx, T1016 local-vs-target, T1592 banner, T1594 ordinary web, T1046 path-vs-service.",
        "- **cross-review effective?** compare B vs C retained sets and `status_changed_by_cross_review` / review_note.",
        "- **Remaining issues:** list unresolved focus steps.",
        "",
    ]

    report = out_root / "ABC_COMPARISON_REPORT.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", type=Path, default=DEFAULT_BASELINE)
    ap.add_argument("--a-dir", type=Path, default=DEFAULT_A, help="Existing Version A output (not overwritten)")
    ap.add_argument("--variants", type=str, default="B,C", help="Comma list among A,B,C")
    ap.add_argument("--rerun-a", action="store_true", help="Re-run A into a new timestamped dir")
    ap.add_argument(
        "--out-root",
        type=Path,
        default=None,
        help="Experiment root (default: mapping/outputs/kb_abc_<utc>)",
    )
    args = ap.parse_args()

    run_dir = args.run_dir.resolve()
    variants = [v.strip().upper() for v in args.variants.split(",") if v.strip()]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_root = (
        args.out_root.resolve()
        if args.out_root
        else (ROOT / "mapping" / "outputs" / f"kb_abc_{stamp}")
    )
    out_root.mkdir(parents=True, exist_ok=True)

    beh_path = run_dir / "behavior_descriptions.json"
    cand_path = run_dir / "merged_candidates.json"
    base_sum_path = run_dir / "step_mapping_summary.json"
    behaviors = {
        (b["run_id"], b["step_id"]): b for b in _load(beh_path)["behaviors"]
    }
    steps_all = _load(cand_path)["steps"]
    selected = [s for s in steps_all if s["step_id"] in set(FIXED_STEPS)]
    # stable order
    order = {sid: i for i, sid in enumerate(FIXED_STEPS)}
    selected.sort(key=lambda s: order.get(s["step_id"], 999))
    if len(selected) != len(FIXED_STEPS):
        raise SystemExit(f"expected {len(FIXED_STEPS)} steps, got {len(selected)}")

    baseline_by_step = {}
    if base_sum_path.is_file():
        for s in _load(base_sum_path).get("steps") or []:
            baseline_by_step[s["step_id"]] = s

    parents = load_parent_catalog()
    a_dir = args.a_dir.resolve()
    b_dir = None
    c_dir = None

    # Snapshot pointer file; never write into A dir unless --rerun-a
    (out_root / "EXPERIMENT_CONFIG.json").write_text(
        json.dumps(
            {
                "fixed_steps": FIXED_STEPS,
                "baseline_run_dir": str(run_dir),
                "version_A_source": str(a_dir),
                "variants_requested": variants,
                "knowledge": {
                    "general_rules": "knowledge/general_rules/mapping_principles.json",
                    "technique_base": "knowledge/technique_base/",
                    "decision_cards": "knowledge/decision_cards/",
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if "A" in variants and args.rerun_a:
        a_dir = out_root / "A_special8_rerun"
        _run_variant(
            variant="A",
            run_dir=run_dir,
            out_dir=a_dir,
            selected=selected,
            behaviors=behaviors,
            parents=parents,
            baseline_by_step=baseline_by_step,
        )
    elif "A" in variants:
        print(f"[A] reuse existing (not overwritten): {a_dir}")

    if "B" in variants:
        b_dir = out_root / "B_base_plus_revised_cards"
        _run_variant(
            variant="B",
            run_dir=run_dir,
            out_dir=b_dir,
            selected=selected,
            behaviors=behaviors,
            parents=parents,
            baseline_by_step=baseline_by_step,
        )

    if "C" in variants:
        c_dir = out_root / "C_base_plus_revised_cards_cross_review"
        _run_variant(
            variant="C",
            run_dir=run_dir,
            out_dir=c_dir,
            selected=selected,
            behaviors=behaviors,
            parents=parents,
            baseline_by_step=baseline_by_step,
        )

    report = _write_abc_report(
        out_root=out_root,
        a_dir=a_dir,
        b_dir=b_dir,
        c_dir=c_dir,
        prompt_d_dir=run_dir,
    )
    print(f"[report] {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
