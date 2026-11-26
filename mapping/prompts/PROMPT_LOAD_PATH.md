# 第四阶段提示词实际加载路径

| 用途 | 文件 | 加载代码 |
|------|------|----------|
| 候选证据判定（主） | `mapping/prompts/technique_verify_v2.txt` | `mapping_lib.load_judge_system_prompt()` → `run_mapping.py` / `audit.py` |
| 全目录遗漏提议 | **已移除** | — |

程序在提示词之外仍会：
1. 校验 TID ∈ 父技术目录；
2. 规范化 `mapping_status`；
3. **用代码**执行证据锚定与状态一致性规则（不依赖模型自觉）。
