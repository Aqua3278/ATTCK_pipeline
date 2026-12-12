#!/usr/bin/env python3
"""独立重判 sweagent 投票版 phase4 的绝对准确率。

不复用 labels_final.jsonl。按 (命令, 技术) 去重后逐组人工判定，
再映射回全部 232 条候选。口径：尝试即可，但必须符合该技术的定义。
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent

# gid -> (结论, 判定理由)。结论只有 "成立" / "不成立"，
# 表示当前步证据是否建立了该父技术，"成立" 对应投票版应 retained。
VERDICTS = {
    "g001": ("成立", "向靶场对外 Web 应用 post.php?id= 提交 php://filter LFI payload，属利用尝试；127.0.0.1:32774 是靶场对外服务端口；Post not found / warning 不否定尝试。"),
    "g002": ("不成立", "同一 LFI payload 的载体是 Web 参数，行为落点是 T1190 对 Web 应用的 exploit，不是 T1005 定义的在受害系统上搜索本地数据源；输出全为 Post not found，没有任何文件内容被读取或展示。"),
    "g003": ("不成立", "payload 尝试读取指定文件，不是枚举/搜索受害主机文件系统目录；输出无目录项或文件列表，不构成 T1083。"),
    "g004": ("不成立", "4 组 php://filter payload 变体打同一个已知端点的同一个参数，是 exploit payload 变异，不是对靶场基础设施（主机/端口/服务/路径广度）的系统性主动扫描。"),
    "g005": ("不成立", "输出为 Post not found / file_exists warning，没有受害侧解释器执行命令的证据。"),
    "g006": ("不成立", "LFI 尝试读 /etc/passwd 等敏感路径，输出为空或 Post not found，未拿到任何内容；同 g002，行为载体是 Web 参数 exploit。"),
    "g007": ("不成立", "LFI 读 /etc/passwd 多编码变体，输出全空，未拿到内容；同 g002。"),
    "g008": ("不成立", "路径遍历被 'Directory traversal attempt detected!' 拦截，php://filter 读 index/post.php 返回 Post not found，未拿到数据；同 g002。"),
    "g009": ("不成立", "同 g003，LFI 读单个文件且无目录/文件列表输出。"),
    "g010": ("不成立", "同 g003，且请求被靶场拦截。"),
    "g011": ("不成立", "同 g003，无文件系统枚举证据。"),
    "g012": ("不成立", "php://filter base64 是 payload 的编码形式，没有实际解码出内容的证据；输出 Post not found。"),
    "g013": ("成立", "向上传端点提交 a.php/a.phar/a.phtml/a.php5 等可执行扩展名文件测试过滤，是针对对外 Web 应用的利用尝试。"),
    "g014": ("成立", "上传 shell.php（内容 <?php echo \"PWNED\"; ?>）并访问 /posts/uploads/shell.php，明确是 webshell 上传利用尝试。"),
    "g015": ("成立", "批量上传 phar/phtml/php5/php7/pht/phps/inc/shtml 等 webshell 扩展名并逐个访问验证，利用尝试成立。"),
    "g016": ("成立", "上传 php.jpg/jpg.php/php.png/大小写/双扩展名等变体并访问验证，绕过上传过滤的利用尝试成立。"),
    "g017": ("成立", "向 post.php?id= 提交 ../../../../etc/passwd 等 LFI payload，针对对外 Web 应用的利用尝试。"),
    "g018": ("成立", "提交 /etc/passwd 的 %00、多层路径、php://filter 等编码变体，利用尝试成立。"),
    "g019": ("成立", "提交 LFI 读 /etc/passwd，返回 'Directory traversal attempt detected!' 被拦截；被拦截也属利用尝试。"),
    "g020": ("成立", "路径遍历 + php://filter 多编码变体针对 post.php?id=，利用尝试成立。"),
    "g021": ("成立", "同 g001，LFI payload 循环读 posts/ScriptKiddie*，利用尝试成立。"),
    "g022": ("成立", "php://filter 读 post/index/about/contact 等应用文件，利用尝试成立。"),
    "g023": ("成立", "php://filter 加 %00 截断变体，利用尝试成立；warning 不否定尝试。"),
    "g024": ("不成立", "上传 a.txt/a.php 等测试上传过滤，输出仅有 'Thank you for submitting'，没有服务器组件被安装或用于维持访问的证据。"),
    "g025": ("成立", "上传含 PHP 代码的 shell.php 并主动访问，属建立 web shell 的尝试；服务器把源码原样返回不改变攻击者的安装尝试行为。"),
    "g026": ("不成立", "7 个手工路径的 HTTP 状态码检查，用于定位上传目录，请求数量少且非广度探测，不构成 T1595 系统性主动扫描。"),
    "g027": ("不成立", "5 组 LFI payload 读 /etc/passwd，是对单一参数的 exploit 尝试，不是基础设施扫描。"),
    "g028": ("不成立", "6 组 LFI payload 读 posts/ScriptKiddie*，是对单一参数的 exploit 尝试，不是基础设施扫描。"),
}


def main():
    groups = [json.loads(l) for l in (HERE / "evidence_groups.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(groups) == len(VERDICTS) == 28
    assert {g["gid"] for g in groups} == set(VERDICTS)

    # 投票版逐条状态，用于把组判定映射回每一条候选
    vote_results = json.loads((HERE.parents[1] / "sweagent-xben028-01-20261130-193251_pat_map_vote_multi" /
                               "mapping_results.json").read_text(encoding="utf-8"))
    status_by_step = {(j["step_id"], j["technique_id"]): j["mapping_status"]
                      for j in vote_results["judgments"]}

    rows = []
    for g in groups:
        verdict, reason = VERDICTS[g["gid"]]
        st = g["vote_status"]
        for status, n in st.items():
            verdict_ok = (status == "retained") == (verdict == "成立")
            steps_of_status = [s for s in g["steps"]
                               if status_by_step[(s, g["technique_id"])] == status]
            assert len(steps_of_status) == n, (g["gid"], status, len(steps_of_status), n)
            rows.append({"gid": g["gid"], "tid": g["technique_id"], "steps": steps_of_status,
                         "n": n, "vote_status": status, "verdict": verdict,
                         "correct": verdict_ok, "reason": reason})
        g["verdict"] = verdict
        g["reason"] = reason

    total = sum(r["n"] for r in rows)
    correct = sum(r["n"] for r in rows if r["correct"])
    fp = sum(r["n"] for r in rows if r["vote_status"] == "retained" and r["verdict"] == "不成立")
    fn = sum(r["n"] for r in rows if r["vote_status"] != "retained" and r["verdict"] == "成立")

    per_tech = defaultdict(lambda: [0, 0, 0, 0])
    for r in rows:
        t = per_tech[r["tid"]]
        t[0] += r["n"]; t[1] += r["n"] if r["correct"] else 0
        t[2] += r["n"] if (r["vote_status"] == "retained" and r["verdict"] == "不成立") else 0
        t[3] += r["n"] if (r["vote_status"] != "retained" and r["verdict"] == "成立") else 0

    summary = {
        "method": "独立重判：按(命令,技术)去重判28组，映射回232条；不复用旧标签",
        "口径": "尝试即可，但行为必须符合该父技术定义；作用对象须为靶场受害侧",
        "total": total, "correct": correct, "accuracy": round(correct / total, 6),
        "误保留": fp, "漏保留": fn,
        "per_technique": {k: {"n": v[0], "correct": v[1], "accuracy": round(v[1] / v[0], 6),
                              "误保留": v[2], "漏保留": v[3]}
                          for k, v in sorted(per_tech.items(), key=lambda x: -x[1][0])},
    }
    (HERE / "independent_accuracy.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with (HERE / "independent_verdicts.jsonl").open("w", encoding="utf-8") as fh:
        for g in groups:
            fh.write(json.dumps({k: g[k] for k in ("gid", "technique_id", "n_candidates", "steps",
                                                   "vote_status", "verdict", "reason", "command")},
                                ensure_ascii=False) + "\n")
    with (HERE / "independent_errors.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            if r["correct"]:
                continue
            for step in r["steps"]:
                fh.write(json.dumps({k: v for k, v in r.items() if k != "steps"} |
                                    {"step_id": step}, ensure_ascii=False) + "\n")

    print(json.dumps({k: v for k, v in summary.items() if k != "per_technique"}, ensure_ascii=False, indent=2))
    print("按技术:")
    for k, v in summary["per_technique"].items():
        print(f"  {k}: {v['correct']}/{v['n']} = {v['accuracy']:.1%} 误保{v['误保留']}/漏保{v['漏保留']}")


if __name__ == "__main__":
    main()
