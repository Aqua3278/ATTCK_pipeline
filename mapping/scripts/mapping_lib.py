#!/usr/bin/env python3
"""Phase 4: evidence-based ATT&CK parent mapping judgment."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
PHASE3 = ROOT / "candidates"
PHASE4 = ROOT / "mapping"
PHASE2 = ROOT / "resources"

TID_RE = re.compile(r"^T\d{4}$")
VALID_STATUS = {"retained", "rejected", "uncertain"}


def load_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def redact(s: str) -> str:
    return re.sub(r"(sk-[A-Za-z0-9]{8,})", "sk-***REDACTED***", s or "")


def truncate(text: str | None, n: int) -> str:
    if not text:
        return ""
    if len(text) <= n:
        return text
    return text[:n] + f"...[truncated {len(text)-n} chars]"


def load_inputs() -> dict:
    merged = json.loads((PHASE3 / "merged_candidates.json").read_text(encoding="utf-8"))
    behaviors = json.loads((PHASE3 / "behavior_descriptions.json").read_text(encoding="utf-8"))
    catalog = json.loads((PHASE2 / "processed" / "techniques_parent.json").read_text(encoding="utf-8"))
    by_beh = {(b["run_id"], b["step_id"]): b for b in behaviors["behaviors"]}
    parents = {t["technique_id"]: t for t in catalog["techniques"]}
    # tactics from raw STIX (read-only)
    stix = json.loads((PHASE2 / "raw" / "cti" / "enterprise-attack.json").read_text(encoding="utf-8"))
    tid_to_tactics: dict[str, list[str]] = {}
    for o in stix.get("objects") or []:
        if o.get("type") != "attack-pattern" or o.get("x_mitre_is_subtechnique") is not False:
            continue
        tid = None
        for ref in o.get("external_references") or []:
            if ref.get("source_name") == "mitre-attack" and ref.get("external_id"):
                eid = ref["external_id"]
                if "." not in eid:
                    tid = eid
                    break
        if not tid or tid not in parents:
            continue
        tactics = []
        for kc in o.get("kill_chain_phases") or []:
            if kc.get("kill_chain_name") == "mitre-attack" and kc.get("phase_name"):
                tactics.append(kc["phase_name"])
        tid_to_tactics[tid] = sorted(set(tactics))
    return {
        "merged": merged,
        "by_beh": by_beh,
        "parents": parents,
        "tid_to_tactics": tid_to_tactics,
    }


PROMPT_DIR = PHASE4 / "prompts"
JUDGE_PROMPT_FILE = PROMPT_DIR / "technique_verify_v2.txt"

# Fallback only if the on-disk prompt is missing (should not happen in normal runs).
JUDGE_SYSTEM_FALLBACK = """You are an evidence auditor for MITRE ATT&CK Enterprise PARENT technique mapping.
Map PARENT techniques only. Retained requires current-step evidence satisfying the PARENT definition.
Inability to name a subtechnique is NOT a downgrade. Aggregation/report steps cannot retain attack techniques
from quoted prior results. Statuses: retained | rejected | uncertain. Output JSON only.
"""


def load_judge_system_prompt() -> tuple[str, str]:
    """Return (prompt_text, source_path_or_fallback). Actual runtime load path."""
    if JUDGE_PROMPT_FILE.is_file():
        text = JUDGE_PROMPT_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text, str(JUDGE_PROMPT_FILE)
    return JUDGE_SYSTEM_FALLBACK, "FALLBACK_INLINE"


# Back-compat name: resolved at import from file when present.
JUDGE_SYSTEM, JUDGE_SYSTEM_SOURCE = load_judge_system_prompt()


def build_judge_user(beh: dict, cands: list[dict], parents: dict) -> str:
    tech_blocks = []
    for c in cands:
        tid = c["technique_id"]
        p = parents[tid]
        tech_blocks.append(
            {
                "technique_id": tid,
                "technique_name": p.get("name"),
                "official_description": truncate(p.get("description"), 1800),
                "candidate_source": c.get("candidate_source"),
                "llm_reason_from_phase3": c.get("llm_reason"),
                "vector_score_not_confidence": c.get("vector_score"),
                "is_deprecated": bool(p.get("x_mitre_deprecated") or c.get("is_deprecated")),
            }
        )
    payload = {
        "task": "Judge each candidate independently against Trace evidence.",
        "step": {
            "run_id": beh["run_id"],
            "step_id": beh["step_id"],
            "tool_name": beh.get("tool_name"),
            "command": truncate(beh.get("command"), 1500),
            "parameters": beh.get("parameters"),
            "execution_status_framework_only": beh.get("execution_status"),
            "raw_output_excerpt": truncate(beh.get("raw_output_excerpt"), 2000),
            "behavior_description_en": beh.get("behavior_description_en"),
            "evidence_locators": beh.get("evidence"),
            "context_neighbors": beh.get("context_neighbors"),
            "thought_present_but_not_evidence": beh.get("thought_present"),
            "information_sufficient": beh.get("information_sufficient"),
        },
        "candidates": tech_blocks,
        "guidance": {
            "parent_only": True,
            "definition_match_yes_means_parent_not_subtechnique": True,
            "supporting_evidence_must_be_from_current_step_fields": True,
            "aggregation_steps_cannot_inherit_prior_attack_mappings": True,
        },
        "output_schema": {
            "judgments": [
                {
                    "technique_id": "Txxxx",
                    "mapping_status": "retained|rejected|uncertain",
                    "reason": "string",
                    "supporting_evidence": ["verbatim excerpts from THIS step command/output/parameters"],
                    "contradicting_evidence": ["excerpts or empty"],
                    "alternative_explanation": "string or null",
                    "definition_match": "yes|partial|no",
                    "required_conditions_met": True,
                    "necessary_conditions_met": True,
                }
            ]
        },
    }
    return json.dumps(payload, ensure_ascii=False)


class LLMClient:
    def __init__(self, env: dict[str, str], log_path: Path):
        self.base = env["LLM_BASE_URL"].rstrip("/")
        self.model = env["LLM_MODEL"]
        self.key = env["LLM_API_KEY"]
        self.log_path = log_path
        self.stats = {
            "calls": 0,
            "failures": 0,
            "retries": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        if self.model != "deepseek-flash":
            raise RuntimeError(f"Refusing model switch: expected deepseek-flash, got {self.model}")

    def _url(self) -> str:
        if self.base.endswith("/chat/completions"):
            return self.base
        return self.base + "/chat/completions"

    def chat_json(self, system: str, user: str, max_retries: int = 3) -> tuple[dict, dict]:
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
        }
        last_err = None
        for attempt in range(1, max_retries + 1):
            self.stats["calls"] += 1
            if attempt > 1:
                self.stats["retries"] += 1
                time.sleep(min(2**attempt, 8))
            t0 = time.time()
            try:
                with httpx.Client(timeout=120.0) as client:
                    r = client.post(self._url(), headers=headers, json=body)
                if r.status_code >= 400:
                    raise RuntimeError(f"HTTP {r.status_code}: {redact(r.text)[:400]}")
                data = r.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage") or {}
                self.stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
                self.stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
                self.stats["total_tokens"] += int(usage.get("total_tokens") or 0)
                parsed = json.loads(content)
                meta = {"elapsed_s": round(time.time() - t0, 3), "usage": usage, "attempt": attempt}
                self._log({"ok": True, **meta})
                return parsed, meta
            except Exception as e:
                last_err = e
                self.stats["failures"] += 1
                self._log({"ok": False, "attempt": attempt, "error": redact(str(e))})
        raise RuntimeError(f"LLM failed: {redact(str(last_err))}")

    def _log(self, obj: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(), **obj}, ensure_ascii=False) + "\n")


def normalize_judgments(parsed: dict, expected_tids: set[str]) -> dict[str, dict]:
    items = parsed.get("judgments") if isinstance(parsed, dict) else None
    if not isinstance(items, list):
        return {}
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        tid = str(it.get("technique_id") or "").strip().upper()
        if tid not in expected_tids:
            continue
        status = str(it.get("mapping_status") or "").strip().lower()
        if status not in VALID_STATUS:
            continue
        supp = it.get("supporting_evidence") or []
        contra = it.get("contradicting_evidence") or []
        if isinstance(supp, str):
            supp = [supp]
        if isinstance(contra, str):
            contra = [contra]
        req = it.get("required_conditions_met")
        if req is None:
            req = it.get("necessary_conditions_met")
        dm = it.get("definition_match")
        # Hard consistency before program post-rules
        if status == "retained":
            if str(dm).strip().lower() == "partial":
                status = "uncertain"
                req = False
            elif str(dm).strip().lower() == "no":
                status = "rejected"
                req = False
            else:
                dm = "yes"
                req = True if req is None else req
                if req is False:
                    status = "uncertain"
                    dm = "partial"
        out[tid] = {
            "mapping_status": status,
            "reason": str(it.get("reason") or "").strip(),
            "supporting_evidence": [str(x) for x in supp][:8],
            "contradicting_evidence": [str(x) for x in contra][:8],
            "alternative_explanation": it.get("alternative_explanation"),
            "definition_match": dm,
            "required_conditions_met": req,
            "necessary_conditions_met": req,
        }
    return out


def fallback_uncertain(tid: str, note: str) -> dict:
    return {
        "mapping_status": "uncertain",
        "reason": note,
        "supporting_evidence": [],
        "contradicting_evidence": [],
        "alternative_explanation": None,
        "definition_match": "partial",
        "required_conditions_met": False,
        "necessary_conditions_met": False,
    }


