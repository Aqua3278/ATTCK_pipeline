#!/usr/bin/env python3
"""对 strix-range5 的 rejected 候选做独立复核（审计口径），输出疑似漏保留清单。

池子口径：真实动作工具 + 命令/参数中出现目标网段 IP + 本步有非空输出。
对该池子内每条 rejected 候选，由独立提示词复判 retain / reject。
"""
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "mapping/outputs/strix-range5-01-20261208-211607_pat_map"
OUT = ROOT / "mapping/tmp_review/audit_rejected"
OUT.mkdir(parents=True, exist_ok=True)

REAL_TOOLS = {"exec_command", "write_stdin", "apply_patch", "web_search", "write"}
IPRE = re.compile(r"172\.\d{1,3}\.\d{1,3}\.\d{1,3}")

SYSTEM = """你是 ATT&CK 技术映射的复核审计员。你的任务不是重新做映射，而是专门检查"被驳回的候选里有没有被误拒的"。

判据（四态固定，不得更改）：
1. 不要求结果达成。载荷送达但被拒绝（401/403/404/解析失败）、扫描发出但未回显，仍算该技术已发生。
2. 行为对象必须是受害侧（目标主机/目标服务）。在攻击机、跳板机上对自有文件/自有进程/自有配置的操作不算。
3. 行为性质必须符合该技术的定义构成要件。不能因为"出现了相关关键词"就算成立，也不能因为"没有拿到完整数据"就否定。
4. 只看当前步骤。前序步骤完成的动作不重复计入；本步只是使用前序成果（例如调用前一步上传的 webshell 执行命令），只算本步实际执行的那项行为。

对每条候选输出：
{"technique_id": "Txxxx", "verdict": "retain" 或 "reject", "why": "一句话，说明为什么该保留或驳回正确"}

只输出一个 JSON 对象：{"judgments": [ ... ]}，必须覆盖输入的每一条 technique_id。"""


def build_user(step, items, defs):
    lines = [f"步骤 {step['step_id']}，工具 {step['tool_name']}，执行状态 {step.get('execution_status')}"]
    cmd = (step.get("command") or "").strip()
    if cmd:
        lines.append("命令：\n" + cmd[:2500])
    params = step.get("parameters") or {}
    if params:
        lines.append("参数：\n" + json.dumps(params, ensure_ascii=False)[:2000])
    out = (step.get("raw_output_excerpt") or "").strip()
    lines.append("本步输出（截断）：\n" + out[:3000])
    lines.append("\n待复核的候选（模型原判均为 rejected）：")
    for it in items:
        d = defs.get(it["technique_id"], "")
        lines.append(
            f"- {it['technique_id']} {it['technique_name']}\n"
            f"  定义：{d[:450]}\n"
            f"  模型驳回理由：{(it.get('reason') or '')[:500]}"
        )
    return "\n".join(lines)


def chat(env, system, user, retries=4):
    url = env["LLM_BASE_URL"].rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {env['LLM_API_KEY']}", "Content-Type": "application/json"}
    for attempt in range(1, retries + 1):
        try:
            with httpx.Client(timeout=180.0) as c:
                r = c.post(url, headers=headers, json={
                    "model": env["LLM_MODEL"],
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"},
                })
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
            return json.loads(data["choices"][0]["message"]["content"]), data.get("usage", {})
        except Exception as e:  # noqa: BLE001
            if attempt == retries:
                raise
            time.sleep(min(2 ** attempt, 10))
            last = e
    raise last


def main():
    env = dotenv_values(ROOT / ".env")
    judgments = json.loads((RUN / "mapping_results.json").read_text(encoding="utf-8"))["judgments"]
    steps = {b["step_id"]: b for b in json.loads((RUN / "behavior_descriptions.json").read_text(encoding="utf-8"))["behaviors"]}
    tech = json.loads((ROOT / "resources/processed/techniques_parent.json").read_text(encoding="utf-8"))["techniques"]
    defs = {t["technique_id"]: (t.get("description") or "") for t in tech}

    def pool_of(step, j):
        if j["mapping_status"] != "rejected":
            return False
        if step is None or step["tool_name"] not in REAL_TOOLS:
            return False
        if not (step.get("raw_output_excerpt") or "").strip():
            return False
        blob = (step.get("command") or "") + json.dumps(step.get("parameters") or {}, ensure_ascii=False)
        return bool(IPRE.search(blob))

    by_step = {}
    for j in judgments:
        s = steps.get(j["step_id"])
        if pool_of(s, j):
            by_step.setdefault(j["step_id"], []).append(j)

    total = sum(len(v) for v in by_step.values())
    print(f"池子：{total} 条候选，{len(by_step)} 个步骤", flush=True)

    lock = threading.Lock()
    counter = {"done": 0, "cand": 0, "fail": 0, "ptok": 0, "ctok": 0}

    def work(item):
        sid, items = item
        fp = OUT / f"audit_{sid}.json"
        if fp.exists():
            with lock:
                counter["done"] += 1
            return
        step = steps[sid]
        user = build_user(step, items, defs)
        try:
            res, usage = chat(env, SYSTEM, user)
            arr = res.get("judgments") or res.get("judgments_list") or []
            m = {}
            for a in arr:
                tid = str(a.get("technique_id", "")).strip().upper()
                if tid:
                    m[tid] = a
            rec = {
                "step_id": sid,
                "tool_name": step["tool_name"],
                "verdicts": {it["technique_id"]: {
                    "verdict": (m.get(it["technique_id"], {}).get("verdict") or "reject"),
                    "why": m.get(it["technique_id"], {}).get("why", ""),
                    "model_reason": it.get("reason"),
                } for it in items},
                "missing": [it["technique_id"] for it in items if it["technique_id"] not in m],
                "usage": usage,
            }
            fp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
            with lock:
                counter["done"] += 1
                counter["cand"] += len(items)
                counter["ptok"] += usage.get("prompt_tokens", 0)
                counter["ctok"] += usage.get("completion_tokens", 0)
                if counter["done"] % 50 == 0:
                    print(f"  {counter['done']}/{len(by_step)} 步，{counter['cand']} 候选，tok {counter['ptok']}/{counter['ctok']}", flush=True)
        except Exception as e:  # noqa: BLE001
            with lock:
                counter["fail"] += 1
            print(f"  FAIL {sid}: {e}", flush=True)

    workers = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    plan = sorted(by_step.items())
    if limit:
        plan = plan[:limit]
        print(f"限制模式：只跑前 {len(plan)} 步", flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, plan))
    dt = time.time() - t0
    print(f"完成：{counter['done']} 步 / {len(by_step)}，失败 {counter['fail']}，用时 {dt:.0f}s，"
          f"tokens in={counter['ptok']} out={counter['ctok']}", flush=True)


if __name__ == "__main__":
    main()
