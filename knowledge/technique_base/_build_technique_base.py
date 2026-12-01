#!/usr/bin/env python3
"""Deterministically build technique_base cards from official parent descriptions.

No LLM. Does not invent technique-specific success bars beyond the first-clause
of the official description plus generic evidence hygiene cues.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "resources" / "processed" / "techniques_parent.json"
OUT_DIR = Path(__file__).resolve().parent

_CITATION = re.compile(r"\(Citation:[^)]+\)")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_CODE = re.compile(r"</?code>")
_SPACE = re.compile(r"\s+")


def clean_desc(text: str) -> str:
    text = text or ""
    text = _CITATION.sub("", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _CODE.sub("", text)
    text = text.replace("\r", "\n")
    text = _SPACE.sub(" ", text).strip()
    return text


def first_sentence(text: str) -> str:
    text = clean_desc(text)
    if not text:
        return ""
    # Split on sentence end while keeping ATT&CK-style abbreviations crude.
    m = re.search(r"(.+?[.!?])(\s|$)", text)
    if not m:
        return text[:280]
    sent = m.group(1).strip()
    if len(sent) < 40 and len(text) > len(sent) + 10:
        # Too short; take up to next period.
        m2 = re.search(r"(.+?[.!?].+?[.!?])(\s|$)", text)
        if m2:
            return m2.group(1).strip()
    return sent


def build_card(t: dict) -> dict:
    tid = t["technique_id"]
    name = t.get("name") or tid
    desc = t.get("description") or ""
    core = first_sentence(desc)
    return {
        "technique_id": tid,
        "technique_name": name,
        "card_tier": "base",
        "official_description": desc,
        "core_behavior": core,
        "primary_objects": [
            f"Objects implicated by the official definition of {tid} ({name})"
        ],
        "key_conditions": [
            {
                "condition": core,
                "source_nature": "Explicit",
            }
        ],
        "supporting_evidence": [
            "Current-step evidence shows the behavior described in the official definition.",
            "Observed results reflect the informational or operational objects in that definition (not merely tool keywords).",
        ],
        "insufficient_evidence": [
            "Tool name, command keyword, or Phase-3 rationale alone.",
            "Neighbor-step / historical notes without current-step execution evidence.",
            "Semantic similarity to the technique name without matching the definition's primary behavior/object.",
        ],
        "decision_conditions": [
            {
                "condition": core,
                "source_nature": "Explicit",
            },
            {
                "condition": "Require current-step evidence aligned to this technique's own definition; do not import another technique's success criteria.",
                "source_nature": "Project-specific",
            },
        ],
        "source_basis": [
            f"MITRE ATT&CK Enterprise parent description for {tid} (techniques_parent.json)",
            "Deterministic first-clause extraction + generic evidence hygiene (technique_base builder)",
        ],
        "review_status": "draft",
        "notes": "Auto-generated base card. Prefer decision_cards overlay when present for boundary cases.",
    }


def main() -> int:
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    techs = data["techniques"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ids = []
    for t in techs:
        card = build_card(t)
        tid = card["technique_id"]
        ids.append(tid)
        (OUT_DIR / f"{tid}.json").write_text(
            json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    index = {
        "version": 1,
        "card_tier": "base",
        "n_techniques": len(ids),
        "technique_ids": ids,
        "builder": "_build_technique_base.py",
        "note": "Deterministic base judgment info for all parents. Not MITRE-endorsed.",
    }
    (OUT_DIR / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[technique_base] wrote {len(ids)} cards -> {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
