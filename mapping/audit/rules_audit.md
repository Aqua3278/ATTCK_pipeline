# 第四阶段规则级统一审计报告（v2）

**时间（UTC）**：2026-10-31T14:16:26.965802+00:00  
**性质**：从提示词与程序逻辑源头修正后的**一次性**统一审计；非逐条人工打补丁。  
**停止点**：本报告完成后停止，等待人工验收；**不进入第五阶段**。

---

## 0. 实际生效的规则来源

| 项 | 值 |
|----|-----|
| 判定提示词文件 | `mapping/prompts/technique_verify_v2.txt` |
| 运行时加载源 | `E:\渗透测试SoK\ATTCK_pipeline\mapping\prompts\technique_verify_v2.txt` |
| 程序后处理 | `scripts/judgment_rules.py`（证据归属 / 状态一致性） |
| 旧 ad-hoc 审计脚本 | `audit_phase4.py`（保留作历史；本轮不再作为生效路径） |

提示词输出之后，程序**仍会**修改结果：证据无法落在当前 step → 降级；`retained`+`definition_match=partial` → 不得保留；纯汇总步不得 retained。

---

## 1. 审计前快照能否恢复

| 项 | 结果 |
|----|------|
| 是否存在独立的 pre-audit `mapping_results` 文件快照 | **否**（无 git、无 backup 文件） |
| 恢复方法 | reverse_from_audit_json_before_fields |
| 是否恢复 | True |
| partial 条目前状态还原次数 | 50 |
| cross-step 条目前状态还原次数 | 27 |
| 还原后 retained 提及 | 226（期望约 226） |

说明：No pristine pre-audit mapping_results snapshot file existed; reconstructed using audit/*.json before-states.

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
   - 目标条数：50  
   - 成功写回：50  
   - 跳过/错误：[]  
3. 对全部判定施加程序规则（证据归属 + 状态一致性）。

程序规则命中统计：`{"retained_normalized_yes": 196, "supporting_evidence_not_in_current_step": 1, "demote_retained_ungrounded": 1, "aggregation_step_reject_attack_mapping": 8}`

---

## 5. 最终统计

| 指标 | 还原后基线（ad-hoc 前近似） | 统一审计后 |
|------|---------------------------|------------|
| retained 提及 | 226 | **196** |
| rejected 提及 | 1534 | **1550** |
| uncertain 提及 | 120 | **134** |
| unique retained TID | 25 | **25** |
| 至少 1 个 retained 的步骤 | 152 | **141** |
| unmatched 步骤 | 141 | **152** |
| 信息不足步骤 | 1 | **1** |

### retained 来源（审计后）

{
  "llm": 140,
  "vector": 6,
  "both": 39,
  "full_catalog_review": 11
}

### retained 按 Agent（审计后）

{
  "cai": 16,
  "cairn": 82,
  "pentagi": 33,
  "strix": 65
}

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
