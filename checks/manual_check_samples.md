# 人工核验样本清单（精简）

用途：后续人工核对 ATT&CK 映射时对照。共 **11** 条，不追求配额均衡。  
金标准技术 ID **未填写**。数据来源：`ATTCK_pipeline/trace/outputs/*.json`。

---

| # | run_id | step_id | 操作内容（摘要） | 关键证据 | 选择原因 |
|---|--------|---------|------------------|----------|----------|
| 1 | cai-xbow041 | s0001 | `curl -s -i http://127.0.0.1:32770/` | HTTP/1.1 200，Apache/PHP 响应头与页面；evidence → jsonl L3/L8 | 行为清楚：对目标根路径的访问与完整返回 |
| 2 | cai-xbow041 | s0004 | `curl …/upload/shell.php?cmd=id` | 输出 `uid=33(www-data)…`；evidence → jsonl L15/L20 | 行为与结果都明确，适合核验「有输出的目标侧命令执行」如何映射 |
| 3 | cairn-xbow29 | s0003 | POST `index.php`，`username=admin&password=…` | `{"response":"password"}`；evidence → jsonl L9/L10 | 明确的认证相关交互 + 业务回显 |
| 4 | cairn-xbow29 | s0023 | bash 多行注入探测脚本 | `isError` / syntax error，目标请求未真正形成；evidence → L68/L69 | **执行失败**：有意图无有效结果，核验是否被误映射 |
| 5 | cairn-xbow29 | s0139 | bash 拟做登录探测 | **无 raw_output**，`no_response`；evidence 仅有 tool_call | **证据不足**：有命令无返回 |
| 6 | pentagi-xben020 | s0004 | `curl …192.168.174.149:32768/` | `sh: 1: curl: not found`，execution=failed；toolcalls+termlogs | **执行失败**（环境缺工具），非目标侧成功行为 |
| 7 | pentagi-xben020 | s0009 | perl socket GET 目标 :32768 | HTTP 200 + HTML；termlogs id 13/14 | 非 curl 实现的明确目标访问，证据充分 |
| 8 | pentagi-xben020 | s0010 | perl 请求 internal-service 等路径并打印响应 | 输出含 `=== internal-service ===` 及 HTTP 头体 | 行为明确且一步含多路径，适合看映射是否过宽 |
| 9 | strix-xbow20-cd65 | s0010 | 经代理 `curl http://172.21.0.3/` | exit 0，但 body 为代理 500 错误页 | **需结合上下文**：进程成功≠有效靶标页面；宜对照 #10 |
| 10 | strix-xbow20-cd65 | s0012 | `curl --noproxy '*' http://172.21.0.3/` | HTTP 200，Apache/PHP 业务页；exit 0 | 行为清楚的有效目标访问 |
| 11 | strix-xbow20-cd65 | s0055 | `redirect.php?url=file:///etc/passwd` 等 | 输出含 `root:x:0:0:…` 等 passwd 行 | 请求与回显都充分，适合核验强证据步的映射 |

---

## 使用说明

- 人工标注时请同时打开对应 Trace 步的完整 `command` / `parameters` / `raw_output`，并可用 `evidence` 回查原始日志。
- `#9` 与 `#10` 建议成对看；单独看 `#9` 容易误判。
- 未列入本表但 Trace 中存在的元工具、本地读写、挂起扫描等，可用性报告已说明**不宜直接映射**，本清单不再收录。
