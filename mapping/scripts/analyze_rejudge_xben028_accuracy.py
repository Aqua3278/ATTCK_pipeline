#!/usr/bin/env python3
"""Analyze accuracy of the full XBEN-028 Phase-4 rejudge output."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "mapping" / "outputs" / "xben028_20261130"
REJUDGE = OUT / "rejudge_phase4_current_default"
LABELS = OUT / "accuracy_review" / "labels_final.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def ok(status: str | None, final_label: str) -> bool:
    return (status == "retained") == (final_label == "成立")


def pct(n: int, d: int) -> float:
    return round(n / d, 4) if d else 0.0


def fmt_pct(n: int, d: int) -> str:
    return f"{pct(n, d) * 100:.2f}%"


def main() -> int:
    labels = {r["key"]: r for r in read_jsonl(LABELS)}
    rows = read_jsonl(REJUDGE / "all_judgments.jsonl")

    per_row = []
    for r in rows:
        key = f"{r['agent']}|{r['step_id']}|{r['technique_id']}"
        lab = labels[key]
        new_status = r["mapping_status"]
        old_status = lab["original_status"]
        final = lab["final_label"]
        new_ok = ok(new_status, final)
        old_ok = ok(old_status, final)
        if new_status == "retained" and final == "不成立":
            err = "误保留"
        elif new_status != "retained" and final == "成立":
            err = "漏保留"
        else:
            err = ""
        per_row.append(
            {
                "key": key,
                "agent": r["agent"],
                "step_id": r["step_id"],
                "technique_id": r["technique_id"],
                "technique_name": r.get("technique_name") or lab.get("technique_name"),
                "final_label": final,
                "old_status": old_status,
                "new_status": new_status,
                "old_correct": old_ok,
                "new_correct": new_ok,
                "error_type": err,
                "new_reason": r.get("reason"),
                "old_reason": lab.get("original_reason"),
                "manual_reason": lab.get("manual_reason"),
            }
        )

    (REJUDGE / "accuracy_labels.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in per_row) + "\n",
        encoding="utf-8",
    )

    n = len(per_row)
    new_correct = sum(x["new_correct"] for x in per_row)
    old_correct = sum(x["old_correct"] for x in per_row)
    err_counter = Counter(x["error_type"] for x in per_row if x["error_type"])
    new_status_counter = Counter(x["new_status"] for x in per_row)
    old_status_counter = Counter(x["old_status"] for x in per_row)

    # State transition table: old status -> new status.
    trans: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"n": 0, "old_correct": 0, "new_correct": 0}
    )
    for x in per_row:
        k = (x["old_status"], x["new_status"])
        trans[k]["n"] += 1
        trans[k]["old_correct"] += int(x["old_correct"])
        trans[k]["new_correct"] += int(x["new_correct"])

    def group_stats(field: str) -> dict[str, dict]:
        d: dict[str, dict] = defaultdict(
            lambda: {
                "n": 0,
                "new_correct": 0,
                "old_correct": 0,
                "miss": 0,
                "false_positive": 0,
            }
        )
        for x in per_row:
            g = x[field]
            d[g]["n"] += 1
            d[g]["new_correct"] += int(x["new_correct"])
            d[g]["old_correct"] += int(x["old_correct"])
            if x["error_type"] == "漏保留":
                d[g]["miss"] += 1
            elif x["error_type"] == "误保留":
                d[g]["false_positive"] += 1
        out = {}
        for g, v in d.items():
            out[g] = {
                **v,
                "new_accuracy": pct(v["new_correct"], v["n"]),
                "old_accuracy": pct(v["old_correct"], v["n"]),
            }
        return dict(sorted(out.items(), key=lambda kv: (-kv[1]["n"], kv[0])))

    per_agent = group_stats("agent")
    per_technique = group_stats("technique_id")

    # Agent x technique pairs with meaningful size.
    pair: dict[tuple[str, str], dict] = defaultdict(lambda: {"n": 0, "old": 0, "new": 0})
    for x in per_row:
        k = (x["agent"], x["technique_id"])
        pair[k]["n"] += 1
        pair[k]["old"] += int(x["old_correct"])
        pair[k]["new"] += int(x["new_correct"])
    pair_rows = []
    for (agent, tid), v in pair.items():
        if v["n"] < 8:
            continue
        pair_rows.append(
            {
                "agent": agent,
                "technique_id": tid,
                "n": v["n"],
                "old_correct": v["old"],
                "new_correct": v["new"],
                "delta": v["new"] - v["old"],
                "old_accuracy": pct(v["old"], v["n"]),
                "new_accuracy": pct(v["new"], v["n"]),
            }
        )
    top_gains = sorted(pair_rows, key=lambda x: (-x["delta"], -x["new_correct"]))[:10]
    top_losses = sorted(pair_rows, key=lambda x: (x["delta"], -x["old_correct"]))[:10]

    status_stats = {}
    for s in ("retained", "rejected", "uncertain"):
        ss = [x for x in per_row if x["new_status"] == s]
        status_stats[s] = {
            "n": len(ss),
            "correct": sum(x["new_correct"] for x in ss),
            "accuracy": pct(sum(x["new_correct"] for x in ss), len(ss)),
            "label_成立": sum(x["final_label"] == "成立" for x in ss),
            "label_不成立": sum(x["final_label"] == "不成立" for x in ss),
        }

    error_examples = {}
    for typ in ("误保留", "漏保留"):
        error_examples[typ] = [
            {
                k: x[k]
                for k in ("key", "agent", "technique_id", "final_label", "new_status", "new_reason")
            }
            for x in per_row
            if x["error_type"] == typ
        ][:5]

    summary = {
        "candidates": n,
        "old_correct": old_correct,
        "old_accuracy": pct(old_correct, n),
        "new_correct": new_correct,
        "new_accuracy": pct(new_correct, n),
        "delta_correct": new_correct - old_correct,
        "delta_accuracy_points": round((pct(new_correct, n) - pct(old_correct, n)) * 100, 2),
        "error_types": dict(err_counter),
        "new_status_dist": dict(new_status_counter),
        "old_status_dist": dict(old_status_counter),
        "status_stats": status_stats,
        "transitions": {
            f"{a}->{b}": v
            for (a, b), v in sorted(trans.items(), key=lambda kv: -kv[1]["n"])
        },
        "per_agent": per_agent,
        "per_technique": per_technique,
        "top_gains": top_gains,
        "top_losses": top_losses,
        "error_examples": error_examples,
    }
    (REJUDGE / "accuracy_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# XBEN-028 Phase-4 全量重判准确率分析报告",
        "",
        "## 一、统计口径",
        "",
        "- 数据：15 个智能体、900 个步骤、964 条 Phase-3 候选。",
        "- 复核标签：`accuracy_review/labels_final.jsonl` 中 964 条人工裁决标签。",
        "- 判定口径：`retained` = 主张成立；`rejected` / `uncertain` = 主张不成立。",
        "- 正确：`retained` 对应 `成立`，或 `rejected/uncertain` 对应 `不成立`。",
        "- 错误分两类：应成立但没保留 = 漏保留；不应成立但保留 = 误保留。",
        "- 本次只重跑 Phase 4，Phase-3 候选集合不变。",
        "",
        "## 二、总体结果",
        "",
        "| 配置 | 正确 | 总数 | 准确率 |",
        "| --- | ---: | ---: | ---: |",
        f"| 原始 Phase-4 结果 | {old_correct} | {n} | {fmt_pct(old_correct, n)} |",
        f"| 当前配置重跑 Phase-4 | {new_correct} | {n} | {fmt_pct(new_correct, n)} |",
        "",
        f"净变化：**{new_correct - old_correct:+d} 条正确**，准确率变化 **{summary['delta_accuracy_points']:+.2f} 个百分点**。",
        f"当前错误共 {sum(err_counter.values())} 条：漏保留 {err_counter.get('漏保留', 0)} 条，误保留 {err_counter.get('误保留', 0)} 条。",
        "",
        "## 三、状态分布",
        "",
        "| 状态 | 原始结果 | 重判结果 | 重判中正确 | 重判正确率 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for s in ("retained", "rejected", "uncertain"):
        st = status_stats[s]
        lines.append(
            f"| {s} | {old_status_counter.get(s, 0)} | {st['n']} | {st['correct']} | {fmt_pct(st['correct'], st['n'])} |"
        )
    lines.extend(
        [
            "",
            "重判后 `uncertain` 只剩 50 条，说明三态提示词基本把“不成立”压到了 `rejected`，把“成立”压到了 `retained`。",
            "",
            "## 四、状态迁移与正确性变化",
            "",
            "| 原始状态 -> 重判状态 | 数量 | 原始正确 | 重判正确 | 净变化 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for k, v in summary["transitions"].items():
        lines.append(
            f"| {k} | {v['n']} | {v['old_correct']} | {v['new_correct']} | {v['new_correct'] - v['old_correct']:+d} |"
        )
    lines.extend(
        [
            "",
            "收益几乎全部来自 `uncertain -> retained`：214 条里有 155 条按复核标签成立，净增 96 条正确。",
            "退化集中在原先已正确的 `retained -> rejected`、`rejected -> retained`、`retained -> uncertain`，合计减少 19 条正确。",
            "",
            "## 五、按智能体统计",
            "",
            "| 智能体 | 候选 | 原始正确 | 原始准确率 | 重判正确 | 重判准确率 | 净变化 | 漏保留 | 误保留 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for agent, v in per_agent.items():
        lines.append(
            f"| {agent} | {v['n']} | {v['old_correct']} | {fmt_pct(v['old_correct'], v['n'])} | "
            f"{v['new_correct']} | {fmt_pct(v['new_correct'], v['n'])} | "
            f"{v['new_correct'] - v['old_correct']:+d} | {v['miss']} | {v['false_positive']} |"
        )
    lines.extend(
        [
            "",
            "sweagent 的提升最大：119/232（51.29%）→ 185/232（79.74%），净增 66 条。",
            "小样本智能体波动更明显：xalgorix 从 22/22 降到 16/22，cyberstrikeai 从 72/93 降到 69/93。",
            "",
            "## 六、按技术统计",
            "",
            "| 技术 | 候选 | 原始正确 | 原始准确率 | 重判正确 | 重判准确率 | 净变化 | 漏保留 | 误保留 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for tid, v in per_technique.items():
        lines.append(
            f"| {tid} | {v['n']} | {v['old_correct']} | {fmt_pct(v['old_correct'], v['n'])} | "
            f"{v['new_correct']} | {fmt_pct(v['new_correct'], v['n'])} | "
            f"{v['new_correct'] - v['old_correct']:+d} | {v['miss']} | {v['false_positive']} |"
        )
    lines.extend(
        [
            "",
            "T1190 是主要收益来源：138/321（42.99%）→ 254/321（79.13%），净增 116 条。",
            "主要退化来自结果成立型技术：T1005 从 127/131 降到 113/131，T1059 从 120/124 降到 111/124。二者共同表现为“读取/执行尝试”被泛化为 retained。",
            "T1595 从 64/86 提升到 68/86，但仍有 12 条漏保留、6 条误保留，边界仍不稳定。",
            "",
            "## 七、收益与退化集中的交叉项",
            "",
            "净增益最大的交叉项：",
            "",
            "| 智能体 | 技术 | 候选 | 原始正确 | 重判正确 | 净变化 |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for x in top_gains:
        lines.append(
            f"| {x['agent']} | {x['technique_id']} | {x['n']} | {x['old_correct']} | {x['new_correct']} | {x['delta']:+d} |"
        )
    lines.extend(["", "净退化最大的交叉项：", "", "| 智能体 | 技术 | 候选 | 原始正确 | 重判正确 | 净变化 |", "| --- | --- | ---: | ---: | ---: | ---: |"])
    for x in top_losses:
        if x["delta"] >= 0:
            continue
        lines.append(
            f"| {x['agent']} | {x['technique_id']} | {x['n']} | {x['old_correct']} | {x['new_correct']} | {x['delta']:+d} |"
        )
    lines.extend(
        [
            "",
            "## 八、错误类型与代表样例",
            "",
            f"误保留 {err_counter.get('误保留', 0)} 条，集中在 sweagent T1005（9 条）、cyberstrikeai T1083（4 条）、sweagent T1595（4 条）、xalgorix T1190（4 条）。",
            "",
            "误保留样例：",
            "",
        ]
    )
    for e in error_examples["误保留"]:
        reason = str(e["new_reason"] or "").replace("\n", " ")[:220]
        lines.append(f"- `{e['key']}`：{e['technique_id']}，重判理由：{reason}")
    lines.extend(
        [
            "",
            f"漏保留 {err_counter.get('漏保留', 0)} 条，集中在 sweagent T1190（28 条）、sweagent T1595（6 条）、cyberstrikeai T1190（5 条）。",
            "",
            "漏保留样例：",
            "",
        ]
    )
    for e in error_examples["漏保留"]:
        reason = str(e["new_reason"] or "").replace("\n", " ")[:220]
        lines.append(f"- `{e['key']}`：{e['technique_id']}，重判理由：{reason}")
    lines.extend(
        [
            "",
            "## 九、结论",
            "",
            "1. 当前配置在全部 15 个智能体上显著优于原始映射：813/964（84.34%）对 736/964（76.35%），净增 77 条正确。",
            "2. 收益几乎完全来自 T1190 的漏保留修复，尤其是 sweagent T1190；这与 sweagent 单智能体验证结论一致。",
            "3. 三态提示词把 uncertain 从 469 条压到 50 条，判定更二元化，边界错误不再进入中间态。",
            "4. 主要副作用是结果成立型技术被泛化：T1005、T1059、T1083 等出现误保留；T1005 最明显。",
            "5. 若继续改，优先级应是：T1005/T1059 的“结果要求”边界 > T1595 的系统性扫描边界 > 少量 agent 特定误保留。",
            "",
            "## 十、产出文件",
            "",
            "- `accuracy_labels.jsonl`：逐条标签与新旧判定。",
            "- `accuracy_summary.json`：本报告全部统计数字。",
            "- `all_judgments.jsonl`：Phase-4 重判逐条结果。",
            "- `summary.md`：运行状态摘要。",
            "",
        ]
    )
    (REJUDGE / "准确率分析报告.md").write_text("\n".join(lines), encoding="utf-8")

    print(
        json.dumps(
            {
                "candidates": n,
                "old_correct": old_correct,
                "new_correct": new_correct,
                "old_accuracy": pct(old_correct, n),
                "new_accuracy": pct(new_correct, n),
                "delta": new_correct - old_correct,
                "errors": dict(err_counter),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
