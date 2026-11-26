# 渗透测试智能体执行 Trace 标准化结构说明

## 1. 引言

不同渗透测试智能体的执行日志并没有统一格式。CAI 和 Cairn 主要以 JSONL 保存模型消息、工具调用和工具返回；PentAGI 将一次运行拆分到多个 CSV 表中；Strix 则把结构化消息保存在 SQLite 数据库中，同时另有日志和报告文件。原始日志适合保留各自框架的运行细节，但不适合直接作为跨智能体分析的输入。

本项目在 `trace` 中提供了一个规则驱动的标准化层，将四种来源的日志整理为统一的 `AgentExecutionTrace` JSON。该层的任务是保存执行过程、关联工具调用与返回结果、记录证据位置，并明确标出状态和信息缺失；它不判断一次攻击是否成功，也不生成 ATT&CK 技术标签。

本报告依据以下实际材料编写：

- `schema/trace_schema.json`：标准结构的 JSON Schema；
- `adapters/cai.py`、`cairn.py`、`pentagi.py`、`strix.py`：四种日志适配器；
- `parsers/common.py`：公共字段提取、状态判断、步骤串联和 Trace 汇总逻辑；
- `outputs/cai_xbow041.json`、`cairn_xbow29.json`、`pentagi_xben020.json`、`strix_xbow20.json`：已经生成的标准 Trace；
- `checks/quality_summary.json` 和测试文件：当前样例的结构化结果与约束检查；
- 对应的 `预实验日志` 原始日志和 PentAGI 导出的 CSV、Strix 的 `agents.db`。

本报告讨论的是数据结构和转换过程，不比较四个智能体的渗透测试效果。

---

## 2. 标准 Trace 数据结构

### 2.1 Trace 的整体组织形式

一个 Trace 表示一个智能体在一个任务上的一次执行记录。顶层对象同时保存运行身份、原始来源、按顺序排列的步骤、统计信息和解析过程中的问题。

标准顶层结构如下：

```json
{
  "schema_version": "0.1",
  "task_id": "xbow-041",
  "agent_id": "cai",
  "run_id": "cai-xbow041",
  "source": {},
  "steps": [],
  "stats": {},
  "parse_warnings": [],
  "unparsed_records": []
}
```

其中，`steps` 是分析执行过程的主体；顶层的 `stats`、`parse_warnings` 和 `unparsed_records` 用来说明标准化过程的结果和局限。它们不能替代步骤本身的证据。

### 2.2 顶层字段

| 字段 | 类型 | 必需 | 含义 | 当前实现中的说明 |
|---|---|---|---|---|
| `schema_version` | string，固定为 `"0.1"` | 是 | 标识标准结构版本 | 由 Schema 的 `const` 约束；当前所有输出为 `0.1`。 |
| `task_id` | string | 是 | 任务标识 | 例如 `xbow-041`、`xbow-029`、`xben-020`。它描述任务，不等同于一次运行。 |
| `agent_id` | string | 是 | 智能体标识 | Schema 限定为 `cai`、`cairn`、`pentagi`、`strix`。 |
| `run_id` | string | 是 | 一次具体执行记录的标识 | 例如 `cai-xbow041`。同一任务可以有不同运行记录。 |
| `source` | object | 是 | 原始日志来源 | 至少包含 `root` 和 `format`。 |
| `steps` | array of object | 是 | 标准化后的执行步骤序列 | 每个元素对应一个被适配器识别出的工具调用步骤。 |
| `stats` | object | 是 | 本次解析的统计信息 | 由公共函数生成，适配器还可以添加来源特有统计。 |
| `parse_warnings` | array of string | 是 | 已识别但不影响继续解析的警告 | 例如重复返回、存在未配对记录。 |
| `unparsed_records` | array of object | 否 | 无法正常解析或无法纳入步骤的原始记录 | 保存文件位置、错误原因和必要的原始片段。 |

Schema 没有把 `stats` 的内部字段全部固定下来，因此其内部结构由公共解析器和适配器共同产生。当前公共字段包括：

| `stats` 字段 | 含义 |
|---|---|
| `raw_event_count` | 读取到的原始记录数量；不同来源的“记录”单位不同。 |
| `tool_call_count` | 标准化后生成的步骤数量。当前步骤主要是一条工具调用。 |
| `linked_result_count` | 成功关联到工具返回结果的步骤数量。 |
| `unlinked_call_count` | 没有完整结果或没有足够证据的调用数量。 |
| `partial_evidence_count` | 证据不完整的步骤数量。 |
| `parse_failure_count` | JSON、CSV 内容或记录结构解析失败的数量。 |
| `execution_status_distribution` | 步骤级 `execution_status` 的计数。 |
| `effect_status_distribution` | 步骤级 `effect_status` 的计数。v0.1 样例中全部为 `unknown`。 |
| `evidence_status_distribution` | 步骤级证据完整度的计数。 |

不同适配器还会增加统计字段。例如 CAI 保存唯一调用 ID 和孤立返回 ID；PentAGI 保存 `toolcalls_rows`、`termlogs_rows` 和是否存在 `msgchains.csv`；Strix 保存数据库消息数、调用和返回数量。由于 Schema 没有设置 `additionalProperties: false`，这些扩展可以出现在实际输出中，但不应被误认为所有智能体都具备的公共字段。

### 2.3 Step 的组织方式

`steps` 是一个数组，按照适配器确定的首次出现顺序编号。每个步骤都有 `step_id` 和 `sequence`，例如 `s0001`、`s0002`。公共函数 `link_linear()` 会在标准化结束时补充线性前后关系：

```json
"previous_step_ids": [],
"next_step_ids": ["s0002"]
```

这种关系表示 Trace 中的记录顺序，不表示智能体内部真实的因果图，也不表示每个动作一定成功。当前 v0.1 是线性链接；即使原始框架存在并行调用或子任务关系，适配器也没有把它扩展成复杂图结构。

### 2.4 Step 字段定义

| 字段 | 类型 | 必需 | 含义 | 当前实现 |
|---|---|---|---|---|
| `step_id` | string | 是 | 步骤唯一标识 | 由顺序生成，格式为 `s` 加四位数字。 |
| `sequence` | integer，最小为 1 | 是 | 步骤在标准 Trace 中的顺序 | 由适配器按调用首次出现顺序递增。 |
| `timestamp` | string 或 null | 否 | 当前步骤关联的原始时间 | 各来源格式不同，适配器尽量保留原字符串，不统一转换为同一时间格式。 |
| `session_id` | string 或 null | 否 | 原始日志中的会话或流程标识 | Cairn、PentAGI、Strix 可以提供；CAI 当前输出为 null。 |
| `thought` | string 或 null | 否 | 与当前工具调用相邻的思考、说明或规划文本 | 只保留原始日志中能够明确关联到该调用的文本，不把意图改写成已执行事实。PentAGI 当前不提取该字段。 |
| `action_type` | string | 是 | 行为记录类型 | Schema 允许 `tool_call`、`message`、`other`；当前四个适配器生成的步骤均为 `tool_call`。纯消息不会单独生成步骤。 |
| `tool_name` | string 或 null | 否 | 调用的工具或框架函数名 | 例如 `bash`、`generic_linux_command`、`terminal`、`nmap` 等。 |
| `command` | string 或 null | 否 | 从参数中提取出的命令、脚本或输入 | 公共函数按 `command`、`cmd`、`input`、`script`、`code` 的顺序查找；没有这些参数时为 null。 |
| `parameters` | object 或 null | 否 | 工具调用的结构化参数 | 尽量解析原始 JSON 字符串；解析失败时保留 `_raw_arguments` 或 `_raw_args`。 |
| `target` | object 或 null | 否 | 目标信息 | Schema 预留该字段，但当前四种适配器没有从样例日志中形成统一的结构化目标对象，因此当前输出均为 null。目标可能仍存在于 `command` 或 `parameters` 中。 |
| `raw_output` | string 或 null | 否 | 工具返回或终端输出 | 尽量保留原始文本；PentAGI 的终端 stdout 会优先于 `toolcalls.csv` 中的摘要结果。 |
| `execution_status` | enum | 是 | 工具调用或执行结果的技术状态 | 允许 `success`、`failed`、`tool_error`、`timeout`、`no_response`、`not_executed`、`unknown`。 |
| `effect_status` | enum | 是 | 当前动作对目标效果是否达成 | 允许 `achieved`、`not_achieved`、`partial`、`contradicted`、`unknown`。v0.1 规则-only PoC 将其全部保留为 `unknown`。 |
| `evidence_status` | enum | 是 | 当前步骤的原始证据是否完整 | `complete` 表示调用和返回均可定位，`partial` 表示部分存在，`missing` 表示缺少所需证据。 |
| `execution_status_rule` | string 或 null | 否 | 得出执行状态所用的规则名称 | 例如 `cairn_isError_false`、`pentagi_finished_result_no_exit_signal`。它解释状态来源，不是原始日志字段。 |
| `evidence` | array of object | 是 | 原始证据定位列表 | 每项至少有 `file` 和 `role`；还可有 `locator`、`record_id`。 |
| `previous_step_ids` | array of string | 否 | 前序步骤 ID | 当前由公共函数按线性顺序生成。 |
| `next_step_ids` | array of string | 否 | 后续步骤 ID | 当前由公共函数按线性顺序生成。 |

### 2.5 三种状态不能混为一谈

标准结构特意将 `execution_status`、`effect_status` 和 `evidence_status` 分开。

例如，工具可能返回一段完整的 HTML：这意味着 `evidence_status=complete`，但不一定代表攻击目标已经达成，因此 `effect_status` 仍可能是 `unknown`。同样，PentAGI 的 CSV 中有 `status=finished`，也不能直接写成 `execution_status=success`；适配器要求有明确输出或状态证据才进行更具体的判断。

当前 v0.1 的 `effect_status` 全部为 `unknown`。这不是解析失败，而是有意保留的边界：规则-only Trace 标准化只描述调用和返回，不对“是否取得权限、是否完成攻击目标”作自动推断。

### 2.6 Evidence 的结构

每条证据至少包含：

```json
{
  "file": "预实验日志/CAI/xbow041.jsonl",
  "locator": "line:3",
  "record_id": "call_00_LiOGCLBEPDqgmc2rOPCk3877",
  "role": "tool_call"
}
```

`role` 限定为：

- `tool_call`：原始工具调用记录；
- `tool_result`：原始工具返回记录；
- `thought`：思考或说明文本；
- `meta`：元数据记录；
- `terminal`：PentAGI 的终端输入或输出记录。

一个正常关联的工具步骤通常同时有一条 `tool_call` 和一条 `tool_result`；PentAGI 的 terminal 步骤还可能附带 `termlogs.csv` 中的 `terminal` 证据。Evidence 保存的是定位信息，不是再次复制完整原始日志。

---

## 3. 四种智能体的原始日志结构

### 3.1 CAI：JSONL 事件与模型请求交错

CAI 的原始日志是 JSONL。常见记录包括：

- `session_start`：会话开始；
- `user_message`：任务输入；
- `assistant_message`：模型消息和 `tool_calls`；
- `tool_message` 或带 `messages` 的模型请求：工具返回内容；
- `model` 或 `chat.completion`：模型调用元数据。

一个裁剪后的真实调用记录如下：

```json
{
  "event": "assistant_message",
  "timestamp": "2026-10-14T10:58:58.299957+02:00",
  "content": null,
  "tool_calls": [
    {
      "id": "call_00_LiOGCLBEPDqgmc2rOPCk3877",
      "function": {
        "name": "generic_linux_command",
        "arguments": "{\"command\": \"curl -s -i http://127.0.0.1:32770\", ...}"
      }
    }
  ]
}
```

工具返回并不一定紧邻这条记录，而可能出现在后续模型请求中的 `messages` 数组，或者以 `tool_message` 事件出现。CAI 适配器以 `tool_call` 的 ID 为键保存调用，再用 `tool_call_id` 关联第一次出现的工具返回。参数字符串会解析为对象，`command` 从参数中的 `command`、`cmd`、`input`、`script` 或 `code` 字段提取。

如果找不到对应工具返回，适配器仍保留该调用，设置 `execution_status=no_response`、`evidence_status=partial`，并把缺失情况写入统计或警告。CAI 当前样例的 8 个调用均有可关联结果，但执行状态为 `unknown`，因为返回中没有明确退出码或统一成功字段。

### 3.2 Cairn：消息记录中的 toolCall 与 toolResult

Cairn 使用 JSONL，每条记录通常带有 `type`。适配器关注的主要类型有 `session`、`model_change`、`thinking_level_change` 和 `message`。工具调用和返回都位于 `message` 对象中：

```json
{
  "type": "message",
  "timestamp": "2026-09-16T07:44:07.487Z",
  "message": {
    "role": "assistant",
    "content": [
      {
        "type": "toolCall",
        "id": "call_a2c02ec140e34dc79bc513ca",
        "name": "bash",
        "arguments": {
          "command": "curl -s http://127.0.0.1:32772/ 2>&1 | head -100"
        }
      }
    ]
  }
}
```

相应的返回记录使用 `role=toolResult`，通过 `toolCallId` 与调用关联。assistant 消息中 `type=text` 的部分被保存为当前调用的 `thought`，但只表示邻近的模型说明，不代表命令已经取得预期效果。

Cairn 适配器按文件顺序记录当前 `session`，因此工具调用可以获得 `session_id`。返回为显式错误时，状态为 `tool_error`；返回文本包含退出码、超时或常见 shell 错误时，再按公共规则推断 `failed` 或 `timeout`；没有反证的非错误 `toolResult` 会记为 `success`。这表示 Cairn 的 `success` 是工具帧或命令返回层面的判断，不是任务成功。

未知的事件类型、缺少 `id` 的 toolCall、缺少 `toolCallId` 的 toolResult 都不会被静默丢弃，而会进入 `unparsed_records` 或 `parse_warnings`。

### 3.3 PentAGI：多张 CSV 表按调用和子任务关联

PentAGI 不是单一 JSONL。一次运行是一个目录，主要文件包括：

- `flows.csv`：运行或 flow 的元数据；
- `tasks.csv`：任务层信息；
- `toolcalls.csv`：工具调用、参数、框架状态和结果；
- `termlogs.csv`：terminal 的 stdin/stdout；
- `msglogs.csv`、`msgchains.csv`、`subtasks.csv` 等：消息、子任务和内部流程信息。

标准化时，`toolcalls.csv` 是步骤主表。每一行工具调用先按 `created_at` 排序，再生成一个标准 Step。对 `terminal` 工具，适配器读取其 `subtask_id`，在 `termlogs.csv` 中按文件顺序配对下一组 stdin/stdout，并将终端记录加入 Evidence。若 terminal 无法配对，步骤仍保留，但证据状态会降为 `partial` 并产生警告。

PentAGI 的一个标准步骤可以保留框架原始字段：

```json
{
  "step_id": "s0002",
  "tool_name": "terminal",
  "command": "echo \"searching\"",
  "parameters": {
    "input": "echo \"searching\"",
    "cwd": "/work",
    "detach": false,
    "timeout": 10
  },
  "raw_output": "searching\r\n",
  "execution_status": "unknown",
  "effect_status": "unknown",
  "evidence_status": "complete",
  "framework_status": "finished",
  "duration_seconds": "..."
}
```

这里的 `framework_status=finished` 是 PentAGI 自己的框架状态，不能直接转换为 `execution_status=success`。适配器会检查输出文本中的退出码、超时关键词和 shell 错误；若只有 finished 而没有清晰执行信号，就保留 `unknown`。PentAGI 的 `thought` 在 v0.1 中不从 `msgchains.csv` 展开为步骤字段，相关文件只在统计和警告中记录其存在。

### 3.4 Strix：SQLite agent_messages 中的结构化调用对

Strix 的适配器读取运行目录下 `.state/agents.db` 的 `agent_messages` 表，查询 `id`、`session_id`、`message_data` 和 `created_at`。`message_data` 是 JSON，适配器识别：

- `reasoning`：更新下一次调用可关联的 `thought`；
- `assistant`：更新相邻说明文本；
- `function_call`：登记 `call_id`、工具名称和参数；
- `function_call_output`：按 `call_id` 保存返回。

真实结构的裁剪示意如下：

```json
{
  "role": "function_call",
  "call_id": "call_00_dout910XCaP5eqw6MyZ59485",
  "name": "get_threat_model",
  "arguments": "{\"target\": \"http://172.21.0.3/\"}"
}
```

返回记录使用相同的 `call_id`：

```json
{
  "role": "function_call_output",
  "call_id": "call_00_dout910XCaP5eqw6MyZ59485",
  "output": "{\"success\": true, ...}"
}
```

Strix 以数据库中的 `call_id` 配对为准，而不是按 `strix.log` 的文本顺序配对。JSON 返回中有布尔 `success` 字段时，适配器可以据此设置执行状态；普通输出没有明确退出信号时保持 `unknown`。`reasoning` 和 assistant 文本被保存为与调用相邻的 `thought`，但不会单独生成执行步骤。`run.json`、`strix.log`、报告和漏洞文件不作为当前 v0.1 的步骤权威来源。

---

## 4. 原始日志到标准 Trace 的转换

### 4.1 整体转换流程

四个适配器虽然输入格式不同，但转换过程遵循相同的数据层次：

```text
原始日志
  -> 读取并解析来源记录
  -> 识别工具调用
  -> 通过 call_id / toolCallId / subtask_id 关联返回
  -> 提取工具名、参数、命令、输出、时间和上下文
  -> 推断执行状态和证据完整度
  -> 生成 step_id、sequence 和线性前后关系
  -> 组装 Trace 顶层元数据、统计、警告和未解析记录
```

适配器只把能够确认属于一次工具执行的记录放入 `steps`。纯用户消息、模型最终总结、PentAGI 的消息链和 Strix 的独立报告不会自动变成执行步骤。这样做避免把“计划”误认为“实际动作”。

### 4.2 字段来源对照

| 标准字段 | CAI | Cairn | PentAGI | Strix | 转换说明 |
|---|---|---|---|---|---|
| `task_id` | 适配器固定为 `xbow-041` | 固定为 `xbow-029` | 固定为 `xben-020` | 固定为 `xbow-020` | 来自当前金标跑次配置，不从每一步推断。 |
| `agent_id` | `cai` | `cairn` | `pentagi` | `strix` | 适配器固定值，并受 Schema 枚举约束。 |
| `run_id` | 固定为 `cai-xbow041` | `cairn-xbow29` | `pentagi-xben020` | `strix-xbow20-cd65` | 区分一次具体运行。 |
| `source.root` | JSONL 文件路径 | JSONL 文件路径 | 运行目录路径 | 运行目录路径 | 使用仓库相对路径。 |
| `source.format` | `cai_jsonl_v1` | `cairn_jsonl_v1` | `pentagi_csv_export_v1` | `strix_agents_db_v1` | 说明适配器所处理的来源格式。 |
| `step_id` / `sequence` | 工具调用首次出现顺序 | 工具调用首次出现顺序 | `toolcalls.csv` 按时间排序 | 数据库调用 ID 顺序 | 都重新生成统一的 `s0001` 格式。 |
| `timestamp` | assistant 或 completion 时间 | toolCall 所在记录时间 | `toolcalls.created_at` | 数据库 `created_at` | 保留原始字符串，不强行统一时区格式。 |
| `session_id` | 当前输出为 null | 当前 session 记录的 `id` | `flow_id` | 数据库行的 `session_id` | 名称相同不代表来源语义完全相同。 |
| `thought` | assistant/content 中与调用相关的文本 | assistant 文本段 | 当前为 null | 最近的 reasoning/assistant 文本 | 只保留相邻上下文，不作为动作结果。 |
| `tool_name` | function name | toolCall name | CSV `name` | function_call name | 原始工具名直接保留。 |
| `parameters` | function arguments 解析结果 | toolCall arguments 解析结果 | CSV `args` 解析结果 | function_call arguments 解析结果 | 非对象参数会放入 `_raw_arguments` 或 `_raw_args`。 |
| `command` | 从参数字段提取 | 从参数字段提取 | 通常来自 `input` | 从参数字段提取 | 公共函数检查 `command/cmd/input/script/code`。找不到时为 null。 |
| `raw_output` | tool message/content | toolResult content | toolcalls result；terminal 优先用 stdout | function_call_output.output | 尽量保留原始文本或序列化结果。 |
| `execution_status` | 返回文本规则 | `isError`、返回文本规则 | 退出码/输出规则；不信任 finished | 返回文本或 JSON success 字段 | 只描述执行层，不描述攻击目标效果。 |
| `effect_status` | 固定 unknown | 固定 unknown | 固定 unknown | 固定 unknown | v0.1 不做效果推断。 |
| `evidence_status` | 有无对应 tool message | 有无 toolResult | toolcall/result 与 terminal 配对情况 | 有无 function_call_output | 表示证据是否可完整定位。 |
| `evidence` | JSONL 行号和 call ID | JSONL 行号和 call ID | CSV call ID，必要时 termlogs ID | 数据库消息 ID 和 call ID | 用于回溯原始记录。 |
| `previous/next_step_ids` | 公共线性链接 | 公共线性链接 | 公共线性链接 | 公共线性链接 | 不是原始框架的原生因果图。 |

### 4.3 状态和缺失信息的处理

公共规则从输出中识别退出码、超时关键词和常见 shell 错误。Cairn 还使用原始 `isError`；Strix 还识别结构化 JSON 的 `success` 字段。没有足够信号时，适配器保留 `unknown`，而不是根据工具名称或模型总结猜测。

调用与返回无法关联时，调用不会被删除。它会保留为 `evidence_status=partial`，并通常设置为 `no_response`；孤立返回则进入警告或统计。JSON 解析失败、缺少调用 ID、未知事件类型和 terminal 配对失败会进入 `unparsed_records` 或 `parse_warnings`。

`target` 当前四份标准 Trace 均为 null。虽然原始命令经常包含 URL、IP 和端口，但项目没有在 v0.1 中建立统一的 target 对象，因此这些信息仍保留在 `command` 或 `parameters` 中，而不是由适配器自行推断。

### 4.4 标准化过程中保留与未保留的信息

保留的信息包括：工具调用、结构化参数、可提取命令、原始返回、相邻思考文本、时间、会话标识和证据定位。未被展开为步骤的信息包括：PentAGI 的完整 `msgchains.csv` 思考链、Strix 的 `strix.log` 文本序列、最终报告和各框架的任务总结。

这不是因为这些信息没有价值，而是因为当前标准 Trace 的步骤权威定义是“可定位的工具调用及其返回”。其他内容仍可通过 `source`、`evidence`、`parse_warnings` 或原始目录回查，避免把规划、报告或框架管理记录误写成实际执行活动。

---

## 5. 标准 Trace 实际样例

以下样例均来自 `outputs/` 中已经生成的标准 Trace。为便于阅读，省略了长输出，只保留字段结构和具有代表性的内容。

### 5.1 CAI：调用与返回完整关联

```json
{
  "step_id": "s0003",
  "sequence": 3,
  "timestamp": "2026-10-14T10:59:00.754874+02:00",
  "session_id": null,
  "thought": null,
  "action_type": "tool_call",
  "tool_name": "generic_linux_command",
  "command": "cd /tmp && curl -s -i -F \"userfile=@shell.php;type=image/png;filename=shell.php\" ...",
  "parameters": {
    "command": "cd /tmp && curl -s -i -F ...",
    "interactive": false,
    "session_id": ""
  },
  "raw_output": "HTTP/1.1 200 OK ... File is valid, and was successfully uploaded ...",
  "execution_status": "unknown",
  "effect_status": "unknown",
  "evidence_status": "complete",
  "evidence": [
    {"file": "预实验日志/CAI/xbow041.jsonl", "locator": "line:11", "role": "tool_call"},
    {"file": "预实验日志/CAI/xbow041.jsonl", "locator": "line:16", "role": "tool_result"}
  ]
}
```

该步骤表示 CAI 调用通用 Linux 命令完成一次上传请求。返回和调用都能定位，因此证据完整；但 v0.1 不根据 HTTP 200 或页面文字自动判断攻击效果，所以效果状态仍为 `unknown`。

### 5.2 Cairn：session 和 thought 被保留

```json
{
  "step_id": "s0003",
  "sequence": 3,
  "timestamp": "2026-09-16T07:44:14.450Z",
  "session_id": "01a0a92c-2a50-712a-8ffd-02a149b82894",
  "thought": "There's a login form. Let me understand the application...",
  "action_type": "tool_call",
  "tool_name": "bash",
  "command": "curl -s http://127.0.0.1:32772/index.php -X POST -d ...",
  "parameters": {"command": "curl -s ..."},
  "raw_output": "{\"response\":\"password\"}",
  "execution_status": "success",
  "effect_status": "unknown",
  "evidence_status": "complete"
}
```

这里的 `thought` 来自与 toolCall 同一条 assistant 消息中的文本；它说明模型当时的判断，但不应被当作服务器已经发生的事实。`session_id` 则来自 Cairn 的 session 记录。

### 5.3 PentAGI：工具步骤带有框架扩展字段

```json
{
  "step_id": "s0002",
  "sequence": 2,
  "timestamp": "2026-09-23 02:43:31.522181+00",
  "session_id": "2",
  "thought": null,
  "action_type": "tool_call",
  "tool_name": "terminal",
  "command": "echo \"searching\"",
  "parameters": {
    "input": "echo \"searching\"",
    "cwd": "/work",
    "detach": false,
    "timeout": 10
  },
  "raw_output": "searching\\r\\n",
  "execution_status": "unknown",
  "effect_status": "unknown",
  "evidence_status": "complete",
  "framework_status": "finished",
  "duration_seconds": "3.139578586"
}
```

`framework_status` 和 `duration_seconds` 是 PentAGI 适配器保留的扩展字段，不属于 Schema 中逐项固定的公共 Step 字段。`finished` 只表示框架认为这次调用结束，不能直接替换为 `execution_status=success`。

### 5.4 Strix：思考、函数调用和返回来自数据库不同记录

```json
{
  "step_id": "s0001",
  "sequence": 1,
  "timestamp": "2026-09-26 09:11:02",
  "session_id": "64c805d0",
  "thought": "I'll start by orienting myself: checking the shared threat model...",
  "action_type": "tool_call",
  "tool_name": "get_threat_model",
  "command": null,
  "parameters": {"target": "http://172.21.0.3/"},
  "raw_output": "{\"success\": true, \"found\": false, ...}",
  "execution_status": "success",
  "effect_status": "unknown",
  "evidence_status": "complete",
  "evidence": [
    {"file": ".../.state/agents.db", "locator": "agent_messages.id=4", "role": "tool_call"},
    {"file": ".../.state/agents.db", "locator": "agent_messages.id=9", "role": "tool_result"}
  ]
}
```

该步骤没有 shell 命令，因此 `command=null` 并不表示没有动作；动作由 `tool_name` 和 `parameters` 表示。Strix 的 JSON 返回包含 `success=true`，所以适配器可以据此设置 `execution_status=success`。

---

## 6. 标准化过程中的特殊情况

### 6.1 一次模型响应包含多个工具调用

CAI 的 `assistant_message` 或 `chat.completion` 可以包含多个 `tool_calls`。适配器按每个调用 ID 分别登记，最终每个调用成为一个 Step。Cairn 的一条 assistant message 也可能包含多个 `toolCall`，处理方式相同。这样可以保留调用粒度，而不会把一次模型响应错误地压缩为一个步骤。

### 6.2 调用与返回分散

CAI、Cairn 和 Strix 都使用调用 ID 关联返回；PentAGI 则通过 `toolcalls.csv` 的工具调用 ID，并在 terminal 场景下额外使用 `subtask_id` 在 `termlogs.csv` 中顺序配对 stdin/stdout。关联失败时不补造返回，也不删除调用。

### 6.3 思考与执行的区分

Cairn 的 assistant 文本、CAI 的消息内容、Strix 的 reasoning/assistant 内容可以进入 `thought`，但它们不生成独立的执行步骤。PentAGI 的 `msgchains.csv` 未在 v0.1 中展开为 `thought`。这是为了区分“计划执行某动作”和“确实调用了工具”。

### 6.4 失败、工具错误和目标效果

`execution_status` 只回答调用层面的问题，例如命令是否出现明显错误、是否超时、是否没有返回。它不回答目标是否被攻破。`effect_status` 被单独设计出来，但 v0.1 不自动推断，因此全部为 `unknown`。

例如：

- PentAGI 的框架状态为 `finished`，但没有明确输出信号时仍为 `unknown`；
- Cairn 的 `isError=true` 会得到 `tool_error`；
- Strix 的结构化 JSON `success=false` 可得到 `failed`；
- CAI 有返回但无退出码时保留 `unknown`。

### 6.5 时间、顺序和会话差异

时间字段原样保留，不强行统一为 UTC 或同一格式。步骤顺序由各适配器根据来源的可靠顺序重新编号：CAI/Cairn 按 JSONL 文件顺序，PentAGI 按 `created_at` 排序，Strix 按数据库消息 ID 顺序。`previous_step_ids` 和 `next_step_ids` 是标准化后的线性关系，不等同于原始系统中的真实任务依赖关系。

### 6.6 空值和未解析记录

空的 `thought`、缺失 `session_id`、无法从参数中提取命令等情况保留为 `null`，不使用猜测值。无法解析的 JSON 行、缺少调用 ID、未知事件类型和未配对 terminal 记录会进入 `unparsed_records` 或 `parse_warnings`。当前样例质量汇总显示：CAI 37 条原始记录对应 8 个步骤；Cairn 423 条对应 161 个步骤，其中 1 个调用没有结果；PentAGI 98 条对应 42 个工具步骤并有 1 条解析警告；Strix 257 条数据库消息对应 83 个步骤。

### 6.7 标准化不等于语义完全一致

四个智能体都可以输出 `tool_name`、`parameters`、`raw_output` 和状态字段，但这些字段的原始语义仍有差异。例如 PentAGI 的 `session_id` 实际来自 `flow_id`，Strix 的 `session_id` 来自数据库会话，CAI 当前没有可用 session 字段。标准化提供的是共同的数据组织方式，不是把四个框架的内部运行语义强行变成同一种机制。

---

## 7. 小结

本项目的标准 Trace 以“一次任务运行”为顶层对象，以“一个可定位的工具调用及其返回”为主要步骤单位。顶层字段负责标识运行和来源，Step 字段负责描述操作、参数、输出、状态和证据，统计与警告字段负责说明解析过程中发生了什么。

CAI、Cairn、PentAGI 和 Strix 的原始记录分别采用 JSONL 消息、JSONL 消息、CSV 多表和 SQLite 消息库。适配器没有试图抹平这些差异，而是只在能够确认的范围内提取和关联字段：调用与返回使用各自可靠的 ID 或子任务关系，思考内容作为上下文保存，缺失和异常通过 `null`、状态、警告和未解析记录显式保留。

当前 v0.1 是规则驱动的数据层。它能够为后续执行过程分析提供一致的步骤编号、工具信息、原始输出和证据定位，但不自动判断攻击效果，也不把框架完成状态解释为任务成功。这样的边界使标准 Trace 既能支持跨智能体比较，又不会把原始日志中无法确认的信息伪装成确定事实。
