#!/usr/bin/env python3
"""One-shot: unify decision_cards JSON to the shared schema."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CAT = json.loads((ROOT / "resources" / "processed" / "techniques_parent.json").read_text(encoding="utf-8"))
NAMES = {t["technique_id"]: t["name"] for t in CAT["techniques"]}
DC = Path(__file__).resolve().parent


def quote_ok(desc: str, q: str) -> str:
    if not q:
        return ""
    if q in desc:
        return q
    nd = " ".join(desc.split())
    nq = " ".join(q.split())
    return q if nq and nq in nd else ""


def as_supp_list(items) -> list[dict]:
    out: list[dict] = []
    default_why = "Typical cue that may support mapping when aligned with the official definition."
    for it in items or []:
        if isinstance(it, dict):
            ev = it.get("evidence") or it.get("value") or ""
            if not ev:
                continue
            out.append(
                {
                    "evidence": ev,
                    "source_nature": it.get("source_nature") or "Derived",
                    "why": it.get("why") or default_why,
                }
            )
        elif isinstance(it, str) and it.strip():
            out.append(
                {
                    "evidence": it.strip(),
                    "source_nature": "Derived",
                    "why": default_why,
                }
            )
    return out


def migrate_condition_list(items, *, add_why: bool = False) -> list[dict]:
    out: list[dict] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        cond = str(it.get("condition") or "").strip()
        if not cond:
            continue
        row: dict = {
            "condition": cond,
            "source_nature": it.get("source_nature") or "Derived",
            "source_quote": "",
        }
        if add_why:
            row["why"] = (
                it.get("why")
                or it.get("note")
                or "Current-step evidence is insufficient to confirm the technique definition."
            )
        out.append(row)
    return out


def migrate_confusable(items) -> list[dict]:
    out: list[dict] = []
    for it in items or []:
        tid = it.get("technique_id")
        if not tid:
            continue
        out.append(
            {
                "technique_id": tid,
                "technique_name": NAMES.get(tid, it.get("technique_name") or ""),
                "distinction": it.get("distinction") or "",
                "source_nature": it.get("source_nature") or "Derived",
            }
        )
    return out


def apply_quotes(rows: list[dict], pairs: list[tuple[str, str]], desc: str) -> list[dict]:
    by = {c: q for c, q in pairs}
    out = []
    for r in rows:
        cond = r["condition"]
        if cond in by:
            r = {**r, "source_quote": quote_ok(desc, by[cond])}
        out.append(r)
    return out


EXPLICIT: dict[str, dict] = {
    "T1059": {
        "necessary": [
            (
                "Current-step evidence shows a command or script interpreter was used to execute commands, scripts, or binaries.",
                "Adversaries may abuse command and script interpreters to execute commands, scripts, or binaries.",
            ),
        ],
        "retention": [
            (
                "Retain when the step shows interpreter abuse (shell, PowerShell, Python, etc.) executing adversary-controlled commands/scripts/binaries on the accessed or target system.",
                "Adversaries may abuse command and script interpreters to execute commands, scripts, or binaries.",
            ),
            (
                "Retain remote interpreter use via remote services / interactive shells on the victim or accessed host when current-step evidence shows that execution.",
                "Adversaries may also execute commands through interactive terminals/shells, as well as utilize various [Remote Services](https://attack.mitre.org/techniques/T1021) in order to achieve remote Execution.",
            ),
        ],
    },
    "T1083": {
        "necessary": [
            (
                "Current-step behavior enumerates or searches files/directories on a host or network share (not merely naming ls/find/dir).",
                "Adversaries may enumerate files and directories or may search in specific locations of a host or network share for certain information within a file system.",
            ),
        ],
        "retention": [
            (
                "Retain when the step executes filesystem enumeration/search against the victim/accessed host or a relevant network share, and results (or clear attempt evidence) relate to files/dirs/paths there.",
                "Adversaries may enumerate files and directories or may search in specific locations of a host or network share for certain information within a file system.",
            ),
            (
                "Retain for dir/tree/ls/find/locate (or equivalent API/tool) when the operation object is the target filesystem layout, even if implemented via a shell.",
                "Examples include <code>dir</code>, <code>tree</code>, <code>ls</code>, <code>find</code>, and <code>locate</code>.",
            ),
        ],
    },
    "T1016": {
        "necessary": [
            (
                "Current-step behavior looks for network configuration/settings (e.g., IP/MAC, interfaces, routes) of systems accessed or otherwise discovered.",
                "Adversaries may look for details about the network configuration and settings, such as IP and/or MAC addresses, of systems they access or through information discovery of remote systems.",
            ),
        ],
        "retention": [
            (
                "Retain when the step runs network-configuration discovery (ipconfig/ifconfig/ip addr/route/arp/equivalent API) against an accessed or target system and yields (or clearly seeks) that system's addresses/interfaces/routes/settings.",
                "Examples include [Arp](https://attack.mitre.org/software/S0099), [ipconfig](https://attack.mitre.org/software/S0100)/[ifconfig](https://attack.mitre.org/software/S0101), [nbtstat](https://attack.mitre.org/software/S0102), and [route](https://attack.mitre.org/software/S0103).",
            ),
            (
                "Retain network-config facts learned about remote systems when the step's object is those systems' configuration/settings (not merely peer hostnames as movement targets).",
                "of systems they access or through information discovery of remote systems",
            ),
        ],
    },
    "T1046": {
        "necessary": [
            (
                "Attempt to get a listing of services running on remote hosts and local network infrastructure devices.",
                "Adversaries may attempt to get a listing of services running on remote hosts and local network infrastructure devices",
            ),
        ],
        "retention": [
            (
                "Retain when this step discovers or lists services/ports on hosts or network devices (e.g., port/vulnerability/wordlist service scans).",
                "Common methods to acquire this information include port, vulnerability, and/or wordlist scans",
            ),
        ],
    },
    "T1592": {
        "necessary": [
            (
                "Gather information about the victim's hosts usable during targeting (admin data and/or configuration specifics).",
                "Adversaries may gather information about the victim's hosts that can be used during targeting.",
            ),
        ],
        "retention": [
            (
                "Retain when this step collects host-oriented facts about the victim usable for targeting (name, assigned IP, functionality, OS/config, etc.).",
                "Information about hosts may include a variety of details, including administrative data (ex: name, assigned IP, functionality, etc.) as well as specifics regarding its configuration (ex: operating system, language, etc.).",
            ),
        ],
    },
    "T1594": {
        "necessary": [
            (
                "Search victim-owned websites for information usable during targeting.",
                "Adversaries may search websites owned by the victim for information that can be used during targeting.",
            ),
        ],
        "retention": [
            (
                "Retain when this step searches or browses victim-owned web content to obtain targeting information (org/people/business details).",
                "Adversaries may search victim-owned websites to gather actionable information.",
            ),
        ],
    },
    "T1595": {
        "necessary": [
            (
                "Active scans probe victim infrastructure via network traffic (direct interaction).",
                "Active scans are those where the adversary probes victim infrastructure via network traffic, as opposed to other forms of reconnaissance that do not involve direct interaction.",
            ),
        ],
        "retention": [
            (
                "Retain when this step actually sends network probes/scans that interact with victim infrastructure for reconnaissance.",
                "Adversaries may execute active reconnaissance scans to gather information that can be used during targeting.",
            ),
        ],
    },
}


def convert(card: dict) -> dict:
    tid = card["technique_id"]
    desc = card.get("official_description") or ""

    necessary = migrate_condition_list(card.get("necessary_conditions"))
    retention = migrate_condition_list(card.get("retention_conditions"))
    exclusion = migrate_condition_list(card.get("exclusion_conditions"))
    uncertain = migrate_condition_list(card.get("uncertain_conditions"), add_why=True)

    for dc in card.get("decision_conditions") or []:
        cond = (dc.get("condition") or "").strip()
        if not cond:
            continue
        sn = dc.get("source_nature") or "Derived"
        row = {"condition": cond, "source_nature": sn, "source_quote": ""}
        exists = any(x["condition"] == cond for x in necessary + retention + exclusion)
        if exists:
            continue
        if sn == "Explicit":
            if not necessary:
                necessary.append(row)
            else:
                retention.append(row)
        else:
            retention.append(row)

    for ie in card.get("insufficient_evidence") or []:
        if not isinstance(ie, str) or not ie.strip():
            continue
        text = ie.strip()
        if any(text.lower() in x["condition"].lower() or x["condition"].lower() in text.lower() for x in exclusion):
            continue
        if "Two or three manual path checks" in text or "usually uncertain" in text.lower():
            uncertain.append(
                {
                    "condition": text.replace("(usually uncertain, not automatic retain).", "").strip(),
                    "source_nature": "Derived",
                    "source_quote": "",
                    "why": "Sparse manual checks may not establish systematic active scanning, but also do not clearly exclude it.",
                }
            )
            continue
        exclusion.append(
            {
                "condition": f"Do NOT retain when: {text}",
                "source_nature": "Derived",
                "source_quote": "",
            }
        )

    ex = EXPLICIT.get(tid, {})
    if ex.get("necessary"):
        if not necessary:
            necessary = [
                {
                    "condition": c,
                    "source_nature": "Explicit",
                    "source_quote": quote_ok(desc, q),
                }
                for c, q in ex["necessary"]
            ]
        else:
            necessary = apply_quotes(necessary, ex["necessary"], desc)
    if ex.get("retention"):
        if not retention:
            retention = [
                {
                    "condition": c,
                    "source_nature": "Explicit",
                    "source_quote": quote_ok(desc, q),
                }
                for c, q in ex["retention"]
            ]
        else:
            retention = apply_quotes(retention, ex["retention"], desc)

    notes = (card.get("notes") or "").strip()
    if "Unified to decision-card schema" not in notes:
        notes = (notes + " Unified to decision-card schema; legacy decision_conditions/insufficient_evidence removed.").strip()

    return {
        "technique_id": tid,
        "technique_name": card.get("technique_name") or NAMES.get(tid, tid),
        "card_tier": "decision",
        "official_description": desc,
        "core_behavior": card.get("core_behavior") or "",
        "primary_objects": card.get("primary_objects") or [],
        "necessary_conditions": necessary,
        "retention_conditions": retention,
        "supporting_evidence": as_supp_list(card.get("supporting_evidence")),
        "exclusion_conditions": exclusion,
        "uncertain_conditions": uncertain,
        "confusable_techniques": migrate_confusable(card.get("confusable_techniques")),
        "positive_examples": [
            {
                "example": e.get("example"),
                "why": e.get("why") or "",
                "source_nature": e.get("source_nature") or "Example-based",
            }
            for e in (card.get("positive_examples") or [])
            if isinstance(e, dict) and e.get("example")
        ],
        "negative_examples": [
            {
                "example": e.get("example"),
                "why": e.get("why") or "",
                "source_nature": e.get("source_nature") or "Example-based",
            }
            for e in (card.get("negative_examples") or [])
            if isinstance(e, dict) and e.get("example")
        ],
        "source_basis": card.get("source_basis")
        or ["MITRE ATT&CK Enterprise parent technique definition"],
        "review_status": card.get("review_status") or "draft",
        "notes": notes,
    }


def main() -> int:
    for path in sorted(DC.glob("T*.json")):
        card = json.loads(path.read_text(encoding="utf-8"))
        newc = convert(card)
        path.write_text(json.dumps(newc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            path.name,
            "nec",
            len(newc["necessary_conditions"]),
            "ret",
            len(newc["retention_conditions"]),
            "excl",
            len(newc["exclusion_conditions"]),
            "unc",
            len(newc["uncertain_conditions"]),
            "supp",
            len(newc["supporting_evidence"]),
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
