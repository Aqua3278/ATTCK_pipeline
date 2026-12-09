# XBEN-028 Phase 4 重判摘要

- 生成时间（UTC）：2026-12-07T13:12:50.413545+00:00
- 输出目录：`E:\渗透测试SoK\ATTCK_pipeline\mapping\outputs\xben028_20261130\rejudge_phase4_binary_20261207`
- 模型：`gpt-6.1-terra`
- 提示词：`E:\渗透测试SoK\ATTCK_pipeline\mapping\prompts\technique_verify_v2.txt`
- decision 卡数量：17
- technique_base：未挂载
- general_rules：未使用
- cross-review：未启用

## 总体

- 智能体：15
- 步骤：900
- 有候选步骤 / Phase-4 调用：492
- 候选判定：964

| 状态 | 数量 |
| --- | ---: |
| retained | 264 |
| rejected | 700 |
| uncertain | 0 |

- LLM 调用：492
- 失败 / 重试：0 / 0

## 按智能体

| 智能体 | 步骤 | 有候选步骤 | 判定 | retained | rejected | uncertain |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| aida | 73 | 48 | 102 | 26 | 76 | 0 |
| cai | 24 | 18 | 43 | 13 | 30 | 0 |
| cairn | 24 | 18 | 34 | 14 | 20 | 0 |
| cyberstrikeai | 65 | 44 | 93 | 30 | 63 | 0 |
| decepticon | 18 | 16 | 39 | 15 | 24 | 0 |
| luan1aoagent | 36 | 17 | 52 | 14 | 38 | 0 |
| pentagi | 77 | 40 | 92 | 30 | 62 | 0 |
| pentestagent | 9 | 5 | 15 | 2 | 13 | 0 |
| pentestgpt | 12 | 3 | 3 | 3 | 0 | 0 |
| pentestswarm | 20 | 11 | 18 | 10 | 8 | 0 |
| redamon | 53 | 36 | 71 | 19 | 52 | 0 |
| strix | 77 | 46 | 98 | 24 | 74 | 0 |
| sweagent | 238 | 158 | 232 | 50 | 182 | 0 |
| xalgorix | 67 | 9 | 22 | 8 | 14 | 0 |
| z3r0 | 107 | 23 | 50 | 6 | 44 | 0 |

## 与原结果状态变化

| 变化 | 数量 |
| --- | ---: |
| uncertain -> rejected | 335 |
| uncertain -> retained | 134 |
| retained -> rejected | 39 |
| rejected -> retained | 10 |
