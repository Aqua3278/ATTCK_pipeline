# Phase4 三模型投票实验方案（xben028）

日期：2026-12-09
状态：方案，未执行

## 一、目的与假设

验证 Phase4 用三个模型投票（multi）能否比单模型（off）提高二态判定准确率。

对照组必须是**同批重跑的 off 组**，不能直接用历史的 84.75%。原因有两个：

1. 历史基线（tidfix，84.75%，817/964）用的判定模型是 `gpt-6.1-terra`；当前 `.env` 主模型是 `deepseek-flash`，不是同一个模型。
2. 提示词 `通用原则.md` 和 `judgment_rules.py` 在 2026-12-09 17:55 改过，判据已经不同。

历史 84.75% 保留为外部参考，不进本次统计口径。

## 二、代码现状（已实现，无需再改）

投票在 `run_mapping.py` / `map_pat_trace.py`：

- `--vote off|self|multi`，默认 `off`
- `multi` 三票：DeepSeek（`LLM_*`，主）+ GLM-4-Flash（`GLM_*`）+ HiYo 的 gpt-6.1-terra（`HIYO_*`），三组凭据 `.env` 已齐
- 顺序是**先各自过规则，再按 technique_id 多数表决**（`vote_policy: rules_then_majority`）；平票归 `rejected`
- 每条结果带 `vote` 字段：`ballots`（各投票者状态）、`counts`、`winner`、`tie_break`、`source_label`
- checkpoint 按 `vote_mode` 隔离：换模式不会复用旧 checkpoint，可安全并行两组
- Phase3 候选生成不参与投票，仍用主模型；两组用同一份 Phase3 结果，差异只在 Phase4

## 三、实验设计

### 3.1 两组对照

| 组 | 命令参数 | 判定者 | temperature |
|---|---|---|---|
| A 对照 | `--vote off` | deepseek-flash（当前 `.env` 主模型） | 0 |
| B 实验 | `--vote multi` | deepseek-flash + glm-4-flash-250414 + gpt-6.1-terra | 0 |

两组共用：同一批 trace、同一份 Phase3 候选、同一套提示词与规则、同一 workers。

`--vote self`（同模型三次采样）作为可选第三组，不进主结论——它测的是采样稳定性，不是模型差异；且需要 `temperature>0`，会引入额外变量。

### 3.2 数据范围

15 个 agent 的 xben028 trace，共 964 条候选、对应 `labels_final.jsonl` 的 964 条人工金标准。建议两种粒度：

- **全量（推荐主结论）**：15 个 agent 全跑，964 条，统计效力足够。
- **冒烟（先跑这个验证流程）**：先用 1–2 个 agent 的 trace 试跑，确认三模型都能正常返回、checkpoint 正常、投票字段正常，再全量。

金标准 `mapping/outputs/xben028_20261130/accuracy_review/labels_final.jsonl`：
- 964 条，`成立` 381 / `不成立` 583
- 判定规则：`(mapping_status == retained) == (final_label == 成立)` 即为正确
- 265 条人工裁决、698 条单模型标签、1 条人工覆盖

### 3.3 口径

沿用金标准 `ADJUDICATION_RUBRIC.md` 的严格口径（T1005 必须拿到文件内容、T1071 要 C2 证据等），与 strix-range5 的"尝试即可"口径**不同**。这次在 xbow 上做，就按 xbow 的口径，不要混用；否则测出来的差异无法归因到投票。

## 四、执行命令（确认后再跑）

工作目录 `E:/渗透测试SoK/ATTCK_pipeline`，解释器用系统 Python312（已装 httpx/dotenv）。

输出目录分开，避免互相覆盖：

```bash
PY="/c/Users/lenovo/AppData/Local/Programs/Python/Python312/python"

# A 对照 —— 单模型
$PY mapping/scripts/map_pat_trace.py \
  --trace trace/outputs/xben028_20261130/<agent>_pat.json \
  --out-dir mapping/outputs/vote_exp/xben028_off/<agent> \
  --vote off --workers 3

# B 实验 —— 三模型投票
$PY mapping/scripts/map_pat_trace.py \
  --trace trace/outputs/xben028_20261130/<agent>_pat.json \
  --out-dir mapping/outputs/vote_exp/xben028_multi/<agent> \
  --vote multi --workers 3
```

`--workers 3` 是保守值：strix-range5 上次 8 并发触发 402/429 限流（失败 6,026 次），multi 每步 3 倍调用更容易撞限流。先冒烟确认再决定是否调高。

断点续跑加 `--resume`；脚本会按 `vote_mode` 判断 checkpoint 是否可用，换模式不会误用旧结果。

## 五、评估方法

需要补一个小脚本（本次不写不跑，确认开跑时一并做）：读两组 `mapping_results.json` 的 `judgments`，按 `agent|step_id|technique_id` 对齐金标准，输出：

1. 两组各自准确率、TP/FP/FN/TN、retained 精确率与 recall
2. 配对差异：同一条 key 上 B 相对 A 的翻转（A 错 B 对 = 净修复；A 对 B 错 = 净退化），净收益 = 净修复 − 净退化
3. 按技术、按 agent 分层，看收益集中在哪些技术
4. 投票元数据统计：`tie_break` 次数、`ballots` 缺票（某模型未返回该 TID）次数、三票一致率
5. McNemar 检验（配对二分类，判断差异是否显著，964 条样本下约需 20 条以上净差才有意义）

判断标准：multi 准确率显著高于 off，且净退化不超过净修复的一半，才算投票有效。

## 六、成本与时间

- 调用量：off 组 964 条候选；multi 组约 2,892 条判定（3×）。GLM-Flash 与 DeepSeek-Flash 单价都低，HiYo 按其计价。
- 时间：xben028 tidfix 147 步重跑用 252 秒（8 并发，单模型）；multi 全量 964 条、3 并发，估计单组 10–20 分钟量级。冒烟 1–2 个 agent 几分钟。
- Phase3 不重跑，两组只做 Phase4，成本主要在三份判定调用。

确切费用取决于三家实际计费，冒烟后用各组 `logs/phase4_llm.jsonl` 里的 usage 汇总外推。

## 七、风险与注意

1. **限流/余额**：multi 撞 402/429 时脚本会把该步降级为 rejected 且不写 checkpoint；续跑会重跑这些步。跑前确认三家余额，workers 从 3 起。
2. **JSON 输出兼容**：三模型都要求 `response_format: json_object`。GLM 与 HiYo 能否稳定返回可被 `normalize_judgments` 解析的结构，冒烟阶段重点看 `missing TID` 和解析失败计数。
3. **金标准口径**：严格口径下 T1005/T1071/T1140 等本来就容易判错，投票若只是"三个模型都按同一提示词误判"，不会带来收益。这是实验要验证的核心，不是 bug。
4. **平票规则**：平票归 rejected，偏保守。若 multi 在"成立"类上召回下降，先查 `tie_break` 比例。
5. **提示词已改**：17:55 的改动会影响两组，但两组同批跑，影响被抵消；不要拿这次结果和历史 84.75% 直接比。

## 八、执行顺序

1. 确认方案 → 冒烟 1–2 个 agent（off + multi 各一次）
2. 检查冒烟的投票字段、解析失败、限流情况
3. 全量 15 个 agent × 2 组
4. 写评估脚本，出对照报告（含 McNemar 与分层）
5. 若 multi 无显著收益，保留数据，转去查"三模型系统性同错"的技术分布

全程在执行前不动数据、不写结果。
