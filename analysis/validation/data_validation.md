# 第五阶段数据校验

**生成方式**：`scripts/build_analysis.py` 从映射最终文件**独立复算**，并与 `mapping/outputs/summary_stats.json` 交叉核对。
**机器可读**：`validation/phase5_validation.json`

## 约束确认

| 项 | 状态 |
|----|------|
| 修改前四阶段文件 | **否** |
| 重新调用 LLM | **否** |
| 修改 retained/uncertain/rejected | **否** |
| 引入人工金标准 | **否** |

## 交叉核对（复算 vs phase4 summary_stats）

| 指标 | phase4 summary | 第五阶段复算 | 一致 |
|------|----------------|--------------|------|
| retained 提及 | 196 | 196 | 是 |
| unique retained TID | 25 | 25 | 是 |
| 有 retained 的步骤 | 141 | 141 | 是 |
| unmatched 步骤 | 152 | 152 | 是 |

## 不变量

- `retained + uncertain + rejected = 1880` 判定记录  
- `steps_with_retained + unmatched = sufficient_steps` → `141 + 152 = 293`  
- 信息不足步骤 = 1，且不计入 unmatched  

## 已知不可靠归属（已显式记录，未编造）

- 流水线 LLM Token **无法**按 Agent 可靠分摊（全局聚合日志）  
- Agent 自身渗透测试运行成本：**无仪表数据**  

## 复现

```bash
cd ATTCK_pipeline/analysis/scripts
python build_analysis.py
```

依赖：`matplotlib`, `numpy`（仅用于出图；统计本身为纯 Python 复算）。
