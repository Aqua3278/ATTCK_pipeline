#!/usr/bin/env python3
"""G-Ctx: GPT, no knowledge cards, enriched ±1 step neighbor context.

Compares against existing G-Desc (thin/default neighbors).

Example:
  python run_gctx_experiment.py
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT_PIPE = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT_PIPE / "candidates" / "scripts"))

from mapping_lib import (  # noqa: E402
    LLMClient,
    ROOT,
    truncate,
    load_dotenv,
    load_judge_system_prompt,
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
DEFAULT_G_DESC = (
    ROOT
    / "mapping"
    / "outputs"
    / "model_compare_20261130T140653Z"
    / "G_Desc_gpt"
)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _retained(rows: list[dict]) -> list[str]:
    return sorted({j["technique_id"] for j in rows if j.get("mapping_status") == "retained"})


def enrich_neighbors(
    beh: dict,
    by_seq: dict[int, dict],
    *,
    cmd_max: int = 1200,
    out_max: int = 1200,
) -> dict:
    """Return a shallow-copied behavior with thickened ±1 sequence neighbors."""
    out = deepcopy(beh)
    seq = beh.get("sequence")
    if not isinstance(seq, int):
        # fall back: try parse from step_id like s0021
        sid = str(beh.get("step_id") or "")
        if sid.startswith("s") and sid[1:].isdigit():
            seq = int(sid[1:])
        else:
            out["context_neighbors"] = []
            out["context_neighbors_mode"] = "rich_unavailable"
            return out

    rich = []
    for nseq, relation in ((seq - 1, "previous"), (seq + 1, "next")):
        nb = by_seq.get(nseq)
        if not nb:
            continue
        rich.append(
            {
                "relation": relation,
                "step_id": nb.get("step_id"),
                "sequence": nb.get("sequence"),
                "tool_name": nb.get("tool_name"),
                "command": truncate(nb.get("command"), cmd_max),
                "raw_output_excerpt": truncate(nb.get("raw_output_excerpt"), out_max),
                "execution_status": nb.get("execution_status"),
                "note": "Context only. NOT direct evidence for the current step.",
            }
        )
    out["context_neighbors"] = rich
    out["context_neighbors_mode"] = "rich_plus_minus_1"
    return out


def _write_report(
    *,
    out_dir: Path,
    g_desc_dir: Path,
    g_ctx_dir: Path,
) -> Path:
    def load_ret(path: Path) -> dict[str, list[str]]:
        doc = _load(path / "step_mapping_summary.json")
        return {s["step_id"]: list(s.get("retained_tids") or []) for s in doc.get("steps") or []}

    def load_j(path: Path) -> dict[tuple[str, str], dict]:
        doc = _load(path / "mapping_results.json")
        return {(j["step_id"], j["technique_id"]): j for j in doc.get("judgments") or []}

    def clip(s: str | None, n: int = 220) -> str:
        s = (s or "").replace("\n", " ").strip()
        return s if len(s) <= n else s[: n - 1] + "…"

    gd = {k: load_ret(g_desc_dir).get(k, []) for k in FIXED_STEPS}
    gc = {k: load_ret(g_ctx_dir).get(k, []) for k in FIXED_STEPS}
    jgd, jgc = load_j(g_desc_dir), load_j(g_ctx_dir)

    def nret(m):
        return sum(len(v) for v in m.values())

    changed = [s for s in FIXED_STEPS if set(gd[s]) != set(gc[s])]
    focus = ["s0021", "s0029", "s0031", "s0032", "s0042", "s0016", "s0018", "s0024", "s0005", "s0015"]
    tids = ["T1595", "T1016", "T1018", "T1592", "T1594", "T1046", "T1083", "T1059", "T1078"]

    lines = [
        "# G-Desc vs G-Ctx (GPT, no cards, rich ±1 neighbors)",
        "",
        "## Setup",
        "",
        "- Model: gpt-6.1-terra",
        "- Knowledge cards: none",
        "- G-Desc: default/thin neighbors (existing run)",
        "- G-Ctx: enriched previous+next step command/output excerpts",
        f"- G-Desc dir: `{g_desc_dir}`",
        f"- G-Ctx dir: `{g_ctx_dir}`",
        "",
        "## Retained counts",
        "",
        f"- G-Desc: **{nret(gd)}**",
        f"- G-Ctx: **{nret(gc)}**",
        f"- Steps changed: **{len(changed)}** → {changed}",
        "",
        "## Per-step retained",
        "",
        "| step | G-Desc | G-Ctx |",
        "|---|---|---|",
    ]
    for sid in FIXED_STEPS:
        mark = " *" if sid in changed else ""
        lines.append(f"| `{sid}`{mark} | {gd[sid]} | {gc[sid]} |")

    lines += ["", "## Focus cases", ""]
    for sid in focus:
        lines.append(f"### `{sid}`")
        lines.append("")
        lines.append(f"- retained G-Desc/G-Ctx: {gd[sid]} / {gc[sid]}")
        lines.append("")
        for tid in tids:
            for label, store in [("G-Desc", jgd), ("G-Ctx", jgc)]:
                j = store.get((sid, tid))
                if not j:
                    continue
                lines.append(
                    f"- **{label}/{tid}** `{j.get('mapping_status')}`: {clip(j.get('reason'))}"
                )
        lines.append("")

    lines += [
        "## Conclusions",
        "",
        "1. Did rich ±1 context change retained sets materially?",
        "2. Did it fix prior G-Desc mistakes without importing neighbor behaviors?",
        "3. Any new over-retention attributable to neighbor leakage?",
        "",
    ]
    out = out_dir / "GCTX_COMPARISON_REPORT.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", type=Path, default=DEFAULT_BASELINE)
    ap.add_argument("--g-desc-dir", type=Path, default=DEFAULT_G_DESC)
    ap.add_argument("--out-root", type=Path, default=None)
    ap.add_argument("--cmd-max", type=int, default=1200)
    ap.add_argument("--out-max", type=int, default=1200)
    args = ap.parse_args()

    run_dir = args.run_dir.resolve()
    g_desc_dir = args.g_desc_dir.resolve()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_root = (
        args.out_root.resolve()
        if args.out_root
        else (ROOT / "mapping" / "outputs" / f"gctx_{stamp}")
    )
    out_dir = out_root / "G_Ctx_gpt_rich_neighbors"
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir = out_dir / "logs"
    log_dir.mkdir(exist_ok=True)

    env = load_dotenv(ROOT / ".env")
    if env.get("LLM_MODEL") != "gpt-6.1-terra":
        raise SystemExit(
            f"Expected LLM_MODEL=gpt-6.1-terra, got {env.get('LLM_MODEL')}"
        )

    behaviors_list = _load(run_dir / "behavior_descriptions.json")["behaviors"]
    # Index all behaviors by sequence for ±1 lookup (not only the 14 selected).
    by_seq: dict[int, dict] = {}
    for b in behaviors_list:
        seq = b.get("sequence")
        if isinstance(seq, int):
            by_seq[seq] = b
        else:
            sid = str(b.get("step_id") or "")
            if sid.startswith("s") and sid[1:].isdigit():
                by_seq[int(sid[1:])] = b

    behaviors = {(b["run_id"], b["step_id"]): b for b in behaviors_list}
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
    judge_system, judge_source = load_judge_system_prompt()
    # Reinforce neighbor non-evidence rule for this experiment only.
    judge_system = (
        judge_system
        + "\n\n================================================================\n"
        + "F. RICH NEIGHBOR CONTEXT (THIS EXPERIMENT)\n"
        + "================================================================\n"
        + "Each step may include thickened previous/next neighbor command and output.\n"
        + "Neighbors are CONTEXT ONLY to situate the current step in the workflow.\n"
        + "Do NOT retain a technique for the current step solely because a neighbor\n"
        + "performed related behavior. supporting_evidence must still come from THIS\n"
        + "step's command/parameters/raw output.\n"
    )

    llm = LLMClient(env, log_dir / "phase4_llm.jsonl")
    print(f"[G-Ctx] model={env.get('LLM_MODEL')} out={out_dir}")
    print(f"[G-Ctx] steps={len(selected)} rich_neighbors=±1 prompt={judge_source}")

    (out_root / "EXPERIMENT_CONFIG.json").write_text(
        json.dumps(
            {
                "variant": "G-Ctx",
                "model": env.get("LLM_MODEL"),
                "knowledge_cards": False,
                "neighbor_mode": "rich_plus_minus_1",
                "cmd_max": args.cmd_max,
                "out_max": args.out_max,
                "baseline_run_dir": str(run_dir),
                "g_desc_dir": str(g_desc_dir),
                "fixed_steps": FIXED_STEPS,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    t0 = time.time()
    judgments: list[dict] = []
    step_summaries: list[dict] = []
    deltas: list[dict] = []
    neighbor_stats = []

    for i, row in enumerate(selected, 1):
        key = (row["run_id"], row["step_id"])
        beh0 = behaviors[key]
        beh = enrich_neighbors(
            beh0, by_seq, cmd_max=args.cmd_max, out_max=args.out_max
        )
        neighbor_stats.append(
            {
                "step_id": row["step_id"],
                "n_neighbors": len(beh.get("context_neighbors") or []),
                "neighbor_ids": [n.get("step_id") for n in (beh.get("context_neighbors") or [])],
            }
        )
        cands = row.get("candidates") or []
        print(
            f"[G-Ctx] {i}/{len(selected)} {row['step_id']} "
            f"cands={len(cands)} neighbors={neighbor_stats[-1]['neighbor_ids']} ...",
            flush=True,
        )
        rows, _meta, err = judge_step(
            llm,
            beh,
            cands,
            parents,
            judge_system,
            cards={},  # no knowledge cards
            technique_base={},
            decision_cards={},
            attach_base=False,
            general_rules={},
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
                "promptD_retained": sorted(base_ret),
                "g_ctx_retained": retained,
                "added_vs_promptD": sorted(new_ret - base_ret),
                "removed_vs_promptD": sorted(base_ret - new_ret),
                "neighbors": neighbor_stats[-1]["neighbor_ids"],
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
                "context_neighbors_mode": beh.get("context_neighbors_mode"),
                "context_neighbor_ids": neighbor_stats[-1]["neighbor_ids"],
            }
        )
        print(f"  -> retained={retained}", flush=True)

    elapsed = time.time() - t0
    status_ctr = Counter(j["mapping_status"] for j in judgments)
    meta = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "variant": "G-Ctx",
        "model": env.get("LLM_MODEL"),
        "attach_base": False,
        "decision_cards_loaded": [],
        "neighbor_mode": "rich_plus_minus_1",
        "judge_prompt_source": judge_source,
        "elapsed_seconds": round(elapsed, 2),
        "n_steps_rejjudged": len(selected),
        "fixed_steps": FIXED_STEPS,
        "neighbor_stats": neighbor_stats,
        "phase4_llm_stats": llm.stats,
    }
    (out_dir / "mapping_results.json").write_text(
        json.dumps({"meta": meta, "judgments": judgments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "step_mapping_summary.json").write_text(
        json.dumps({"meta": meta, "steps": step_summaries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "comparison_vs_promptD.json").write_text(
        json.dumps({"meta": meta, "deltas": deltas, "status_counts": dict(status_ctr)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / "summary.md").write_text(
        "\n".join(
            [
                "# G-Ctx summary",
                "",
                f"- model: `{env.get('LLM_MODEL')}`",
                f"- retained judgments: **{status_ctr.get('retained', 0)}**",
                f"- status counts: {dict(status_ctr)}",
                f"- elapsed: {elapsed:.1f}s",
                "",
                "## Retained by step",
                "",
                *[f"- `{d['step_id']}`: {d['g_ctx_retained']} (neighbors={d['neighbors']})" for d in deltas],
                "",
            ]
        ),
        encoding="utf-8",
    )

    report = _write_report(out_dir=out_root, g_desc_dir=g_desc_dir, g_ctx_dir=out_dir)
    print(f"[G-Ctx] done -> {out_dir / 'summary.md'}")
    print(f"[report] {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
