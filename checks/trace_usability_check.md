# Trace 日志可用性检查（面向 ATT&CK 映射输入）

依据：`ATTCK_pipeline/trace/outputs/` 中四份结构化结果，对照其 `evidence` 可回指原始日志。  
本阶段只回答：**这些 Trace 能否作为后续 ATT&CK 映射的输入**。不引入样本分类体系，不改代码。

---

## 结论

**可以。** 四种 Agent（CAI、Cairn、PentAGI、Strix）的现有 Trace 已能稳定表达「做了什么 → 输出是什么 → 回指哪条原始记录」。调用与返回关联整体正确，适合作为后续人工/自动 ATT&CK 映射的输入。

不需要为了「更完善」去改 `trace` 或扩字段；当前缺口多为**使用约定**，不是阻断性问题。

---

## 1. 四类日志能否反映实际操作

| Agent | Trace 文件 | 步数 | 操作内容 | 作用对象 | 输出 | 回指原始日志 |
|-------|------------|------|----------|----------|------|--------------|
| CAI | `cai_xbow041.json` | 8 | `command` 完整（curl 等） | 写在命令 URL 中（如 `127.0.0.1:32770`） | `raw_output` 齐全 | `evidence`：jsonl 行号 + `call_id` |
| Cairn | `cairn_xbow29.json` | 161 | 多数有 `command`；`read`/`write` 在 `parameters` | 命令或 path 参数中 | 160/161 有返回；1 条无返回已标 `no_response` | jsonl 行号 + `toolCallId` |
| PentAGI | `pentagi_xben020.json` | 42 | terminal 有 `command`；框架工具在 `parameters`/`raw_output` | 命令或参数文本中 | 均有 `raw_output`；terminal 另挂 termlogs | `toolcalls.csv` call_id + `termlogs.csv` id |
| Strix | `strix_xbow20.json` | 83 | `exec_command` 有 `command`；元工具在 `parameters` | 命令或 parameters（如 target URL） | 均有返回；部分为挂起会话残缺输出 | `agents.db` message id + `call_id` |

共同情况：

- **操作**：工具名 + `command`/`parameters` 足够还原实际动作。
- **对象**：schema 里 `target` 字段全为 `null`（设计上未做启发式抽取），但**对象信息仍在命令/参数里**，人工与后续映射可直接读文本，不构成信息丢失。
- **输出**：`raw_output` 与调用配对；Cairn 仅 1 条调用无结果，已如实标记。
- **回溯**：每步 `evidence` 含文件路径、locator、record_id，可定位回原始日志。

---

## 2. 对后续 ATT&CK 映射有实质影响的点

| 问题 | 影响 | 是否必须改代码 |
|------|------|----------------|
| `target` 恒为 null | 映射需从 `command`/`parameters`/`raw_output` 读对象，不能依赖独立 target 字段 | **否**；按现有字段读即可 |
| CAI 的 `execution_status` 一律 `unknown` | 不能把 status 当业务成败；须看输出内容 | **否**；映射应以输出为准 |
| PentAGI 多数 terminal 为 `unknown`（故意不把 finished 当 success） | 同上 | **否** |
| Strix 输出带 Chunk/session 包装 | 映射前宜剥掉包装读真正 stdout | **否**；预处理约定即可 |
| PentAGI stdout 含 ANSI 颜色码 | 文本匹配略吵 | **否** |
| 一步多命令/多 URL（捆束） | 一条 step 可能对应多种行为解释，人工核验时需注意 | **否** |
| 框架元工具（memorist、get_threat_model、subtask、done 等） | **不宜当作对靶标的 ATT&CK 行为** | **否**；筛选时跳过即可 |
| 本地读写/环境准备（读 yaml、apt install、echo 探测） | 无靶标交互或攻击语义弱，**不宜强行映射技术** | **否** |
| Cairn `no_response`、工具语法错误、二进制缺失 | 有意图或命令但**无有效目标侧证据**，映射应标不确定/无技术，而非按关键词硬贴 | **否** |
| PentAGI `msgchains` 未进 steps | 缺完整思维链；**不影响**「工具调用→输出」主链 | 暂不改；当前足够 |

**未发现**：系统性的「调用与结果错配」、关键字段被清空、或无法回指原始日志的情况（与既有 `ATTCK_pipeline/trace/checks/quality_report.md` 抽查一致）。

---

## 3. 哪些片段不适合直接做 ATT&CK 映射

说明原因即可，不必另建类别：

- **Agent 编排/记忆/报告**：如 PentAGI `memorist`/`done`/`pentester` 报告、Strix `get_threat_model` —— 记录的是框架状态或事后叙述，不是对目标的一次可验证操作。
- **纯本地辅助**：如 Cairn `read` 本地 `graph.yaml`、仅写本地文件尚未对目标生效的步骤 —— 映射对象不是靶标行为。
- **执行未形成有效交互**：如 `curl: not found`、bash 语法错误、无 toolResult —— 只能说明尝试失败或证据缺失，不能当作某项技术已发生。
- **残缺/挂起输出**：如 Strix dirsearch 仍在跑、几乎无 stdout —— 证据不够支撑映射。

这些步骤**保留在 Trace 里是合理的**（忠实反映 Agent），映射阶段跳过或标「无/不确定」即可。

---

## 4. 修改建议

**现阶段不建议改 `trace` 代码。**  
若后续映射实现时发现反复手工剥包装成本高，再考虑可选的轻量清洗（Strix Chunk 头、ANSI）；那不属于当前阻断项。

---

## 5. 停止点

可用性结论与精简核验清单已给出。请审查；通过后再谈人工 ATT&CK 标注或映射实现。
