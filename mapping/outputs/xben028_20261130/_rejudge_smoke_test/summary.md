# XBEN-028 Phase 4 重判摘要

- 生成时间（UTC）：2026-12-02T07:05:37.441756+00:00
- 输出目录：`E:\渗透测试SoK\ATTCK_pipeline\mapping\outputs\xben028_20261130\_rejudge_smoke_test`
- 模型：`gpt-6.1-terra`
- 提示词：`E:\渗透测试SoK\ATTCK_pipeline\mapping\prompts\technique_verify_v2.txt`
- decision 卡数量：17
- technique_base：未挂载
- general_rules：未使用
- cross-review：未启用

## 总体

- 智能体：1
- 步骤：5
- 有候选步骤 / Phase-4 调用：2
- 候选判定：7

| 状态 | 数量 |
| --- | ---: |
| retained | 1 |
| rejected | 6 |
| uncertain | 0 |

- LLM 调用：2
- 失败 / 重试：0 / 0

## 按智能体

| 智能体 | 步骤 | 有候选步骤 | 判定 | retained | rejected | uncertain |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| aida | 5 | 2 | 7 | 1 | 6 | 0 |

## 与原结果状态变化

| 变化 | 数量 |
| --- | ---: |
| uncertain -> rejected | 2 |
| uncertain -> retained | 1 |
