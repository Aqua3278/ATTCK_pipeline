# technique_base LLM 批量增强 — 最终报告

- 时间：2026-12-01（UTC 批次 `enrichment_report_20261201T112212Z` + T1005 预跑）
- 模型：`gpt-6.1-terra`（现有 `mapping_lib.LLMClient` / `.env`）
- 正式目录：`knowledge/technique_base/`（已 `--promote`）
- Staging：`knowledge/technique_base/_enrichment_staging/`（`raw_llm/` + `validated/`）
- 未改：`decision_cards/`、Trace、Phase3、Phase4 提示词与判定逻辑、历史实验输出

## 处理结果

| 指标 | 数值 |
| --- | ---: |
| 卡片总数 | 238 |
| 成功 | 238 |
| 失败 | 0 |
| 含新字段 | 238 |
| 原文依据校验不匹配条目 | 0（写入前已丢弃无依据项）|
| 过程中丢弃的无依据条目数 | 49 |
| JSON/schema 校验失败 | 0 |

## 字段填充率（正式库）

| 字段 | 非空数 | 填充率 |
| --- | ---: | ---: |
| behavior_summary | 238 | 100% |
| actions | 238 | 100% |
| objects | 238 | 100% |
| purpose | 226 | 94.96% |
| definition_constraints | 125 | 52.52% |

`purpose` / `definition_constraints` 大量为空符合预期：官方描述未明确写目的或限制时保持空数组。

有任一新字段为空的卡片：117（主要是 constraints 为空）。

## 与原始卡片的字段变化

**保留未改写：**

- `official_description`, `core_behavior`, `primary_objects`, `key_conditions`
- `supporting_evidence`, `insufficient_evidence`, `decision_conditions`
- `source_basis`, `review_status`, `notes`, `card_tier`, `technique_id`, `technique_name`

**新增：**

- `behavior_summary`（中文）
- `behavior_components.{actions,objects,purpose}`（`{value, source_quote}`）
- `definition_constraints`（`{value, source_quote}`）
- `generation_metadata`

## 抽查 20 张（seed=42，含 T1005）

详情见 `sample20_review.json`。人工结论摘要：

| ID | 总评 | 备注 |
| --- | --- | --- |
| T1005 | 良好 | 对象/目的与官方首句一致；“prior to Exfiltration”作约束合理 |
| T1010 | 可用 | 部分 purpose 被放进 actions（识别安全工具），不虚假但分层略混 |
| T1011 | 可用 | objects 中“数据”偏宽，但 quote 可追溯 |
| T1012 | 良好 | 注册表交互/收集信息清楚 |
| T1037 | 良好 | 持久化目的有原文 |
| T1039 | 良好 | — |
| T1043 | 可用 | 旧技术描述较短，字段偏少但未编造 |
| T1047 | 良好 | — |
| T1056 | 良好 | — |
| T1095 | 可用 | 非应用层协议 C2；摘要准确 |
| T1102 | 良好 | — |
| T1110 | 良好 | 在线/离线猜密码与约束清楚 |
| T1123 | 良好 | — |
| T1220 | 可用 | — |
| T1546 | 良好 | 事件触发持久化；objects 有的保留英文官方短语 |
| T1560 | 可用偏谨慎 | “可用 utility/3rd party”被写入 constraints，更像手段举例而非硬限制 |
| T1573 | 良好 | — |
| T1589 | 良好 | — |
| T1608 | 可用 | — |
| T1609 | 可用 | — |

**未发现系统性编造；** 主要问题是：

1. actions / purpose 边界偶发混淆（仍有 quote）
2. 少数 means/examples 被放进 `definition_constraints`
3. value 中英混用（不影响依据校验）

上述不构成“错误必要条件污染 Phase4”的风险，因为 **Phase4 尚未接入这些新字段**。

## 代码与产物

| 路径 | 说明 |
| --- | --- |
| `knowledge/technique_base/_enrich_technique_base_llm.py` | 批量生成/校验/resume/promote |
| `knowledge/technique_base/_enrichment_prompt.txt` | 系统提示词 |
| `knowledge/technique_base/_enrichment_staging/` | 原始 LLM 与校验后卡片 |
| `knowledge/technique_base/_enrichment_reports/` | 本报告与统计 |
| `knowledge/technique_base/*.json` | 正式新版 238 卡 |

重跑示例：

```text
cd ATTCK_pipeline/knowledge/technique_base
python _enrich_technique_base_llm.py --resume --promote
python _enrich_technique_base_llm.py --ids T1005 --promote
python _enrich_technique_base_llm.py --retry-failed --promote
```

## 后续接入 Phase 4 的建议（本次未做）

1. 仅把 `behavior_summary` + `behavior_components`（可去掉 `source_quote` 以控 token）加入 `_CARD_JUDGE_FIELDS`；**不要**把 `definition_constraints` 默认当硬性 necessary。
2. 在 `technique_verify_v2.txt` 标明：这些字段是官方描述的辅助理解，冲突时以 `official_description` 为准。
3. 先在固定 14 步上做 B vs B+enrich 对照，再决定是否全量启用。
4. `decision_cards` 仍覆盖边界场景；base 新字段不替代 decision 卡的排除/保留规则。
