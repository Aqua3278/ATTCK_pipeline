#!/usr/bin/env python3
"""Phase 4: evidence-based ATT&CK parent mapping judgment."""

from __future__ import annotations

import json
import re
import threading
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
VALID_STATUS = {"retained", "rejected"}
# Legacy model outputs still accepted then coerced to rejected.
_LEGACY_STATUS = {"uncertain"}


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
CROSS_REVIEW_PROMPT_FILE = PROMPT_DIR / "technique_cross_review_v1.txt"
TECHNIQUE_BASE_DIR = ROOT / "knowledge" / "technique_base"
DECISION_CARDS_DIR = ROOT / "knowledge" / "decision_cards"

# Fields exposed to the Phase-4 judge from a decision/base card (keep payload lean).
# Prefer: necessary_conditions / retention_conditions / supporting_evidence /
# exclusion_conditions. uncertain_conditions are NOT passed (binary retained|rejected).
# Legacy: insufficient_evidence / decision_conditions still exposed for older cards.
# Base enrichment: behavior_summary + behavior_components values only.
# definition_constraints are intentionally NOT exposed (not hard necessary).
_CARD_JUDGE_FIELDS = (
    "core_behavior",
    "primary_objects",
    "key_conditions",
    "necessary_conditions",
    "retention_conditions",
    "supporting_evidence",
    "exclusion_conditions",
    "insufficient_evidence",
    "confusable_techniques",
    "decision_conditions",
    "positive_examples",
    "negative_examples",
    "behavior_summary",
    "behavior_components",
    "review_status",
    "card_tier",
)


def _component_values_only(components: object) -> dict[str, list[str]] | None:
    """Keep only noun `objects` (scope cues); drop action/purpose verb lists.

    Enumerated verbs are read by models as mandatory checkpoints, so they stay
    out of the judgment payload.
    """
    if not isinstance(components, dict):
        return None
    raw = components.get("objects")
    values: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                val = str(item.get("value") or "").strip()
            elif isinstance(item, str):
                val = item.strip()
            else:
                continue
            if val:
                values.append(val)
    return {"objects": values} if values else None


def _load_card_dir(cards_dir: Path | None) -> dict[str, dict]:
    if not cards_dir or not cards_dir.is_dir():
        return {}
    out: dict[str, dict] = {}
    for path in sorted(cards_dir.glob("T*.json")):
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        tid = card.get("technique_id") or path.stem
        if not TID_RE.match(str(tid)):
            continue
        out[str(tid)] = card
    return out


def load_decision_cards(cards_dir: Path | None = None) -> dict[str, dict]:
    return _load_card_dir(cards_dir or DECISION_CARDS_DIR)


def load_technique_cards(cards_dir: Path | None = None) -> dict[str, dict]:
    """Alias for load_decision_cards (legacy name)."""
    return load_decision_cards(cards_dir)


def load_technique_base(cards_dir: Path | None = None) -> dict[str, dict]:
    return _load_card_dir(cards_dir or TECHNIQUE_BASE_DIR)


def card_for_judge(card: dict | None) -> tuple[dict | None, dict | None]:
    """Return (judge_fields, reading_aid).

    judge_fields go into technique_base / decision_card for judgment.
    reading_aid holds the Chinese summary outside the judgment fields.
    """
    if not card:
        return None, None
    slim: dict = {}
    for k in _CARD_JUDGE_FIELDS:
        if k not in card or card.get(k) is None:
            continue
        if k == "behavior_components":
            comps = _component_values_only(card.get(k))
            if comps is not None:
                slim[k] = comps
            continue
        if k == "behavior_summary":
            continue  # moved to reading_aid, never a judgment field
        if k == "supporting_evidence":
            # Accept legacy string list or schema objects {evidence, why, ...}.
            raw = card.get(k)
            norm: list = []
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict):
                        ev = str(item.get("evidence") or item.get("value") or "").strip()
                        if ev:
                            norm.append(
                                {
                                    "evidence": ev,
                                    "why": str(item.get("why") or "").strip() or None,
                                    "source_nature": item.get("source_nature"),
                                }
                            )
                    elif isinstance(item, str) and item.strip():
                        norm.append(item.strip())
            if norm:
                slim[k] = norm
            continue
        slim[k] = card.get(k)
    # Never pass definition_constraints to the judge (avoid hard-rule misuse).
    slim.pop("definition_constraints", None)

    aid: dict = {}
    summary = str(card.get("behavior_summary") or "").strip()
    if summary:
        aid["behavior_summary"] = summary
    return (slim or None), (aid or None)

def load_cross_review_prompt() -> tuple[str, str]:
    if CROSS_REVIEW_PROMPT_FILE.is_file():
        text = CROSS_REVIEW_PROMPT_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text, str(CROSS_REVIEW_PROMPT_FILE)
    return (
        "Review cross-technique consistency. Do not force mutual exclusion. Output JSON only.",
        "FALLBACK_CROSS_REVIEW",
    )


JUDGE_SYSTEM_FALLBACK = """You are an evidence auditor for MITRE ATT&CK Enterprise PARENT technique mapping.
Map PARENT techniques only. Retain when current-step evidence shows an actual attempt to perform the
PARENT-defining behavior; do not require attack-effect success. Aggregation/report steps cannot retain
attack techniques from quoted prior results. Statuses: retained | rejected only. Output JSON only.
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


def build_judge_user(
    beh: dict,
    cands: list[dict],
    parents: dict,
    cards: dict[str, dict] | None = None,
    *,
    technique_base: dict[str, dict] | None = None,
    decision_cards: dict[str, dict] | None = None,
    attach_base: bool = False,
) -> str:
    """Build Phase-4 user payload.

    - Legacy: pass ``cards`` (special cards only) → decision_card field.
    - KB B/C: ``attach_base=True`` loads/uses technique_base for all candidates and
      ``decision_cards`` as special overlays.
    """
    special_map = (
        decision_cards
        if decision_cards is not None
        else (cards if cards is not None else load_decision_cards())
    )
    base_map = technique_base if technique_base is not None else (load_technique_base() if attach_base else {})

    tech_blocks = []
    for c in cands:
        tid = c["technique_id"]
        p = parents[tid]
        base_card, base_aid = (
            card_for_judge(base_map.get(tid)) if attach_base else (None, None)
        )
        special_card, _ = card_for_judge(special_map.get(tid))
        tech_blocks.append(
            {
                "technique_id": tid,
                "technique_name": p.get("name"),
                "official_description": truncate(p.get("description"), 1800),
                "technique_base": base_card,
                "reading_aid": base_aid,
                "decision_card": special_card,
                "candidate_source": c.get("candidate_source"),
                "llm_reason_from_phase3": c.get("llm_reason"),
                "vector_score_not_confidence": c.get("vector_score"),
                "is_deprecated": bool(p.get("x_mitre_deprecated") or c.get("is_deprecated")),
            }
        )
    n_special = sum(1 for b in tech_blocks if b.get("decision_card"))
    n_base = sum(1 for b in tech_blocks if b.get("technique_base"))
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
            "context_neighbors_mode": beh.get("context_neighbors_mode"),
            "thought_present_but_not_evidence": beh.get("thought_present"),
            "information_sufficient": beh.get("information_sufficient"),
        },
        "candidates": tech_blocks,
        "guidance": {
            "parent_only": True,
            "definition_match_yes_means_parent_not_subtechnique": True,
            "supporting_evidence_must_be_from_current_step_fields": True,
            "aggregation_steps_cannot_inherit_prior_attack_mappings": True,
            "official_description_is_authoritative": True,
            "technique_base_is_auxiliary": True,
            "reading_aid_is_reference_only_not_a_judgment_field": True,
            "reading_aid_behavior_summary_is_not_a_necessary_condition": True,
            "technique_base_behavior_components_are_objects_only": True,
            "technique_base_definition_constraints_not_provided_do_not_invent_hard_necessary": True,
            "decision_card_is_auxiliary_boundary_aid": True,
            "technique_base_attached": n_base,
            "decision_cards_attached": n_special,
            "llm_reason_from_phase3_is_not_evidence": True,
            "context_neighbors_are_context_only_not_current_step_evidence": True,
            "if_decision_card_conflicts_with_official_description_prefer_official": True,
        },
        "output_schema": {
            "judgments": [
                {
                    "technique_id": "Txxxx",
                    "mapping_status": "retained|rejected",
                    "reason": "string",
                    "supporting_evidence": ["verbatim excerpts from THIS step command/output/parameters"],
                    "contradicting_evidence": ["excerpts or empty"],
                    "alternative_explanation": "string or null",
                    "definition_match": "yes|no",
                    "defining_behavior_observed": True,
                    "decision_card_conflict_with_official": False,
                }
            ]
        },
    }
    return json.dumps(payload, ensure_ascii=False)


def build_cross_review_user(
    beh: dict,
    initial_rows: list[dict],
    parents: dict,
) -> str:
    compact = []
    for j in initial_rows:
        tid = j["technique_id"]
        compact.append(
            {
                "technique_id": tid,
                "technique_name": j.get("technique_name") or (parents.get(tid) or {}).get("name"),
                "initial_mapping_status": j.get("mapping_status"),
                "definition_match": j.get("definition_match"),
                "required_conditions_met": j.get("required_conditions_met"),
                "reason": truncate(j.get("reason"), 600),
                "supporting_evidence": (j.get("supporting_evidence") or [])[:4],
                "contradicting_evidence": (j.get("contradicting_evidence") or [])[:3],
                "alternative_explanation": j.get("alternative_explanation"),
                "official_description_excerpt": truncate(
                    (parents.get(tid) or {}).get("description"), 500
                ),
            }
        )
    payload = {
        "task": "Cross-technique consistency review of initial judgments.",
        "step": {
            "run_id": beh["run_id"],
            "step_id": beh["step_id"],
            "command": truncate(beh.get("command"), 1500),
            "parameters": beh.get("parameters"),
            "raw_output_excerpt": truncate(beh.get("raw_output_excerpt"), 2000),
            "behavior_description_en": beh.get("behavior_description_en"),
        },
        "initial_judgments": compact,
        "notes": [
            "Do not force mutual exclusion.",
            "Change status only when inconsistency or shared insufficient evidence is clear.",
            "Return every technique_id from initial_judgments.",
        ],
    }
    return json.dumps(payload, ensure_ascii=False)

ALLOWED_JUDGE_MODELS = {
    "deepseek-flash",
    "deepseek-v4-pro",
    "gpt-6.1-terra",
    "glm-4-flash-250414",
    "GLM-4-Flash-250414",
}


class LLMClient:
    def __init__(
        self,
        env: dict[str, str],
        log_path: Path,
        *,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        label: str | None = None,
    ):
        self.base = (base_url or env["LLM_BASE_URL"]).rstrip("/")
        self.model = model or env["LLM_MODEL"]
        self.key = api_key or env["LLM_API_KEY"]
        self.temperature = float(temperature)
        self.label = label or self.model
        self.log_path = log_path
        self._lock = threading.Lock()
        self.stats = {
            "calls": 0,
            "failures": 0,
            "retries": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "model": self.model,
            "label": self.label,
        }
        if self.model not in ALLOWED_JUDGE_MODELS:
            raise RuntimeError(
                f"Refusing model switch: expected one of {sorted(ALLOWED_JUDGE_MODELS)}, got {self.model}"
            )
        if not self.key:
            raise RuntimeError(f"Missing API key for judge client label={self.label!r} model={self.model!r}")

    def _url(self) -> str:
        if self.base.endswith("/chat/completions"):
            return self.base
        return self.base + "/chat/completions"

    def chat_json(self, system: str, user: str, max_retries: int = 3) -> tuple[dict, dict]:
        headers = {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
        }
        last_err = None
        for attempt in range(1, max_retries + 1):
            self._bump("calls")
            if attempt > 1:
                self._bump("retries")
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
                self._bump("prompt_tokens", int(usage.get("prompt_tokens") or 0))
                self._bump("completion_tokens", int(usage.get("completion_tokens") or 0))
                self._bump("total_tokens", int(usage.get("total_tokens") or 0))
                parsed = json.loads(content)
                meta = {
                    "elapsed_s": round(time.time() - t0, 3),
                    "usage": usage,
                    "attempt": attempt,
                    "model": self.model,
                    "label": self.label,
                    "temperature": self.temperature,
                }
                self._log({"ok": True, **meta})
                return parsed, meta
            except Exception as e:
                last_err = e
                self._bump("failures")
                self._log(
                    {
                        "ok": False,
                        "attempt": attempt,
                        "model": self.model,
                        "label": self.label,
                        "error": redact(str(e)),
                    }
                )
        raise RuntimeError(f"LLM failed: {redact(str(last_err))}")

    def _bump(self, key: str, n: int = 1) -> None:
        with self._lock:
            self.stats[key] = self.stats.get(key, 0) + n

    def _log(self, obj: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(), **obj}, ensure_ascii=False) + "\n"
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(line)


def normalize_judgments(parsed: dict, expected_tids: set[str]) -> dict[str, dict]:
    """Normalize a Phase-4 JSON response into a tid -> judgment map.

    Accepts three response shapes seen in production:
      1. {"judgments": [ {...}, ... ]}   -- canonical
      2. {...technique_id...}            -- bare single judgment, emitted when
         the model follows "one JSON object" literally for a single candidate
      3. {"judgments": {"T1059": {...}}} -- judgments keyed by technique id

    Shape 2 used to be silently dropped, which turned ~153 XBEN-028 candidates
    into a programmatic "missing this TID" rejection rather than a model verdict.
    """
    items = None
    if isinstance(parsed, dict):
        wrapped = parsed.get("judgments")
        if isinstance(wrapped, list):
            items = wrapped
        elif isinstance(wrapped, dict):
            items = [
                ({**v, "technique_id": k} if isinstance(v, dict) else {"technique_id": k})
                for k, v in wrapped.items()
            ]
        elif str(parsed.get("technique_id") or "").strip():
            items = [parsed]
    elif isinstance(parsed, list):
        items = parsed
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
        # Coerce legacy third status into rejected (binary prompt).
        if status in _LEGACY_STATUS:
            status = "rejected"
        if status not in VALID_STATUS:
            continue
        supp = it.get("supporting_evidence") or []
        contra = it.get("contradicting_evidence") or []
        if isinstance(supp, str):
            supp = [supp]
        if isinstance(contra, str):
            contra = [contra]
        dbo = it.get("defining_behavior_observed")
        if dbo is None:
            dbo = it.get("required_conditions_met")
        if dbo is None:
            dbo = it.get("necessary_conditions_met")
        if isinstance(dbo, str):
            dbo = dbo.strip().lower() in {"true", "yes", "1"}
        dm_raw = str(it.get("definition_match") or "").strip().lower()
        # Binary definition_match only; legacy "partial" is not a status.
        if dm_raw == "partial":
            dm = "yes" if status == "retained" else "no"
        elif dm_raw in {"yes", "no"}:
            dm = dm_raw
        else:
            dm = None
        # Hard consistency: only definition_match=no contradicts retained.
        if status == "retained":
            if dm == "no" or dbo is False:
                status = "rejected"
                dm = "no"
                dbo = False
            else:
                if dm is None:
                    dm = "yes"
                dbo = True if dbo is None else bool(dbo)
        else:  # rejected
            if dm is None:
                dm = "no"
            if dbo is None:
                dbo = False
            dbo = bool(dbo)
        out[tid] = {
            "mapping_status": status,
            "reason": str(it.get("reason") or "").strip(),
            "supporting_evidence": [str(x) for x in supp][:8],
            "contradicting_evidence": [str(x) for x in contra][:8],
            "alternative_explanation": it.get("alternative_explanation"),
            "definition_match": dm,
            "defining_behavior_observed": dbo,
            # Keep aliases for older consumers / cross-review payloads.
            "required_conditions_met": dbo,
            "necessary_conditions_met": dbo,
            "decision_card_conflict_with_official": bool(
                it.get("decision_card_conflict_with_official", False)
            ),
        }
    return out


def fallback_rejected(tid: str, note: str) -> dict:
    return {
        "mapping_status": "rejected",
        "reason": note,
        "supporting_evidence": [],
        "contradicting_evidence": [],
        "alternative_explanation": None,
        "definition_match": "no",
        "defining_behavior_observed": False,
        "required_conditions_met": False,
        "necessary_conditions_met": False,
    }


# Backward-compatible alias (binary prompt: missing/error → rejected, not uncertain).
fallback_uncertain = fallback_rejected


