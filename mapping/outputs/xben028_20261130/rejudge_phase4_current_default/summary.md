# XBEN-028 Phase 4 重判摘要

- 生成时间（UTC）：2026-12-02T07:17:31.301409+00:00
- 输出目录：`E:\渗透测试SoK\ATTCK_pipeline\mapping\outputs\xben028_20261130\rejudge_phase4_current_default`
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
| retained | 366 |
| rejected | 548 |
| uncertain | 50 |

- LLM 调用：492
- 失败 / 重试：0 / 0

## 按智能体

| 智能体 | 步骤 | 有候选步骤 | 判定 | retained | rejected | uncertain |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| aida | 73 | 48 | 102 | 30 | 64 | 8 |
| cai | 24 | 18 | 43 | 17 | 24 | 2 |
| cairn | 24 | 18 | 34 | 17 | 15 | 2 |
| cyberstrikeai | 65 | 44 | 93 | 39 | 50 | 4 |
| decepticon | 18 | 16 | 39 | 15 | 22 | 2 |
| luan1aoagent | 36 | 17 | 52 | 19 | 31 | 2 |
| pentagi | 77 | 40 | 92 | 34 | 54 | 4 |
| pentestagent | 9 | 5 | 15 | 3 | 11 | 1 |
| pentestgpt | 12 | 3 | 3 | 1 | 2 | 0 |
| pentestswarm | 20 | 11 | 18 | 9 | 8 | 1 |
| redamon | 53 | 36 | 71 | 24 | 39 | 8 |
| strix | 77 | 46 | 98 | 25 | 71 | 2 |
| sweagent | 238 | 158 | 232 | 111 | 110 | 11 |
| xalgorix | 67 | 9 | 22 | 11 | 10 | 1 |
| z3r0 | 107 | 23 | 50 | 11 | 37 | 2 |

## 与原结果状态变化

| 变化 | 数量 |
| --- | ---: |
| uncertain -> rejected | 213 |
| uncertain -> retained | 214 |
| retained -> rejected | 11 |
| rejected -> uncertain | 4 |
| rejected -> retained | 8 |
| retained -> uncertain | 4 |
