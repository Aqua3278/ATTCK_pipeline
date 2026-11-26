#!/usr/bin/env python3
"""Phase 2: download CTI / ATTACK-BERT, build FAISS parent-technique index.

Does NOT call LLM, does NOT read Trace for mapping.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]  # ATTCK_pipeline
PHASE2 = ROOT / "resources"
RAW_CTI = PHASE2 / "raw" / "cti"
PROCESSED = PHASE2 / "processed"
INDEX_DIR = PHASE2 / "index"
HF_CACHE = PHASE2 / "hf_cache"
MANIFEST_PATH = PHASE2 / "RESOURCE_MANIFEST.json"

CTI_URL = (
    "https://raw.githubusercontent.com/mitre/cti/master/"
    "enterprise-attack/enterprise-attack.json"
)
ATTACK_BERT_ID = "basel/ATTACK-BERT"
TOP_K = 5

# Force HF cache onto E: project path (never C: default)
os.environ["HF_HOME"] = str(HF_CACHE)
os.environ["HUGGINGFACE_HUB_CACHE"] = str(HF_CACHE / "hub")
os.environ["TRANSFORMERS_CACHE"] = str(HF_CACHE / "transformers")
os.environ["SENTENCE_TRANSFORMERS_HOME"] = str(HF_CACHE / "sentence_transformers")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, timeout: int = 300) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[download] {url}")
    print(f"  -> {dest}")
    req = urllib.request.Request(url, headers={"User-Agent": "ATTCK_pipeline-phase2/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out)
    print(f"  size={dest.stat().st_size} sha256={sha256_file(dest)}")


def external_tid(obj: dict) -> str | None:
    for ref in obj.get("external_references") or []:
        if ref.get("source_name") == "mitre-attack" and re.fullmatch(r"T\d{4}", str(ref.get("external_id") or "")):
            return ref["external_id"]
    return None


def prepare_cti() -> dict:
    RAW_CTI.mkdir(parents=True, exist_ok=True)
    stix_path = RAW_CTI / "enterprise-attack.json"
    if not stix_path.exists() or stix_path.stat().st_size < 1000:
        download(CTI_URL, stix_path)

    print("[cti] loading STIX…")
    data = json.loads(stix_path.read_text(encoding="utf-8"))
    objects = data.get("objects") or []

    parents: list[dict] = []
    seen: set[str] = set()
    skipped_sub = 0
    skipped_flag_missing = 0
    skipped_no_tid = 0
    skipped_revoked = 0
    skipped_dup = 0

    for obj in objects:
        if obj.get("type") != "attack-pattern":
            continue
        # Strict: only x_mitre_is_subtechnique == false (no inheritance from children)
        flag = obj.get("x_mitre_is_subtechnique")
        if flag is True:
            skipped_sub += 1
            continue
        if flag is not False:
            skipped_flag_missing += 1
            continue
        if obj.get("revoked") is True or obj.get("x_mitre_deprecated") is True:
            skipped_revoked += 1
            continue
        tid = external_tid(obj)
        if not tid:
            skipped_no_tid += 1
            continue
        if tid in seen:
            skipped_dup += 1
            continue
        seen.add(tid)

        # Parent-only detection field (string in current enterprise-attack.json)
        detection = None
        raw_det = obj.get("x_mitre_detection")
        if isinstance(raw_det, str) and raw_det.strip():
            detection = raw_det.strip()
        elif isinstance(raw_det, list):
            parts = [x.strip() for x in raw_det if isinstance(x, str) and x.strip()]
            detection = "\n".join(parts) if parts else None

        parents.append(
            {
                "technique_id": tid,
                "name": obj.get("name") or "",
                "description": obj.get("description") or "",
                "detection": detection,  # null if absent on this parent object
                "stix_id": obj.get("id"),
                "attack_spec_version": obj.get("x_mitre_version"),
                "modified": obj.get("modified"),
                "created": obj.get("created"),
            }
        )

    parents.sort(key=lambda x: x["technique_id"])
    out_path = PROCESSED / "techniques_parent.json"
    PROCESSED.mkdir(parents=True, exist_ok=True)
    payload = {
        "source_url": CTI_URL,
        "source_file": str(stix_path.relative_to(ROOT)).replace("\\", "/"),
        "source_sha256": sha256_file(stix_path),
        "extracted_at_utc": datetime.now(timezone.utc).isoformat(),
        "filter": {
            "type": "attack-pattern",
            "x_mitre_is_subtechnique": False,
            "exclude_revoked_deprecated": True,
            "tid_pattern": r"T\d{4}",
            "no_subtechnique_field_inheritance": True,
        },
        "counts": {
            "parent_techniques": len(parents),
            "skipped_subtechnique_true": skipped_sub,
            "skipped_subtechnique_flag_not_false": skipped_flag_missing,
            "skipped_no_tid": skipped_no_tid,
            "skipped_revoked_or_deprecated": skipped_revoked,
            "skipped_duplicate_tid": skipped_dup,
        },
        "techniques": parents,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[cti] parents={len(parents)} -> {out_path}")
    return payload


def build_encode_text(tech: dict) -> str:
    parts = [tech.get("name") or "", tech.get("description") or ""]
    det = tech.get("detection")
    if isinstance(det, str) and det.strip():
        parts.append(det.strip())
    return "\n\n".join(p for p in parts if p).strip()


def build_index(cti_payload: dict) -> dict:
    from sentence_transformers import SentenceTransformer
    import faiss

    techniques = cti_payload["techniques"]
    texts = [build_encode_text(t) for t in techniques]
    empty = [techniques[i]["technique_id"] for i, t in enumerate(texts) if not t]
    if empty:
        raise RuntimeError(f"empty encode text for TIDs: {empty[:10]}")

    print(f"[model] loading {ATTACK_BERT_ID} with HF_HOME={os.environ['HF_HOME']}")
    # Verify cache is under phase2
    if Path(os.environ["HF_HOME"]).resolve() != HF_CACHE.resolve():
        raise RuntimeError("HF_HOME not pointing to resources/hf_cache")

    t0 = time.time()
    model = SentenceTransformer(ATTACK_BERT_ID, cache_folder=str(HF_CACHE / "sentence_transformers"))
    load_s = time.time() - t0
    # Resolve revision from hub cache if possible
    revision = None
    try:
        from huggingface_hub import model_info

        revision = model_info(ATTACK_BERT_ID).sha
    except Exception as e:  # noqa: BLE001
        print(f"[warn] could not fetch model_info sha: {e}")

    print(f"[model] loaded in {load_s:.1f}s; encoding {len(texts)} texts…")
    t1 = time.time()
    emb = model.encode(
        texts,
        batch_size=32,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,  # L2 normalize for IP = cosine
    )
    enc_s = time.time() - t1
    emb = np.asarray(emb, dtype=np.float32)
    if emb.ndim != 2:
        raise RuntimeError(f"unexpected emb shape {emb.shape}")
    dim = int(emb.shape[1])
    # Check L2 norms ~ 1
    norms = np.linalg.norm(emb, axis=1)
    if not np.allclose(norms, 1.0, atol=1e-3):
        raise RuntimeError(f"L2 norms not ~1: min={norms.min()} max={norms.max()}")

    index = faiss.IndexFlatIP(dim)
    index.add(emb)
    if index.ntotal != len(techniques):
        raise RuntimeError("index.ntotal mismatch")

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    index_path = INDEX_DIR / "attack_bert_parent.faiss"
    faiss.write_index(index, str(index_path))

    id_map = {
        "model_id": ATTACK_BERT_ID,
        "model_revision": revision,
        "embedding_dim": dim,
        "normalize_l2": True,
        "index_type": "IndexFlatIP",
        "top_k_default": TOP_K,
        "n_vectors": len(techniques),
        "encode_fields": ["name", "description", "detection(if present on parent)"],
        "encode_seconds": enc_s,
        "load_seconds": load_s,
        "rows": [
            {
                "index": i,
                "technique_id": techniques[i]["technique_id"],
                "name": techniques[i]["name"],
            }
            for i in range(len(techniques))
        ],
    }
    id_map_path = INDEX_DIR / "id_map.json"
    id_map_path.write_text(json.dumps(id_map, ensure_ascii=False, indent=2), encoding="utf-8")

    # Persist encode texts for audit (not used as gold)
    texts_path = PROCESSED / "technique_encode_texts.jsonl"
    with texts_path.open("w", encoding="utf-8") as f:
        for i, tech in enumerate(techniques):
            f.write(
                json.dumps(
                    {
                        "index": i,
                        "technique_id": tech["technique_id"],
                        "text": texts[i],
                        "text_sha256": hashlib.sha256(texts[i].encode("utf-8")).hexdigest(),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    meta = {
        "index_path": str(index_path.relative_to(ROOT)).replace("\\", "/"),
        "id_map_path": str(id_map_path.relative_to(ROOT)).replace("\\", "/"),
        "index_sha256": sha256_file(index_path),
        "embedding_dim": dim,
        "n_vectors": len(techniques),
        "model_revision": revision,
        "norms_min": float(norms.min()),
        "norms_max": float(norms.max()),
        "load_seconds": load_s,
        "encode_seconds": enc_s,
        "hf_home": str(HF_CACHE),
    }
    print(f"[index] ntotal={index.ntotal} dim={dim} -> {index_path}")
    return meta, model, index, id_map, texts



def retrieval_smoke(model, index, id_map, texts) -> list[dict]:
    import faiss

    # Use a few technique texts (shifted) and one paraphrased English query
    queries = []
    rows = id_map["rows"]
    # pick deterministic indices
    pick = [0, len(rows) // 3, len(rows) // 2, (2 * len(rows)) // 3, len(rows) - 1]
    for i in pick:
        queries.append(
            {
                "query_id": f"self_{rows[i]['technique_id']}",
                "text": texts[i],
                "expect_near": rows[i]["technique_id"],
            }
        )
    queries.append(
        {
            "query_id": "paraphrase_credential_dump",
            "text": (
                "Adversaries may attempt to dump credentials from operating system "
                "memory or authentication stores to obtain account passwords."
            ),
            "expect_near": None,
        }
    )

    results = []
    for q in queries:
        qemb = model.encode(
            [q["text"]],
            convert_to_numpy=True,
            normalize_embeddings=True,
        ).astype(np.float32)
        scores, idxs = index.search(qemb, TOP_K)
        hits = []
        for score, idx in zip(scores[0].tolist(), idxs[0].tolist()):
            if idx < 0:
                continue
            row = rows[idx]
            hits.append(
                {
                    "rank": len(hits) + 1,
                    "index": int(idx),
                    "technique_id": row["technique_id"],
                    "name": row["name"],
                    "score_inner_product": float(score),
                }
            )
        # validate mapping
        for h in hits:
            if id_map["rows"][h["index"]]["technique_id"] != h["technique_id"]:
                raise RuntimeError("id_map mismatch during retrieval")
        results.append({"query_id": q["query_id"], "expect_near": q["expect_near"], "top_k": hits})
        print(f"[retrieve] {q['query_id']}: {[h['technique_id'] for h in hits]}")
    return results


def main() -> int:
    print(f"ROOT={ROOT}")
    print(f"HF_HOME={os.environ['HF_HOME']}")
    if "C:\\Users" in str(HF_CACHE) or str(HF_CACHE).lower().startswith("c:"):
        # Still OK if project is on C; user project is on E
        pass
    if not str(HF_CACHE.resolve()).lower().startswith("e:"):
        print(f"[warn] hf_cache not on E: {HF_CACHE.resolve()}")

    cti = prepare_cti()
    parent_tids = {t["technique_id"] for t in cti["techniques"]}
    if len(parent_tids) != len(cti["techniques"]):
        raise RuntimeError("duplicate technique IDs after extract")

    # Field completeness stats
    n_desc = sum(1 for t in cti["techniques"] if (t.get("description") or "").strip())
    n_det = sum(1 for t in cti["techniques"] if (t.get("detection") or "").strip())
    n_name = sum(1 for t in cti["techniques"] if (t.get("name") or "").strip())

    index_meta, model, index, id_map, texts = build_index(cti)
    retrieval = retrieval_smoke(model, index, id_map, texts)

    # Ensure no files written under C default hub for this run — best-effort check
    default_c = Path.home() / ".cache" / "huggingface"
    cache_note = {
        "configured_hf_home": str(HF_CACHE.resolve()),
        "default_user_cache_exists": default_c.exists(),
        "hub_under_phase2": (HF_CACHE / "hub").exists() or (HF_CACHE / "sentence_transformers").exists(),
    }

    manifest = {
        "phase": 2,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "project_root": str(ROOT),
        "cti": {
            "url": CTI_URL,
            "raw_path": "resources/raw/cti/enterprise-attack.json",
            "raw_sha256": cti["source_sha256"],
            "processed_path": "resources/processed/techniques_parent.json",
            "parent_count": cti["counts"]["parent_techniques"],
            "counts": cti["counts"],
            "field_completeness": {
                "with_name": n_name,
                "with_description": n_desc,
                "with_detection": n_det,
                "detection_missing": cti["counts"]["parent_techniques"] - n_det,
            },
        },
        "attack_bert": {
            "model_id": ATTACK_BERT_ID,
            "revision": index_meta["model_revision"],
            "hf_cache": "resources/hf_cache",
            "embedding_dim": index_meta["embedding_dim"],
            "normalize_l2": True,
            "load_seconds": index_meta["load_seconds"],
            "encode_seconds": index_meta["encode_seconds"],
        },
        "faiss": {
            "index_type": "IndexFlatIP",
            "path": index_meta["index_path"],
            "sha256": index_meta["index_sha256"],
            "ntotal": index_meta["n_vectors"],
            "id_map_path": index_meta["id_map_path"],
            "top_k_default": TOP_K,
            "norms_min": index_meta["norms_min"],
            "norms_max": index_meta["norms_max"],
        },
        "retrieval_smoke": retrieval,
        "cache_note": cache_note,
        "dependencies": {},
    }

    # Record package versions
    import importlib

    for name in (
        "torch",
        "transformers",
        "sentence_transformers",
        "faiss",
        "numpy",
        "huggingface_hub",
    ):
        try:
            m = importlib.import_module(name if name != "faiss" else "faiss")
            manifest["dependencies"][name] = getattr(m, "__version__", "unknown")
        except Exception as e:  # noqa: BLE001
            manifest["dependencies"][name] = f"ERROR:{e}"

    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    smoke_path = PROCESSED / "retrieval_smoke.json"
    smoke_path.write_text(json.dumps(retrieval, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] manifest -> {MANIFEST_PATH}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        # Fail visibly; do not silently substitute
        err_path = PHASE2 / "PHASE2_ERROR.txt"
        err_path.write_text(f"{type(e).__name__}: {e}\n", encoding="utf-8")
        print(f"[FATAL] {type(e).__name__}: {e}", file=sys.stderr)
        raise
