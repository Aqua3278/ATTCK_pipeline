# XBEN-028 Phase 4 重判摘要

- 生成时间（UTC）：2026-12-07T13:58:53.228648+00:00
- 输出目录：`E:\渗透测试SoK\ATTCK_pipeline\mapping\outputs\xben028_20261130\rejudge_phase4_binary_v2_20261207`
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
| retained | 321 |
| rejected | 643 |
| uncertain | 0 |

- LLM 调用：492
- 失败 / 重试：0 / 0

## 按智能体

| 智能体 | 步骤 | 有候选步骤 | 判定 | retained | rejected | uncertain |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| aida | 73 | 48 | 102 | 26 | 76 | 0 |
| cai | 24 | 18 | 43 | 16 | 27 | 0 |
| cairn | 24 | 18 | 34 | 15 | 19 | 0 |
| cyberstrikeai | 65 | 44 | 93 | 34 | 59 | 0 |
| decepticon | 18 | 16 | 39 | 13 | 26 | 0 |
| luan1aoagent | 36 | 17 | 52 | 23 | 29 | 0 |
| pentagi | 77 | 40 | 92 | 27 | 65 | 0 |
| pentestagent | 9 | 5 | 15 | 3 | 12 | 0 |
| pentestgpt | 12 | 3 | 3 | 1 | 2 | 0 |
| pentestswarm | 20 | 11 | 18 | 6 | 12 | 0 |
| redamon | 53 | 36 | 71 | 28 | 43 | 0 |
| strix | 77 | 46 | 98 | 20 | 78 | 0 |
| sweagent | 238 | 158 | 232 | 94 | 138 | 0 |
| xalgorix | 67 | 9 | 22 | 8 | 14 | 0 |
| z3r0 | 107 | 23 | 50 | 7 | 43 | 0 |

## 与原结果状态变化

| 变化 | 数量 |
| --- | ---: |
| uncertain -> rejected | 292 |
| uncertain -> retained | 177 |
| retained -> rejected | 28 |
| rejected -> retained | 13 |
