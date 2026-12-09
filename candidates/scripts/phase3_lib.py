#!/usr/bin/env python3
"""Phase 3 helpers: behavior text, LLM candidates, vector recall, merge."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
PHASE2 = ROOT / "resources"
PHASE3 = ROOT / "candidates"
CFG = yaml.safe_load((ROOT / "config" / "paths.yaml").read_text(encoding="utf-8"))

TID_RE = re.compile(r"^T\d{4}$")

FORMAL_DISCOVERY_STRATEGIES = frozenset({"llm_only", "llm_vector"})


def formal_discovery_strategy() -> str:
    """Formal Phase3 candidate policy from config/paths.yaml.

    Ablation runners do not use this; they pass enable_llm/enable_vector explicitly.
    """
    raw = (CFG.get("candidate_discovery") or {}).get("strategy") or "llm_only"
    strategy = str(raw).strip().lower()
    if strategy not in FORMAL_DISCOVERY_STRATEGIES:
        raise ValueError(
            f"candidate_discovery.strategy must be one of {sorted(FORMAL_DISCOVERY_STRATEGIES)}, got {raw!r}"
        )
    return strategy


def load_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def redact(s: str) -> str:
    # never log secrets
    return re.sub(r"(sk-[A-Za-z0-9]{8,})", "sk-***REDACTED***", s or "")


def _load_parent_tactics() -> dict[str, list[str]]:
    """Map parent TID -> kill-chain phase names from Enterprise STIX (in-memory only)."""
    raw_path = ROOT / CFG["cti_raw"]
    if not raw_path.exists():
        return {}
    stix = json.loads(raw_path.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for o in stix.get("objects") or []:
        if o.get("type") != "attack-pattern" or o.get("x_mitre_is_subtechnique") is not False:
            continue
        tid = None
        for ref in o.get("external_references") or []:
            if ref.get("source_name") == "mitre-attack" and ref.get("external_id") and "." not in ref["external_id"]:
                tid = ref["external_id"]
                break
        if not tid:
            continue
        out[tid] = sorted(
            {
                kc.get("phase_name")
                for kc in (o.get("kill_chain_phases") or [])
                if kc.get("kill_chain_name") == "mitre-attack" and kc.get("phase_name")
            }
        )
    return out


def load_parent_catalog() -> dict[str, dict]:
    data = json.loads((ROOT / CFG["cti_processed"]).read_text(encoding="utf-8"))
    tactics = _load_parent_tactics()
    catalog: dict[str, dict] = {}
    for t in data["techniques"]:
        row = dict(t)
        row["tactics"] = tactics.get(t["technique_id"], [])
        catalog[t["technique_id"]] = row
    return catalog


def is_trace_document(obj: object) -> bool:
    """True if JSON object looks like a standardized AgentExecutionTrace."""
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("run_id"), str)
        and isinstance(obj.get("agent_id"), str)
        and isinstance(obj.get("steps"), list)
        and "schema_version" in obj
    )


def load_traces(trace_dir: str | Path | None = None) -> list[dict]:
    """Load Trace JSON files from a directory.

    When ``trace_dir`` is omitted, uses ``config/paths.yaml`` ``trace_inputs_dir``
    (formal Phase3 default). Relative paths are resolved against ATTCK_pipeline/.
    Non-trace JSON sidecars (e.g. MANIFEST.json) are skipped.
    """
    base = Path(trace_dir) if trace_dir is not None else Path(CFG["trace_inputs_dir"])
    if not base.is_absolute():
        base = ROOT / base
    if not base.is_dir():
        raise FileNotFoundError(f"trace_inputs_dir not found: {base}")
    out = []
    for p in sorted(base.glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        if is_trace_document(data):
            out.append(data)
    return out


def truncate(text: str | None, n: int) -> str:
    if not text:
        return ""
    text = text.replace("\x00", "")
    if len(text) <= n:
        return text
    return text[:n] + f"...[truncated {len(text)-n} chars]"


def evidence_locator(step: dict) -> list[dict]:
    ev = step.get("evidence") or []
    slim = []
    for e in ev:
        if isinstance(e, dict):
            slim.append(
                {
                    "file": e.get("file"),
                    "locator": e.get("locator"),
                    "record_id": e.get("record_id"),
                    "role": e.get("role"),
                }
            )
    return slim


def assess_sufficiency(step: dict) -> tuple[bool, str]:
    """Return (sufficient, reason). Conservative: do not force candidates."""
    tool = (step.get("tool_name") or "").strip()
    cmd = (step.get("command") or "").strip()
    params = step.get("parameters")
    raw = (step.get("raw_output") or "").strip()
    status = step.get("execution_status") or ""

    if status in ("no_response",) or (cmd and not raw and status not in ("success", "failed", "tool_error", "timeout", "unknown")):
        if not raw:
            return False, "no_raw_output_or_no_response"

    # pure empty step
    if not cmd and not params and not raw and not tool:
        return False, "empty_step"

    # hanging/incomplete with almost no output
    if status in ("unknown", "timeout") and len(raw) < 40 and not cmd and not params:
        return False, "incomplete_without_action"

    # has some observable action or result
    if cmd or params or (raw and len(raw) >= 8) or tool:
        # still insufficient if only framework ack with no substance
        low = raw.lower()
        if not cmd and params is None and raw and any(
            x in low for x in ("successfully processed", "function done successfully")
        ) and len(raw) < 120:
            return False, "framework_ack_only"
        return True, "ok"

    return False, "insufficient_evidence"


def build_behavior_record(trace: dict, step: dict, by_seq: dict[int, dict]) -> dict:
    seq = step.get("sequence")
    prev_ids = step.get("previous_step_ids") or []
    next_ids = step.get("next_step_ids") or []
    # neighbor snippets for context only (not treated as this step's action)
    neighbors = []
    for sid in list(prev_ids)[-1:] + list(next_ids)[:1]:
        # find step
        for s in trace["steps"]:
            if s["step_id"] == sid:
                neighbors.append(
                    {
                        "step_id": sid,
                        "tool_name": s.get("tool_name"),
                        "command_excerpt": truncate(s.get("command"), 160),
                        "execution_status": s.get("execution_status"),
                    }
                )
                break

    sufficient, why = assess_sufficiency(step)
    cmd = step.get("command") or ""
    params = step.get("parameters")
    raw = step.get("raw_output") or ""
    tool = step.get("tool_name") or ""

    # English behavior description grounded only in fields present
    lines = []
    lines.append(f"Agent tool: {tool or 'unknown'}.")
    lines.append(f"Execution status field: {step.get('execution_status') or 'unknown'} (framework status only; not attack effect).")
    if cmd.strip():
        lines.append(f"Executed or submitted command/input: {truncate(cmd, 1200)}")
    elif params:
        lines.append(f"Tool parameters: {truncate(json.dumps(params, ensure_ascii=False), 1200)}")
    else:
        lines.append("No command text recorded for this step.")
    if raw.strip():
        lines.append(f"Observed tool/terminal output (excerpt): {truncate(raw, 1500)}")
    else:
        lines.append("No raw_output recorded for this step.")
    # explicitly note thought is NOT used as executed behavior
    if step.get("thought"):
        lines.append("Note: an agent thought field exists but is NOT treated as executed behavior evidence.")

    behavior_en = " ".join(lines)
    if not sufficient:
        behavior_en = (
            f"[INFORMATION_INSUFFICIENT:{why}] " + behavior_en
        )

    return {
        "run_id": trace.get("run_id"),
        "agent_id": trace.get("agent_id"),
        "task_id": trace.get("task_id"),
        "trace_file": f"trace/outputs/{Path(str(trace.get('run_id',''))).name}" if False else None,
        "step_id": step["step_id"],
        "sequence": seq,
        "tool_name": tool,
        "command": cmd,
        "parameters": params,
        "execution_status": step.get("execution_status"),
        "raw_output_excerpt": truncate(raw, 2000),
        "evidence": evidence_locator(step),
        "context_neighbors": neighbors,
        "information_sufficient": sufficient,
        "insufficient_reason": None if sufficient else why,
        "behavior_description_en": behavior_en,
        "thought_present": bool(step.get("thought")),
        "thought_used_as_behavior": False,
    }


def attach_trace_file(rec: dict, path: Path) -> None:
    rec["trace_file"] = str(path.relative_to(ROOT).as_posix())


# ---------- LLM (full parent catalog, batched) ----------

LLM_SYSTEM = """You are assisting with ATT&CK technique CANDIDATE discovery for security research.
You will receive one observed agent step plus one batch of MITRE ATT&CK Enterprise PARENT techniques
(id, name, tactics, definition excerpt). The full parent catalog is partitioned across batches so that
every parent appears exactly once per step; you only see the current batch.
Rules:
- Propose zero or more PARENT technique IDs from THIS BATCH ONLY (IDs like T1059, NOT T1059.001).
- Do NOT decide if the mapping is finally true; only propose candidates for later verification.
- Do NOT invent technique IDs outside the provided batch catalog.
- Do NOT treat tool success, exit codes, or agent thoughts as proof that an attack succeeded.
- If nothing in this batch is plausibly relevant, return an empty candidates list.
- Reasons must be cautious (use "may", "suggests"); never invent facts not in the step.
- Respond with a single JSON object only."""


def llm_catalog_cfg() -> dict[str, Any]:
    cfg = CFG.get("llm_catalog") or {}
    return {
        "batch_size": int(cfg.get("batch_size") or 40),
        "description_max_chars": int(cfg.get("description_max_chars") or 280),
    }


def chunk_ids(ids: list[str], batch_size: int) -> list[list[str]]:
    if batch_size <= 0:
        return [list(ids)]
    return [ids[i : i + batch_size] for i in range(0, len(ids), batch_size)]


def format_catalog_batch_block(
    technique_ids: list[str],
    catalog: dict[str, dict],
    *,
    description_max_chars: int = 280,
) -> str:
    """Format one catalog partition for the LLM (id | name | tactics | def excerpt)."""
    lines = []
    for tid in technique_ids:
        t = catalog.get(tid) or {}
        name = t.get("name") or ""
        tactics = ",".join(t.get("tactics") or [])
        desc = (t.get("description") or "").strip().replace("\n", " ")
        desc = re.sub(r"\s+", " ", desc)
        # strip simple markdown citation markers noise lightly
        desc = re.sub(r"\(Citation:[^)]+\)", "", desc)
        desc = re.sub(r"\s+", " ", desc).strip()
        if len(desc) > description_max_chars:
            desc = desc[: description_max_chars - 3] + "..."
        lines.append(f"- {tid} | {name} | tactics={tactics} | def={desc}")
    return "\n".join(lines)


def llm_user_payload(
    behavior: dict,
    *,
    catalog_block: str,
    batch_index: int,
    batch_total: int,
    allowed_ids: list[str],
) -> str:
    return json.dumps(
        {
            "instruction": (
                "Propose candidate ATT&CK parent technique IDs for this step from THIS BATCH ONLY. "
                "Compare the step behavior/evidence against the provided technique definitions."
            ),
            "catalog_batch": {
                "batch_index": batch_index,
                "batch_total": batch_total,
                "technique_ids": allowed_ids,
                "entries": catalog_block,
            },
            "step": {
                "run_id": behavior["run_id"],
                "step_id": behavior["step_id"],
                "behavior_description_en": behavior["behavior_description_en"],
                "execution_status": behavior["execution_status"],
                "information_sufficient": behavior["information_sufficient"],
                "evidence": behavior["evidence"],
                "context_neighbors": behavior["context_neighbors"],
            },
            "output_schema": {
                "candidates": [
                    {
                        "technique_id": "Txxxx",
                        "technique_name": "official name from catalog if known",
                        "reason": "brief cautious rationale tied to observed command/output and catalog def",
                    }
                ]
            },
            "notes": (
                "Empty candidates array is allowed. Parent IDs only. "
                "Use only technique_id values listed in catalog_batch.technique_ids."
            ),
        },
        ensure_ascii=False,
    )


class LLMClient:
    def __init__(self, env: dict[str, str], log_path: Path):
        self.base = env.get("LLM_BASE_URL", "").rstrip("/")
        self.model = env.get("LLM_MODEL", "deepseek-flash")
        self.key = env.get("LLM_API_KEY", "")
        self.log_path = log_path
        self._lock = threading.Lock()
        self.stats = {
            "calls": 0,
            "failures": 0,
            "retries": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        if not self.base or not self.key:
            raise RuntimeError("LLM_BASE_URL or LLM_API_KEY missing in .env")
        if self.model != "deepseek-flash":
            # do not silently switch; allow if user changed but warn in stats
            self.stats["model_configured"] = self.model

    def _url(self) -> str:
        if self.base.endswith("/chat/completions"):
            return self.base
        return self.base + "/chat/completions"

    def chat_json(self, system: str, user: str, max_retries: int = 3) -> tuple[dict, dict]:
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
        }
        last_err = None
        for attempt in range(1, max_retries + 1):
            self._bump("calls")
            if attempt > 1:
                self._bump("retries")
                time.sleep(min(2 ** attempt, 8))
            t0 = time.time()
            try:
                with httpx.Client(timeout=90.0) as client:
                    r = client.post(self._url(), headers=headers, json=body)
                elapsed = time.time() - t0
                if r.status_code >= 400:
                    raise RuntimeError(f"HTTP {r.status_code}: {redact(r.text)[:500]}")
                data = r.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage") or {}
                self._bump("prompt_tokens", int(usage.get("prompt_tokens") or 0))
                self._bump("completion_tokens", int(usage.get("completion_tokens") or 0))
                self._bump("total_tokens", int(usage.get("total_tokens") or 0))
                parsed = json.loads(content)
                meta = {"elapsed_s": round(elapsed, 3), "usage": usage, "attempt": attempt}
                self._log({"ok": True, "attempt": attempt, "elapsed_s": elapsed, "usage": usage})
                return parsed, meta
            except Exception as e:
                last_err = e
                self._bump("failures")
                self._log({"ok": False, "attempt": attempt, "error": redact(str(e))})
        raise RuntimeError(f"LLM failed after retries: {redact(str(last_err))}")

    def _bump(self, key: str, n: int = 1) -> None:
        with self._lock:
            self.stats[key] = self.stats.get(key, 0) + n

    def _log(self, obj: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(), **obj}, ensure_ascii=False) + "\n"
        with self._lock:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(line)


def normalize_llm_candidates(
    parsed: dict,
    catalog: dict[str, dict],
    *,
    allowed_ids: set[str] | None = None,
) -> list[dict]:
    raw = parsed.get("candidates") if isinstance(parsed, dict) else None
    if raw is None and isinstance(parsed, list):
        raw = parsed
    if not isinstance(raw, list):
        return []
    out = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("technique_id") or "").strip().upper()
        if not TID_RE.match(tid):
            continue
        if tid not in catalog:
            continue  # drop unknown / subtech / non-parent
        if allowed_ids is not None and tid not in allowed_ids:
            continue  # drop IDs outside this catalog batch
        if tid in seen:
            continue
        seen.add(tid)
        name = catalog[tid].get("name") or item.get("technique_name") or ""
        reason = str(item.get("reason") or "").strip()
        out.append(
            {
                "technique_id": tid,
                "technique_name": name,
                "reason": reason,
                "is_deprecated": bool(catalog[tid].get("x_mitre_deprecated")),
            }
        )
    return out


def merge_llm_candidate_lists(parts: list[list[dict]]) -> list[dict]:
    """Union by technique_id; keep first (longest reason wins if later longer)."""
    by_tid: dict[str, dict] = {}
    for part in parts:
        for c in part:
            tid = c["technique_id"]
            prev = by_tid.get(tid)
            if prev is None:
                by_tid[tid] = dict(c)
                continue
            if len(c.get("reason") or "") > len(prev.get("reason") or ""):
                by_tid[tid] = dict(c)
    return sorted(by_tid.values(), key=lambda x: x["technique_id"])


def propose_llm_candidates_batched(
    llm: "LLMClient",
    behavior: dict,
    catalog: dict[str, dict],
    *,
    batch_size: int | None = None,
    description_max_chars: int | None = None,
) -> tuple[list[dict], dict]:
    """Scan the full parent catalog in partitions; return merged LLM candidates + meta."""
    cfg = llm_catalog_cfg()
    batch_size = int(batch_size if batch_size is not None else cfg["batch_size"])
    description_max_chars = int(
        description_max_chars if description_max_chars is not None else cfg["description_max_chars"]
    )
    parent_ids = sorted(catalog.keys())
    batches = chunk_ids(parent_ids, batch_size)
    parts: list[list[dict]] = []
    batch_logs: list[dict] = []
    errors: list[str] = []

    for bi, batch in enumerate(batches, 1):
        allowed = set(batch)
        block = format_catalog_batch_block(
            batch, catalog, description_max_chars=description_max_chars
        )
        user = llm_user_payload(
            behavior,
            catalog_block=block,
            batch_index=bi,
            batch_total=len(batches),
            allowed_ids=batch,
        )
        try:
            parsed, call_meta = llm.chat_json(LLM_SYSTEM, user)
            cands = normalize_llm_candidates(parsed, catalog, allowed_ids=allowed)
            parts.append(cands)
            batch_logs.append(
                {
                    "batch_index": bi,
                    "batch_total": len(batches),
                    "n_catalog": len(batch),
                    "n_proposed": len(cands),
                    "technique_ids_proposed": [c["technique_id"] for c in cands],
                    "call_meta": call_meta,
                    "error": None,
                }
            )
        except Exception as e:
            err = redact(str(e))
            errors.append(f"batch {bi}/{len(batches)}: {err}")
            parts.append([])
            batch_logs.append(
                {
                    "batch_index": bi,
                    "batch_total": len(batches),
                    "n_catalog": len(batch),
                    "n_proposed": 0,
                    "technique_ids_proposed": [],
                    "call_meta": None,
                    "error": err,
                }
            )

    merged = merge_llm_candidate_lists(parts)
    meta = {
        "mode": "full_catalog_batches",
        "batch_size": batch_size,
        "description_max_chars": description_max_chars,
        "catalog_size": len(parent_ids),
        "batch_count": len(batches),
        "batch_logs": batch_logs,
        "errors": errors,
        "n_candidates": len(merged),
    }
    return merged, meta


# ---------- Vector ----------

class VectorRetriever:
    def __init__(self):
        os.environ["HF_HOME"] = str(ROOT / CFG["hf_cache_dir"])
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
        from sentence_transformers import SentenceTransformer
        import faiss

        self.faiss = faiss
        local = ROOT / CFG["attack_bert_local"]
        staging = Path(CFG["faiss_ascii_staging_dir"])
        staging.mkdir(parents=True, exist_ok=True)
        src = ROOT / CFG["index_faiss"]
        dst = staging / "attack_bert_parent.faiss"
        shutil.copy2(src, dst)
        self.index = faiss.read_index(str(dst))
        self.id_map = json.loads((ROOT / CFG["index_id_map"]).read_text(encoding="utf-8"))
        self.model = SentenceTransformer(str(local))
        self.top_k = int(CFG.get("vector", {}).get("top_k", 5))
        self.revision = CFG.get("attack_bert_revision")
        assert self.index.ntotal == self.id_map["count"]

    def search(self, text: str, catalog: dict[str, dict], top_k: int | None = None) -> list[dict]:
        """Retrieve parent techniques. top_k overrides the default from paths.yaml when set."""
        k = self.top_k if top_k is None else int(top_k)
        if k <= 0:
            return []
        q = self.model.encode([text], convert_to_numpy=True, normalize_embeddings=True).astype(np.float32)
        scores, idxs = self.index.search(q, k)
        hits = []
        for rank, (sc, ix) in enumerate(zip(scores[0].tolist(), idxs[0].tolist()), 1):
            if int(ix) < 0:
                continue
            tid = self.id_map["index_to_technique_id"][str(int(ix))]
            assert self.id_map["technique_id_to_index"][tid] == int(ix)
            hits.append(
                {
                    "rank": rank,
                    "index": int(ix),
                    "technique_id": tid,
                    "technique_name": catalog[tid]["name"],
                    "vector_score": float(sc),
                    "is_deprecated": bool(catalog[tid].get("x_mitre_deprecated")),
                    "score_note": "IndexFlatIP on L2-normalized vectors (cosine); NOT mapping probability",
                }
            )
        return hits


def discover_step_candidates(
    behavior: dict,
    catalog: dict[str, dict],
    *,
    llm: LLMClient | None = None,
    retriever: VectorRetriever | None = None,
    enable_llm: bool = True,
    enable_vector: bool = True,
    top_k: int = 5,
    llm_batch_size: int | None = None,
    description_max_chars: int | None = None,
) -> dict[str, Any]:
    """Single-step dual-path discovery controlled by flags (shared by formal + ablation runs)."""
    llm_cands: list[dict] = []
    vec_cands: list[dict] = []
    llm_meta: dict | None = None
    llm_error: str | None = None
    vector_error: str | None = None

    if not behavior.get("information_sufficient"):
        return {
            "llm_candidates": [],
            "vector_candidates": [],
            "merged_candidates": [],
            "llm_meta": None,
            "llm_error": None,
            "vector_error": None,
            "skipped": True,
            "skip_reason": behavior.get("insufficient_reason"),
        }

    if enable_vector:
        if retriever is None:
            raise RuntimeError("enable_vector=True requires retriever")
        try:
            vec_cands = retriever.search(
                behavior["behavior_description_en"], catalog, top_k=top_k
            )
        except Exception as e:
            vector_error = redact(str(e))
            raise

    if enable_llm:
        if llm is None:
            raise RuntimeError("enable_llm=True requires llm client")
        try:
            llm_cands, llm_meta = propose_llm_candidates_batched(
                llm,
                behavior,
                catalog,
                batch_size=llm_batch_size,
                description_max_chars=description_max_chars,
            )
            if llm_meta.get("errors"):
                llm_error = "; ".join(llm_meta["errors"])
        except Exception as e:
            llm_error = redact(str(e))
            llm_cands = []
            llm_meta = {"errors": [llm_error]}

    merged = merge_candidates(
        behavior,
        llm_cands if enable_llm else [],
        vec_cands if enable_vector else [],
    )
    return {
        "llm_candidates": llm_cands,
        "vector_candidates": vec_cands,
        "merged_candidates": merged,
        "llm_meta": llm_meta,
        "llm_error": llm_error,
        "vector_error": vector_error,
        "skipped": False,
        "skip_reason": None,
        "enable_llm": enable_llm,
        "enable_vector": enable_vector,
        "top_k": top_k if enable_vector else None,
    }


def merge_candidates(
    behavior: dict,
    llm_cands: list[dict] | None,
    vec_cands: list[dict] | None,
) -> list[dict]:
    llm_cands = llm_cands or []
    vec_cands = vec_cands or []
    by_tid: dict[str, dict] = {}
    for c in llm_cands:
        tid = c["technique_id"]
        by_tid[tid] = {
            "run_id": behavior["run_id"],
            "agent_id": behavior["agent_id"],
            "trace_file": behavior.get("trace_file"),
            "step_id": behavior["step_id"],
            "technique_id": tid,
            "technique_name": c["technique_name"],
            "candidate_source": "llm",
            "llm_reason": c.get("reason"),
            "vector_score": None,
            "vector_rank": None,
            "is_deprecated": c.get("is_deprecated", False),
            "evidence": behavior.get("evidence"),
            "information_sufficient": behavior.get("information_sufficient"),
        }
    for c in vec_cands:
        tid = c["technique_id"]
        if tid in by_tid:
            by_tid[tid]["candidate_source"] = "both"
            by_tid[tid]["vector_score"] = c.get("vector_score")
            by_tid[tid]["vector_rank"] = c.get("rank")
            by_tid[tid]["is_deprecated"] = c.get("is_deprecated", by_tid[tid]["is_deprecated"])
        else:
            by_tid[tid] = {
                "run_id": behavior["run_id"],
                "agent_id": behavior["agent_id"],
                "trace_file": behavior.get("trace_file"),
                "step_id": behavior["step_id"],
                "technique_id": tid,
                "technique_name": c["technique_name"],
                "candidate_source": "vector",
                "llm_reason": None,
                "vector_score": c.get("vector_score"),
                "vector_rank": c.get("rank"),
                "is_deprecated": c.get("is_deprecated", False),
                "evidence": behavior.get("evidence"),
                "information_sufficient": behavior.get("information_sufficient"),
            }
    # stable order: both, then llm, then vector by score
    def sort_key(x: dict):
        src_rank = {"both": 0, "llm": 1, "vector": 2}[x["candidate_source"]]
        score = x["vector_score"] if x["vector_score"] is not None else -1.0
        return (src_rank, -score, x["technique_id"])

    return sorted(by_tid.values(), key=sort_key)
