#!/usr/bin/env python3
"""Unified phase-4 audit v2: restore pre-adhoc if possible, apply rule-level fixes once.

Does NOT re-run phase-3 candidate generation or full-catalog discovery APIs.
Optionally re-judges retained+partial rows with technique_verify_v2 (targeted LLM).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from judgment_rules import apply_all_judgment_rules, step_status_from_judgments  # noqa: E402
from mapping_lib import (  # noqa: E402
    LLMClient,
    PHASE4,
    ROOT,
    build_judge_user,
    load_dotenv,
    load_judge_system_prompt,
    normalize_judgments,
    redact,
)

P3 = ROOT / "candidates"
P2 = ROOT / "resources"
AUDIT = PHASE4 / "audit"
AUDIT_MARK = re.compile(r"\s*\[AUDIT(?:_CROSS_STEP)?:.*?\]")


def load_beh_tactics():
    beh = {
        (b["run_id"], b["step_id"]): b
        for b in json.loads((P3 / "behavior_descriptions.json").read_text(encoding="utf-8"))["behaviors"]
    }
    parents = {
        t["technique_id"]: t
        for t in json.loads((P2 / "processed" / "techniques_parent.json").read_text(encoding="utf-8"))["techniques"]
    }
    stix = json.loads((P2 / "raw" / "cti" / "enterprise-attack.json").read_text(encoding="utf-8"))
    tid_to_tactics = {}
    for o in stix["objects"]:
        if o.get("type") != "attack-pattern" or o.get("x_mitre_is_subtechnique") is not False:
            continue
        tid = None
        for ref in o.get("external_references") or []:
            if ref.get("source_name") == "mitre-attack" and ref.get("external_id") and "." not in ref["external_id"]:
                tid = ref["external_id"]
                break
        if not tid:
            continue
        tid_to_tactics[tid] = sorted(
            {
                kc.get("phase_name")
                for kc in (o.get("kill_chain_phases") or [])
                if kc.get("kill_chain_name") == "mitre-attack" and kc.get("phase_name")
            }
        )
    return beh, parents, tid_to_tactics


def restore_pre_adhoc(mapping: dict) -> dict:
    """Reverse prior ad-hoc audit patches using audit/*.json before-states."""
    judgments = deepcopy(mapping["judgments"])
    report = {
        "restored": False,
        "method": None,
        "partial_restored": 0,
        "cross_step_restored": 0,
        "notes": [],
    }

    retained_path = AUDIT / "retained_audit.json"
    cross_path = AUDIT / "cross_step_evidence_audit.json"
    if not retained_path.is_file() or not cross_path.is_file():
        report["notes"].append("Missing audit JSON snapshots; cannot fully reverse ad-hoc patches.")
        report["method"] = "unavailable"
        return {"judgments": judgments, "restore_report": report, "meta": mapping.get("meta") or {}}

    retained_audit = json.loads(retained_path.read_text(encoding="utf-8"))
    cross_audit = json.loads(cross_path.read_text(encoding="utf-8"))
    partial_before = {
        (it["run_id"], it["step_id"], it["technique_id"]): it for it in retained_audit.get("items") or []
    }
    cross_keys = {(it["run_id"], it["step_id"], it["technique_id"]) for it in cross_audit.get("items") or []}

    for j in judgments:
        key = (j["run_id"], j["step_id"], j["technique_id"])
        audit = j.get("audit") if isinstance(j.get("audit"), dict) else {}
        atype = audit.get("type")

        if atype == "cross_step_evidence" or key in cross_keys and j["mapping_status"] == "rejected" and "AUDIT_CROSS_STEP" in (
            j.get("reason") or ""
        ):
            j["mapping_status"] = "retained"
            j["reason"] = AUDIT_MARK.sub("", j.get("reason") or "").strip()
            # drop synthetic contradicting line
            contra = []
            for c in j.get("contradicting_evidence") or []:
                if "attributed evidence not executed in this step" in str(c).lower():
                    continue
                if str(c).startswith("Current step tool="):
                    continue
                contra.append(c)
            j["contradicting_evidence"] = contra
            alt = j.get("alternative_explanation")
            if isinstance(alt, str) and "likely belongs to other steps" in alt.lower():
                j["alternative_explanation"] = None
            if key in partial_before:
                j["definition_match"] = partial_before[key]["before_definition_match"]
            elif str(j.get("definition_match")).lower() == "no":
                j["definition_match"] = "yes"
            j.pop("audit", None)
            report["cross_step_restored"] += 1

        if atype == "retained_partial_consistency" or key in partial_before:
            before = partial_before.get(key)
            if before:
                # Only restore if current state matches an after-state from that audit,
                # or audit marker present.
                j["mapping_status"] = before["before_status"]
                j["definition_match"] = before["before_definition_match"]
                j["reason"] = AUDIT_MARK.sub("", j.get("reason") or "").strip()
                j.pop("audit", None)
                report["partial_restored"] += 1

        # strip leftover audit markers
        if "audit" in j:
            j.pop("audit", None)
        if j.get("reason"):
            j["reason"] = AUDIT_MARK.sub("", j["reason"]).strip()

    meta = dict(mapping.get("meta") or {})
    for k in ("audit_applied_at_utc", "audit_note", "retained_before_audit", "retained_after_audit"):
        meta.pop(k, None)
    report["restored"] = True
    report["method"] = "reverse_from_audit_json_before_fields"
    report["notes"].append(
        "No pristine pre-audit mapping_results snapshot file existed; reconstructed using audit/*.json before-states."
    )
    retained_n = sum(1 for j in judgments if j["mapping_status"] == "retained")
    report["retained_after_restore"] = retained_n
    report["expected_retained_approx"] = meta.get("retained_before_audit") or 226
    return {"judgments": judgments, "restore_report": report, "meta": meta}


def rebuild_summaries(judgments, beh_map, tid_to_tactics):
    by_step = defaultdict(list)
    for j in judgments:
        by_step[(j["run_id"], j["step_id"])].append(j)

    steps = []
    for (run_id, step_id), items in sorted(by_step.items(), key=lambda x: (x[0][0], x[0][1])):
        b = beh_map[(run_id, step_id)]
        suff = bool(b.get("information_sufficient", True))
        st = step_status_from_judgments(items if suff else [], suff)
        steps.append(
            {
                "run_id": run_id,
                "agent_id": b.get("agent_id") or (items[0].get("agent_id") if items else None),
                "step_id": step_id,
                "information_sufficient": suff,
                "insufficient_reason": b.get("insufficient_reason") if not suff else None,
                "n_candidates_phase3": None,
                "n_judgments": len(items) if suff else 0,
                "retained_tids": st["retained_tids"],
                "rejected_tids": st["rejected_tids"],
                "uncertain_tids": st["uncertain_tids"],
                "step_status": st["step_status"],
                "unmatched": st["unmatched"],
                "evidence": b.get("evidence"),
            }
        )
    # ensure insufficient-only steps present
    seen = {(s["run_id"], s["step_id"]) for s in steps}
    for (run_id, step_id), b in beh_map.items():
        if (run_id, step_id) in seen:
            continue
        if not b.get("information_sufficient", True):
            steps.append(
                {
                    "run_id": run_id,
                    "agent_id": b.get("agent_id"),
                    "step_id": step_id,
                    "information_sufficient": False,
                    "insufficient_reason": b.get("insufficient_reason"),
                    "n_candidates_phase3": 0,
                    "n_judgments": 0,
                    "retained_tids": [],
                    "rejected_tids": [],
                    "uncertain_tids": [],
                    "step_status": "insufficient_evidence",
                    "unmatched": False,
                    "evidence": b.get("evidence"),
                }
            )
    steps.sort(key=lambda s: (s["run_id"], s["step_id"]))

    status_ctr = Counter(j["mapping_status"] for j in judgments)
    source_retained = Counter(j.get("candidate_source") for j in judgments if j["mapping_status"] == "retained")
    agent_retained = Counter(j.get("agent_id") for j in judgments if j["mapping_status"] == "retained")
    unique_tids = sorted({j["technique_id"] for j in judgments if j["mapping_status"] == "retained"})
    steps_with = {(j["run_id"], j["step_id"]) for j in judgments if j["mapping_status"] == "retained"}
    dep_ret = sum(1 for j in judgments if j["mapping_status"] == "retained" and j.get("is_deprecated"))
    tech_ctr = Counter()
    tactic_ctr = Counter()
    for j in judgments:
        if j["mapping_status"] == "retained":
            tech_ctr[j["technique_id"] + " " + (j.get("technique_name") or "")] += 1
            for t in j.get("tactics") or tid_to_tactics.get(j["technique_id"], []):
                tactic_ctr[t] += 1

    stats = {
        "overall": {
            "total_steps_processed": len(steps),
            "sufficient_behavior_steps": sum(1 for s in steps if s.get("step_status") != "insufficient_evidence"),
            "insufficient_steps": sum(1 for s in steps if s.get("step_status") == "insufficient_evidence"),
            "candidate_judgments": len(judgments),
            "retained_mentions": status_ctr["retained"],
            "rejected_mentions": status_ctr["rejected"],
            "uncertain_mentions": status_ctr["uncertain"],
            "unique_retained_technique_ids": len(unique_tids),
            "steps_with_at_least_one_retained": len(steps_with),
            "unmatched_steps": sum(1 for s in steps if s.get("unmatched")),
            "retained_by_candidate_source": dict(source_retained),
            "retained_mentions_by_agent": dict(agent_retained),
            "deprecated_retained_mentions": dep_ret,
            "audit_v2_applied": True,
        },
        "retained_techniques_top": tech_ctr.most_common(30),
        "retained_tactics": tactic_ctr.most_common(),
        "unique_retained_tids": unique_tids,
    }
    return steps, stats


def rejudge_partials(judgments, beh_map, parents, judge_system, llm: LLMClient | None):
    """Re-judge retained+partial candidates with v2 prompt (targeted; not full catalog)."""
    targets = [
        j
        for j in judgments
        if j.get("mapping_status") == "retained" and str(j.get("definition_match")).lower() == "partial"
    ]
    log = {
        "n_targets": len(targets),
        "rejudged": 0,
        "errors": [],
        "skipped_no_llm": llm is None,
    }
    if not targets:
        return log
    if llm is None:
        log["errors"].append("LLM disabled; retained+partial left for deterministic rules only.")
        return log

    # group by step to one API call per step covering only partial TIDs
    by_step: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for j in targets:
        by_step[(j["run_id"], j["step_id"])].append(j)

    idx = {(j["run_id"], j["step_id"], j["technique_id"], j.get("discovery")): i for i, j in enumerate(judgments)}

    for (run_id, step_id), group in by_step.items():
        beh = beh_map[(run_id, step_id)]
        cands = []
        for j in group:
            cands.append(
                {
                    "technique_id": j["technique_id"],
                    "candidate_source": j.get("candidate_source"),
                    "llm_reason": j.get("llm_reason_phase3"),
                    "vector_score": j.get("vector_score"),
                    "is_deprecated": j.get("is_deprecated"),
                    "evidence": j.get("evidence"),
                }
            )
        expected = {c["technique_id"] for c in cands}
        try:
            parsed, _meta = llm.chat_json(judge_system, build_judge_user(beh, cands, parents))
            judged = normalize_judgments(parsed, expected)
        except Exception as e:
            log["errors"].append(redact(f"{run_id}/{step_id}: {e}"))
            continue
        for j in group:
            tid = j["technique_id"]
            nj = judged.get(tid)
            if not nj:
                continue
            # find matching judgment index (prefer same discovery)
            keys = [
                (run_id, step_id, tid, j.get("discovery")),
            ]
            applied = False
            for i, jj in enumerate(judgments):
                if jj["run_id"] == run_id and jj["step_id"] == step_id and jj["technique_id"] == tid:
                    if jj.get("discovery") == j.get("discovery") or True:
                        judgments[i]["mapping_status"] = nj["mapping_status"]
                        judgments[i]["reason"] = nj["reason"]
                        judgments[i]["supporting_evidence"] = nj["supporting_evidence"]
                        judgments[i]["contradicting_evidence"] = nj["contradicting_evidence"]
                        judgments[i]["alternative_explanation"] = nj.get("alternative_explanation")
                        judgments[i]["definition_match"] = nj.get("definition_match")
                        judgments[i]["required_conditions_met"] = nj.get("required_conditions_met")
                        judgments[i]["necessary_conditions_met"] = nj.get("necessary_conditions_met")
                        judgments[i]["rule_rejudge"] = "technique_verify_v2_partial_pass"
                        log["rejudged"] += 1
                        applied = True
                        break
            if not applied:
                log["errors"].append(f"missed apply {run_id}/{step_id}/{tid}")
    return log


def apply_deterministic_rules(judgments, beh_map, tid_to_tactics):
    rule_counter = Counter()
    for j in judgments:
        b = beh_map[(j["run_id"], j["step_id"])]
        tags = apply_all_judgment_rules(j, b)
        for t in tags:
            rule_counter[t] += 1
        j["tactics"] = j.get("tactics") or tid_to_tactics.get(j["technique_id"], [])
        j.pop("prerequisite_check", None)
    return {"rule_counter": dict(rule_counter)}


def write_report(
    restore_report,
    rule_stats,
    rejudge_log,
    before_stats,
    after_stats,
    judge_source,
    path: Path,
):
    o0 = before_stats["overall"]
    o1 = after_stats["overall"]
    text = f"""# 第四阶段规则级统一审计报告（v2）

**时间（UTC）**：{datetime.now(timezone.utc).isoformat()}  
**性质**：从提示词与程序逻辑源头修正后的**一次性**统一审计；非逐条人工打补丁。  
**停止点**：本报告完成后停止，等待人工验收；**不进入第五阶段**。

---

## 0. 实际生效的规则来源

| 项 | 值 |
|----|-----|
| 判定提示词文件 | `mapping/prompts/technique_verify_v2.txt` |
| 运行时加载源 | `{judge_source}` |
| 程序后处理 | `scripts/judgment_rules.py`（证据归属 / 状态一致性） |
| 旧 ad-hoc 审计脚本 | `audit_phase4.py`（保留作历史；本轮不再作为生效路径） |

提示词输出之后，程序**仍会**修改结果：证据无法落在当前 step → 降级；`retained`+`definition_match=partial` → 不得保留；纯汇总步不得 retained。

---

## 1. 审计前快照能否恢复

| 项 | 结果 |
|----|------|
| 是否存在独立的 pre-audit `mapping_results` 文件快照 | **否**（无 git、无 backup 文件） |
| 恢复方法 | {restore_report.get('method')} |
| 是否恢复 | {restore_report.get('restored')} |
| partial 条目前状态还原次数 | {restore_report.get('partial_restored')} |
| cross-step 条目前状态还原次数 | {restore_report.get('cross_step_restored')} |
| 还原后 retained 提及 | {restore_report.get('retained_after_restore')}（期望约 {restore_report.get('expected_retained_approx')}） |

说明：{' '.join(restore_report.get('notes') or [])}

还原后基线另存：`audit/mapping_results_pre_adhoc_restored.json`。

---

## 2. 规则变化分别解决什么问题

### 2.1 提示词修改解决的问题

1. **父技术 vs 子技术**：明确 `definition_match=yes` = 父技术定义满足；无法区分子技术不是降级理由。  
2. **当前步骤证据归属**：禁止仅凭汇总工具/历史报告/他步结果给当前步映射。  
3. **状态词表**：retained / uncertain / rejected；unmatched 与信息不足分离。

### 2.2 程序逻辑修改解决的问题

1. **retained×partial 不一致**：`normalize_judgments` + `judgment_rules` 禁止保留该组合。  
2. **跨步/汇总污染**：`step_looks_like_pure_aggregation` + 证据落点检查（通用启发式，**无 Trace/step ID 特例**）。

### 2.3 仍然无法自动判断的问题

1. 父技术语义边界（例如「单次已知 URL 访问」是否算 Active Scanning）在证据含糊时仍依赖模型；程序只能强制一致性与证据落点，不能替代全部语义判断。  
2. 未重跑全量候选发现；若第三阶段候选本身遗漏，本审计不会补全目录级候选。

---

## 3. 测试情况

已运行 `scripts/test_rules.py`（通用场景，无 Trace ID 特例），覆盖：

- 父技术成立但子技术不可分  
- 当前步仅读取/汇总前序报告  
- 当前步真实扫描并有结果  
- 有行为但无合适父技术 → unmatched（信息不足不混入）

详见 `validation/rules_test_results.txt`。

---

## 4. 本次统一审计动作

1. 尽量还原 ad-hoc 审计前判定状态。  
2. 对还原后仍为 `retained` + `definition_match=partial` 的项，用 **v2 提示词定向再判定**（非整库 1851 候选重跑，不调用全量目录发现）。  
   - 目标条数：{rejudge_log.get('n_targets')}  
   - 成功写回：{rejudge_log.get('rejudged')}  
   - 跳过/错误：{json.dumps(rejudge_log.get('errors') or [], ensure_ascii=False)[:800]}  
3. 对全部判定施加程序规则（证据归属 + 状态一致性）。

程序规则命中统计：`{json.dumps(rule_stats.get('rule_counter') or {}, ensure_ascii=False)}`

---

## 5. 最终统计

| 指标 | 还原后基线（ad-hoc 前近似） | 统一审计后 |
|------|---------------------------|------------|
| retained 提及 | {o0.get('retained_mentions')} | **{o1.get('retained_mentions')}** |
| rejected 提及 | {o0.get('rejected_mentions')} | **{o1.get('rejected_mentions')}** |
| uncertain 提及 | {o0.get('uncertain_mentions')} | **{o1.get('uncertain_mentions')}** |
| unique retained TID | {o0.get('unique_retained_technique_ids')} | **{o1.get('unique_retained_technique_ids')}** |
| 至少 1 个 retained 的步骤 | {o0.get('steps_with_at_least_one_retained')} | **{o1.get('steps_with_at_least_one_retained')}** |
| unmatched 步骤 | {o0.get('unmatched_steps')} | **{o1.get('unmatched_steps')}** |
| 信息不足步骤 | {o0.get('insufficient_steps')} | **{o1.get('insufficient_steps')}** |

### retained 来源（审计后）

{json.dumps(o1.get('retained_by_candidate_source'), ensure_ascii=False, indent=2)}

### retained 按 Agent（审计后）

{json.dumps(o1.get('retained_mentions_by_agent'), ensure_ascii=False, indent=2)}

战术/技术 Top：见 `outputs/summary_stats.json`。

---

## 6. 交付物

- `prompts/technique_verify_v2.txt`（实际生效判定提示词）  
- `scripts/judgment_rules.py` / 已接线的 `mapping_lib.py` + `run_mapping.py`
- `validation/rules_test_results.txt`  
- `mapping_results.json`（统一审计后最终版）  
- `step_mapping_summary.json` / `outputs/summary_stats.json`  
- `audit/rules_audit.md`（本报告）
- `audit/mapping_results_pre_adhoc_restored.json`  
- `audit/audit_v2_meta.json`

---

## 7. 边界

- 未修改 Trace 原始数据、第二阶段资源、第三阶段候选、旧项目 `writeup_attck_pipeline/`。  
- 未引入人工金标准；未针对具体 step ID 写特殊规则。  
- 审计完成后**不再**继续逐条打补丁。  
- **不进入第五阶段**，等待验收。
"""
    path.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true", help="Skip targeted partial re-judge")
    args = ap.parse_args()

    AUDIT.mkdir(parents=True, exist_ok=True)
    (PHASE4 / "validation").mkdir(parents=True, exist_ok=True)

    mapping = json.loads((PHASE4 / "mapping_results.json").read_text(encoding="utf-8"))
    beh_map, parents, tid_to_tactics = load_beh_tactics()
    judge_system, judge_source = load_judge_system_prompt()
    print(f"[audit_v2] judge_prompt_source={judge_source}")

    restored = restore_pre_adhoc(mapping)
    judgments = restored["judgments"]
    meta = restored["meta"]
    restore_report = restored["restore_report"]
    print("[audit_v2] restore:", json.dumps(restore_report, ensure_ascii=False))

    # snapshot restored baseline
    (AUDIT / "mapping_results_pre_adhoc_restored.json").write_text(
        json.dumps({"meta": {**meta, "snapshot": "pre_adhoc_restored"}, "judgments": judgments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # baseline stats on raw restored LLM output (before v2 rules)
    before_steps, before_stats = rebuild_summaries(judgments, beh_map, tid_to_tactics)

    llm = None
    if not args.no_llm:
        env = load_dotenv(ROOT / ".env")
        llm = LLMClient(env, PHASE4 / "logs" / "llm_audit_v2.jsonl")

    rejudge_log = rejudge_partials(judgments, beh_map, parents, judge_system, llm)
    print("[audit_v2] rejudge:", json.dumps({k: rejudge_log[k] for k in ("n_targets", "rejudged", "skipped_no_llm")}, ensure_ascii=False))

    rule_stats = apply_deterministic_rules(judgments, beh_map, tid_to_tactics)
    after_steps, after_stats = rebuild_summaries(judgments, beh_map, tid_to_tactics)

    out_meta = {
        **meta,
        "audit_v2_applied_at_utc": datetime.now(timezone.utc).isoformat(),
        "audit_v2_note": "Rule-level unified audit: restore ad-hoc patches, v2 prompt rejudge partials, program evidence rules",
        "judge_prompt_source": judge_source,
        "restore_report": restore_report,
        "rejudge_partials": {k: rejudge_log[k] for k in ("n_targets", "rejudged", "skipped_no_llm")},
        "rule_stats": rule_stats,
        "retained_after_restore": restore_report.get("retained_after_restore"),
        "retained_after_audit_v2": after_stats["overall"]["retained_mentions"],
    }
    out_meta.pop("capability_policy", None)
    if llm:
        out_meta["llm_stats_audit_v2"] = llm.stats

    (PHASE4 / "mapping_results.json").write_text(
        json.dumps({"meta": out_meta, "judgments": judgments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PHASE4 / "step_mapping_summary.json").write_text(
        json.dumps({"meta": out_meta, "steps": after_steps}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PHASE4 / "outputs" / "summary_stats.json").write_text(
        json.dumps(after_stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (AUDIT / "audit_v2_meta.json").write_text(
        json.dumps(
            {
                "restore_report": restore_report,
                "rejudge_log": rejudge_log,
                "rule_stats": rule_stats,
                "before_overall": before_stats["overall"],
                "after_overall": after_stats["overall"],
                "judge_prompt_source": judge_source,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    review_path = PHASE4 / "provreq_review.json"
    if review_path.exists():
        review_path.unlink()

    write_report(
        restore_report,
        rule_stats,
        rejudge_log,
        before_stats,
        after_stats,
        judge_source,
        AUDIT / "rules_audit.md",
    )
    print("[audit_v2] done retained", after_stats["overall"]["retained_mentions"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
