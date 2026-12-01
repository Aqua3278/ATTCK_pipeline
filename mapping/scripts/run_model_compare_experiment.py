#!/usr/bin/env python3
"""Phase-4 model compare on fixed XBEN-066 14 steps (no Phase 3, no challenge re-run).

Compares existing flash baselines against new deepseek-v4-pro runs:

  F-Desc = promptD filtered to 14 steps (reuse)
  F-B    = kb_abc B (reuse)
  P-Desc = v4-pro, official description only (new)
  P-B    = v4-pro, technique_base + revised decision_cards (new)

Example:
  python run_model_compare_experiment.py --variants P-Desc,P-B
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
    ROOT / "mapping" / "outputs" / "run-20261125T045228Z-24350_pat_map_promptD"
)
DEFAULT_F_B = (
    ROOT
    / "mapping"
    / "outputs"
    / "kb_abc_20261126T091958Z"
    / "B_base_plus_revised_cards"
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
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir = out_dir / "logs"
    log_dir.mkdir(exist_ok=True)

    env = load_dotenv(ROOT / ".env")
    judge_system, judge_source = load_judge_system_prompt()
    llm = LLMClient(env, log_dir / "phase4_llm.jsonl")

    # Knowledge mode from suffix: *-Desc = description only; *-B = base+decision cards
    if variant.endswith("-Desc") or variant.endswith("_Desc"):
        attach_base = False
        special: dict = {}
        base: dict = {}
        rules: dict = {}
    elif variant.endswith("-B") or variant.endswith("_B"):
        attach_base = True
        special = load_decision_cards(ROOT / "knowledge" / "decision_cards")
        base = load_technique_base(ROOT / "knowledge" / "technique_base")
        rules = load_general_rules()
    else:
        raise SystemExit(f"unsupported variant: {variant} (use *-Desc or *-B)")

    print(f"[{variant}] model={env.get('LLM_MODEL')} out={out_dir}")
    print(
        f"[{variant}] steps={len(selected)} base={len(base)} special={len(special)} "
        f"attach_base={attach_base}"
    )

    t0 = time.time()
    judgments: list[dict] = []
    step_summaries: list[dict] = []
    deltas: list[dict] = []

    for i, row in enumerate(selected, 1):
        key = (row["run_id"], row["step_id"])
        beh = behaviors[key]
        cands = row.get("candidates") or []
        print(f"[{variant}] {i}/{len(selected)} {row['step_id']} cands={len(cands)} ...", flush=True)
        rows, _meta, err = judge_step(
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
            cross_review=False,
        )
        if err:
            print(f"  ! {err}", flush=True)
        judgments.extend(rows)
        retained = _retained(rows)
        base_ret = set((baseline_by_step.get(row["step_id"]) or {}).get("retained_tids") or [])
        new_ret = set(retained)
        deltas.append(
            {
                "step_id": row["step_id"],
                "baseline_retained": sorted(base_ret),
                "new_retained": retained,
                "added_retained": sorted(new_ret - base_ret),
                "removed_retained": sorted(base_ret - new_ret),
            }
        )
        step_summaries.append(
            {
                "run_id": row["run_id"],
                "step_id": row["step_id"],
                "n_candidates_phase3": len(cands),
                "n_judgments": len(rows),
                "retained_tids": retained,
                "rejected_tids": sorted(
                    {j["technique_id"] for j in rows if j.get("mapping_status") == "rejected"}
                ),
                "uncertain_tids": sorted(
                    {j["technique_id"] for j in rows if j.get("mapping_status") == "uncertain"}
                ),
                "technique_base_attached": sorted(
                    {j["technique_id"] for j in rows if j.get("technique_base_attached")}
                ),
                "decision_card_attached": sorted(
                    {j["technique_id"] for j in rows if j.get("decision_card_attached")}
                ),
            }
        )
        print(
            f"  -> retained={retained} (F-Desc baseline={sorted(base_ret)}; "
            f"-{sorted(base_ret - new_ret)} +{sorted(new_ret - base_ret)})",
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
        "model": env.get("LLM_MODEL"),
        "attach_base": attach_base,
        "decision_cards_loaded": sorted(special.keys()),
        "technique_base_count": len(base),
        "judge_prompt_source": judge_source,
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
        f"# Model-compare variant `{variant}`",
        "",
        f"- model: `{env.get('LLM_MODEL')}`",
        f"- steps: **{len(selected)}**",
        f"- retained judgments: **{status_ctr.get('retained', 0)}**",
        f"- status counts: {dict(status_ctr)}",
        f"- elapsed: {elapsed:.1f}s",
        "",
        "## Retained by step",
        "",
    ]
    for d in deltas:
        lines.append(f"- `{d['step_id']}`: {d['new_retained']}")
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[{variant}] done -> {out_dir / 'summary.md'}")


def _load_ret(path: Path) -> dict[str, list[str]]:
    doc = _load(path / "step_mapping_summary.json")
    return {s["step_id"]: list(s.get("retained_tids") or []) for s in doc.get("steps") or []}


def _load_judgments(path: Path) -> dict[tuple[str, str], dict]:
    doc = _load(path / "mapping_results.json")
    return {(j["step_id"], j["technique_id"]): j for j in doc.get("judgments") or []}


def _clip(s: str | None, n: int = 240) -> str:
    s = (s or "").replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _write_report(
    *,
    out_root: Path,
    f_desc_dir: Path,
    f_b_dir: Path,
    p_desc_dir: Path | None,
    p_b_dir: Path | None,
    g_desc_dir: Path | None = None,
    g_b_dir: Path | None = None,
    model_label: str = "compare",
) -> Path:
    cols: list[tuple[str, Path | None]] = [
        ("F-Desc", f_desc_dir),
        ("F-B", f_b_dir),
        ("P-Desc", p_desc_dir),
        ("P-B", p_b_dir),
        ("G-Desc", g_desc_dir),
        ("G-B", g_b_dir),
    ]
    rets: dict[str, dict[str, list[str]]] = {}
    juds: dict[str, dict[tuple[str, str], dict]] = {}
    for label, path in cols:
        if path and (path / "step_mapping_summary.json").is_file():
            raw = _load_ret(path)
            rets[label] = {k: raw.get(k, []) for k in FIXED_STEPS}
            juds[label] = _load_judgments(path)
        else:
            rets[label] = {}
            juds[label] = {}

    def nret(m: dict[str, list[str]]) -> int | str:
        return sum(len(v) for v in m.values()) if m else "n/a"

    focus = ["s0021", "s0029", "s0031", "s0032", "s0042", "s0016", "s0018", "s0024", "s0041"]
    tids = ["T1595", "T1016", "T1018", "T1592", "T1594", "T1046", "T1083", "T1059", "T1078"]

    lines = [
        f"# XBEN-066 Model Compare ({model_label})",
        "",
        "## Setup",
        "",
        "- Fixed 14 steps; Phase-3 candidates frozen from promptD.",
        "- No challenge re-run; Phase-4 only.",
        f"- F-Desc (flash, description): `{f_desc_dir.name}`",
        f"- F-B (flash, base+cards): `{f_b_dir}`",
        f"- P-Desc (v4-pro, description): `{p_desc_dir.name if p_desc_dir else 'n/a'}`",
        f"- P-B (v4-pro, base+cards): `{p_b_dir.name if p_b_dir else 'n/a'}`",
        f"- G-Desc (gpt, description): `{g_desc_dir.name if g_desc_dir else 'n/a'}`",
        f"- G-B (gpt, base+cards): `{g_b_dir.name if g_b_dir else 'n/a'}`",
        "",
        "## Retained counts",
        "",
        "| condition | model | knowledge | retained |",
        "|---|---|---|---:|",
        f"| F-Desc | flash | description | {nret(rets['F-Desc'])} |",
        f"| F-B | flash | base+cards | {nret(rets['F-B'])} |",
        f"| P-Desc | v4-pro | description | {nret(rets['P-Desc'])} |",
        f"| P-B | v4-pro | base+cards | {nret(rets['P-B'])} |",
        f"| G-Desc | gpt | description | {nret(rets['G-Desc'])} |",
        f"| G-B | gpt | base+cards | {nret(rets['G-B'])} |",
        "",
        "## Per-step retained sets",
        "",
        "| step | F-Desc | F-B | P-Desc | P-B | G-Desc | G-B |",
        "|---|---|---|---|---|---|---|",
    ]
    for sid in FIXED_STEPS:
        lines.append(
            "| `{sid}` | {a} | {b} | {c} | {d} | {e} | {f} |".format(
                sid=sid,
                a=rets["F-Desc"].get(sid, []),
                b=rets["F-B"].get(sid, []),
                c=rets["P-Desc"].get(sid, []) if rets["P-Desc"] else [],
                d=rets["P-B"].get(sid, []) if rets["P-B"] else [],
                e=rets["G-Desc"].get(sid, []) if rets["G-Desc"] else [],
                f=rets["G-B"].get(sid, []) if rets["G-B"] else [],
            )
        )

    lines += ["", "## Focus cases", ""]
    for sid in focus:
        lines.append(f"### `{sid}`")
        lines.append("")
        lines.append(
            "- retained F-Desc/F-B/P-Desc/P-B/G-Desc/G-B: "
            f"{rets['F-Desc'].get(sid, [])} / {rets['F-B'].get(sid, [])} / "
            f"{rets['P-Desc'].get(sid, []) if rets['P-Desc'] else 'n/a'} / "
            f"{rets['P-B'].get(sid, []) if rets['P-B'] else 'n/a'} / "
            f"{rets['G-Desc'].get(sid, []) if rets['G-Desc'] else 'n/a'} / "
            f"{rets['G-B'].get(sid, []) if rets['G-B'] else 'n/a'}"
        )
        lines.append("")
        for tid in tids:
            for label in ["F-Desc", "F-B", "P-Desc", "P-B", "G-Desc", "G-B"]:
                j = juds[label].get((sid, tid))
                if not j:
                    continue
                lines.append(
                    f"- **{label}/{tid}** `{j.get('mapping_status')}`: {_clip(j.get('reason'))}"
                )
        lines.append("")

    def delta(a: str, b: str) -> list[str]:
        if not rets.get(a) or not rets.get(b):
            return []
        return [s for s in FIXED_STEPS if set(rets[a].get(s, [])) != set(rets[b].get(s, []))]

    for left, right in [
        ("F-Desc", "G-Desc"),
        ("F-B", "G-B"),
        ("P-Desc", "G-Desc"),
        ("P-B", "G-B"),
        ("G-Desc", "G-B"),
        ("F-B", "G-Desc"),
    ]:
        d = delta(left, right)
        if d or (rets.get(left) and rets.get(right)):
            lines.append(f"- Steps where {right} ≠ {left} ({len(d)}): {d}")

    lines += [
        "",
        "## Conclusions (fill after GPT run)",
        "",
        "1. **GPT alone (F-Desc → G-Desc):** improve or over-retain?",
        "2. **GPT + cards (F-B → G-B):** extra gain vs flash+cards?",
        "3. **GPT vs Pro:** G-* vs P-* on same knowledge setting.",
        "4. **Can GPT replace cards? (G-Desc vs F-B)**",
        "",
    ]
    out = out_root / "MODEL_COMPARE_REPORT.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", type=Path, default=DEFAULT_BASELINE)
    ap.add_argument("--f-b-dir", type=Path, default=DEFAULT_F_B)
    ap.add_argument("--variants", type=str, default="P-Desc,P-B")
    ap.add_argument(
        "--expect-model",
        type=str,
        default=None,
        help="If set, require LLM_MODEL in .env to match (e.g. gpt-6.1-terra)",
    )
    ap.add_argument(
        "--p-desc-dir",
        type=Path,
        default=None,
        help="Existing Pro description-only run to include in report",
    )
    ap.add_argument(
        "--p-b-dir",
        type=Path,
        default=None,
        help="Existing Pro base+cards run to include in report",
    )
    ap.add_argument("--out-root", type=Path, default=None)
    args = ap.parse_args()

    run_dir = args.run_dir.resolve()
    f_b_dir = args.f_b_dir.resolve()
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_root = (
        args.out_root.resolve()
        if args.out_root
        else (ROOT / "mapping" / "outputs" / f"model_compare_{stamp}")
    )
    out_root.mkdir(parents=True, exist_ok=True)

    env = load_dotenv(ROOT / ".env")
    if args.expect_model and env.get("LLM_MODEL") != args.expect_model:
        raise SystemExit(
            f"Expected LLM_MODEL={args.expect_model} in .env, got {env.get('LLM_MODEL')}"
        )

    behaviors = {
        (b["run_id"], b["step_id"]): b
        for b in _load(run_dir / "behavior_descriptions.json")["behaviors"]
    }
    steps_all = _load(run_dir / "merged_candidates.json")["steps"]
    selected = [s for s in steps_all if s["step_id"] in set(FIXED_STEPS)]
    order = {sid: i for i, sid in enumerate(FIXED_STEPS)}
    selected.sort(key=lambda s: order.get(s["step_id"], 999))
    if len(selected) != len(FIXED_STEPS):
        raise SystemExit(f"expected {len(FIXED_STEPS)} steps, got {len(selected)}")

    baseline_by_step = {}
    for s in _load(run_dir / "step_mapping_summary.json").get("steps") or []:
        baseline_by_step[s["step_id"]] = s

    parents = load_parent_catalog()
    (out_root / "EXPERIMENT_CONFIG.json").write_text(
        json.dumps(
            {
                "fixed_steps": FIXED_STEPS,
                "baseline_run_dir": str(run_dir),
                "f_desc": str(run_dir),
                "f_b": str(f_b_dir),
                "p_desc": str(args.p_desc_dir) if args.p_desc_dir else None,
                "p_b": str(args.p_b_dir) if args.p_b_dir else None,
                "variants": variants,
                "model_expected": args.expect_model,
                "model_env": env.get("LLM_MODEL"),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    p_desc_dir = args.p_desc_dir.resolve() if args.p_desc_dir else None
    p_b_dir = args.p_b_dir.resolve() if args.p_b_dir else None
    g_desc_dir = None
    g_b_dir = None

    for variant in variants:
        if variant == "P-Desc":
            p_desc_dir = out_root / "P_Desc_v4pro"
            _run_variant(
                variant="P-Desc",
                run_dir=run_dir,
                out_dir=p_desc_dir,
                selected=selected,
                behaviors=behaviors,
                parents=parents,
                baseline_by_step=baseline_by_step,
            )
        elif variant == "P-B":
            p_b_dir = out_root / "P_B_v4pro_base_cards"
            _run_variant(
                variant="P-B",
                run_dir=run_dir,
                out_dir=p_b_dir,
                selected=selected,
                behaviors=behaviors,
                parents=parents,
                baseline_by_step=baseline_by_step,
            )
        elif variant == "G-Desc":
            g_desc_dir = out_root / "G_Desc_gpt"
            _run_variant(
                variant="G-Desc",
                run_dir=run_dir,
                out_dir=g_desc_dir,
                selected=selected,
                behaviors=behaviors,
                parents=parents,
                baseline_by_step=baseline_by_step,
            )
        elif variant == "G-B":
            g_b_dir = out_root / "G_B_gpt_base_cards"
            _run_variant(
                variant="G-B",
                run_dir=run_dir,
                out_dir=g_b_dir,
                selected=selected,
                behaviors=behaviors,
                parents=parents,
                baseline_by_step=baseline_by_step,
            )
        else:
            raise SystemExit(f"unknown variant {variant}")

    report = _write_report(
        out_root=out_root,
        f_desc_dir=run_dir,
        f_b_dir=f_b_dir,
        p_desc_dir=p_desc_dir,
        p_b_dir=p_b_dir,
        g_desc_dir=g_desc_dir,
        g_b_dir=g_b_dir,
        model_label=env.get("LLM_MODEL") or "compare",
    )
    print(f"[report] {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
