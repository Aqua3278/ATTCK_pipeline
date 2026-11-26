#!/usr/bin/env python3
"""Complete Phase 2: finish ATTACK-BERT download, build FAISS index, validate.

Uses existing processed techniques_parent.json. No LLM, no Trace mapping.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PHASE2 = ROOT / "resources"
HF_CACHE = PHASE2 / "hf_cache"
INDEX_DIR = PHASE2 / "index"
PROCESSED = PHASE2 / "processed"
MODEL_ID = "basel/ATTACK-BERT"
TOP_K = 5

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


def encode_text(tech: dict) -> str:
    parts = [tech.get("name") or "", tech.get("description") or ""]
    det = tech.get("detection")
    if isinstance(det, str) and det.strip():
        parts.append(det.strip())
    return "\n\n".join(p for p in parts if p).strip()


def main() -> int:
    if not str(HF_CACHE.resolve()).lower().startswith("e:"):
        raise RuntimeError(f"HF cache must be on E: drive, got {HF_CACHE}")

    cti_path = PROCESSED / "techniques_parent.json"
    cti = json.loads(cti_path.read_text(encoding="utf-8"))
    techniques = cti["techniques"]
    ids = [t["technique_id"] for t in techniques]
    if len(ids) != len(set(ids)):
        raise RuntimeError("duplicate technique IDs")

    print("[hub] snapshot_download ATTACK-BERT into project hf_cache")
    from huggingface_hub import model_info, snapshot_download

    info = model_info(MODEL_ID)
    revision = info.sha
    print(f"  revision={revision}")
    t0 = time.time()
    snap = snapshot_download(
        repo_id=MODEL_ID,
        revision=revision,
        cache_dir=str(HF_CACHE / "hub"),
        local_files_only=False,
    )
    print(f"  snapshot={snap} ({time.time()-t0:.1f}s)")

    # Ensure no incomplete blobs remain for main weight
    incompletes = list((HF_CACHE / "hub").rglob("*.incomplete"))
    if incompletes:
        raise RuntimeError(f"incomplete downloads remain: {incompletes[:5]}")

    from sentence_transformers import SentenceTransformer
    import faiss

    print("[model] SentenceTransformer load (no fine-tune)")
    t1 = time.time()
    model = SentenceTransformer(
        MODEL_ID,
        cache_folder=str(HF_CACHE / "hub"),
        revision=revision,
    )
    load_s = time.time() - t1
    print(f"  loaded in {load_s:.1f}s")

    texts = [encode_text(t) for t in techniques]
    if any(not t for t in texts):
        raise RuntimeError("empty encode text found")

    print(f"[encode] n={len(texts)} normalize_embeddings=True")
    t2 = time.time()
    emb = model.encode(
        texts,
        batch_size=16,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    encode_s = time.time() - t2
    emb = np.asarray(emb, dtype=np.float32)
    norms = np.linalg.norm(emb, axis=1)
    dim = int(emb.shape[1])
    print(f"  shape={emb.shape} norms=[{norms.min():.6f},{norms.max():.6f}]")

    index = faiss.IndexFlatIP(dim)
    index.add(emb)
    if index.ntotal != len(ids):
        raise RuntimeError("index size mismatch")

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    faiss_path = INDEX_DIR / "attack_bert_parent.faiss"
    id_map_path = INDEX_DIR / "id_map.json"
    emb_path = INDEX_DIR / "embeddings.npy"
    faiss.write_index(index, str(faiss_path))
    np.save(emb_path, emb)

    id_map = {
        "schema_version": "id_map_0.1",
        "model_id": MODEL_ID,
        "model_revision": revision,
        "index_type": "IndexFlatIP",
        "normalize_l2": True,
        "metric_note": "Inner product on L2-normalized vectors equals cosine similarity; score is for recall only, not mapping probability.",
        "embedding_dim": dim,
        "count": len(ids),
        "top_k_default": TOP_K,
        "encode_fields": ["name", "description", "detection_if_present_on_parent"],
        "detection_note": "Current enterprise-attack.json attack-pattern objects have no x_mitre_detection; encode_text uses name+description only when detection is null.",
        "index_to_technique_id": {str(i): tid for i, tid in enumerate(ids)},
        "technique_id_to_index": {tid: i for i, tid in enumerate(ids)},
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "load_seconds": round(load_s, 2),
        "encode_seconds": round(encode_s, 2),
    }
    id_map_path.write_text(json.dumps(id_map, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- validation / retrieval smoke ---
    by_id = {t["technique_id"]: t for t in techniques}
    rng = np.random.default_rng(42)
    pick = [ids[i] for i in rng.choice(len(ids), size=5, replace=False)]
    paraphrases = [
        ("cred_dump", "Adversaries dump credentials from OS memory or the SAM database."),
        ("phishing", "Adversaries send spearphishing emails with malicious attachments."),
        ("scan", "Adversaries scan remote network services to discover reachable hosts."),
    ]

    cases = []
    for tid in pick:
        q = encode_text(by_id[tid])
        qv = model.encode([q], convert_to_numpy=True, normalize_embeddings=True).astype(np.float32)
        scores, idxs = index.search(qv, TOP_K)
        hits = []
        for rank, (sc, ix) in enumerate(zip(scores[0].tolist(), idxs[0].tolist()), 1):
            hit = id_map["index_to_technique_id"][str(int(ix))]
            hits.append(
                {
                    "rank": rank,
                    "index": int(ix),
                    "technique_id": hit,
                    "name": by_id[hit]["name"],
                    "score_ip": float(sc),
                    "map_ok": id_map["technique_id_to_index"][hit] == int(ix),
                }
            )
        cases.append(
            {
                "query_type": "self_text",
                "technique_id": tid,
                "name": by_id[tid]["name"],
                "self_rank": next((h["rank"] for h in hits if h["technique_id"] == tid), None),
                "hits": hits,
            }
        )

    for label, text in paraphrases:
        qv = model.encode([text], convert_to_numpy=True, normalize_embeddings=True).astype(np.float32)
        scores, idxs = index.search(qv, TOP_K)
        hits = []
        for rank, (sc, ix) in enumerate(zip(scores[0].tolist(), idxs[0].tolist()), 1):
            hit = id_map["index_to_technique_id"][str(int(ix))]
            hits.append(
                {
                    "rank": rank,
                    "technique_id": hit,
                    "name": by_id[hit]["name"],
                    "score_ip": float(sc),
                    "valid_parent": hit in by_id and "." not in hit,
                }
            )
        cases.append({"query_type": "paraphrase", "label": label, "text": text, "hits": hits})

    # reload test from disk
    index2 = faiss.read_index(str(faiss_path))
    id_map2 = json.loads(id_map_path.read_text(encoding="utf-8"))
    assert index2.ntotal == id_map2["count"] == len(ids)

    val = {
        "top_k": TOP_K,
        "note": "Retrieval smoke only; scores are not mapping confidence.",
        "index_reload_ok": True,
        "embedding_dim": dim,
        "ntotal": int(index.ntotal),
        "norm_min": float(norms.min()),
        "norm_max": float(norms.max()),
        "self_ranks": [c.get("self_rank") for c in cases if c["query_type"] == "self_text"],
        "cases": cases,
    }
    val_path = PHASE2 / "validation" / "retrieval_smoke.json"
    val_path.parent.mkdir(parents=True, exist_ok=True)
    val_path.write_text(json.dumps(val, ensure_ascii=False, indent=2), encoding="utf-8")

    # enrich CTI meta: detection absent note
    det_present = sum(1 for t in techniques if t.get("detection"))
    raw_cti = PHASE2 / "raw" / "cti" / "enterprise-attack.json"

    artifacts = {}
    for p in [
        raw_cti,
        cti_path,
        faiss_path,
        id_map_path,
        emb_path,
    ]:
        artifacts[str(p.relative_to(ROOT).as_posix())] = {
            "bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        }

    # hub snapshot weight file checksum if present
    weight = Path(snap) / "pytorch_model.bin"
    if weight.exists():
        artifacts[str(weight.relative_to(ROOT).as_posix()) if str(weight).startswith(str(ROOT)) else str(weight)] = {
            "bytes": weight.stat().st_size,
            "sha256": sha256_file(weight),
            "note": "ATTACK-BERT weight under hf_cache",
        }

    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "cti": {
            "parent_count": len(techniques),
            "unique_ids": len(set(ids)),
            "with_detection_field": det_present,
            "detection_field_status": "absent_in_source_stix_x_mitre_detection_for_all_parents",
            "source_file": "resources/raw/cti/enterprise-attack.json",
            "source_sha256": sha256_file(raw_cti),
            "processed_file": "resources/processed/techniques_parent.json",
        },
        "model": {
            "model_id": MODEL_ID,
            "revision": revision,
            "hf_cache": str(HF_CACHE.as_posix()),
            "snapshot_path": snap,
            "load_seconds": round(load_s, 2),
            "encode_seconds": round(encode_s, 2),
            "embedding_dim": dim,
            "fine_tuned": False,
        },
        "index": {
            "type": "IndexFlatIP",
            "normalize_l2": True,
            "ntotal": int(index.ntotal),
            "faiss": "resources/index/attack_bert_parent.faiss",
            "id_map": "resources/index/id_map.json",
            "top_k_default": TOP_K,
        },
        "artifacts": artifacts,
        "dependencies": {
            "python": sys.version,
            "faiss": __import__("faiss").__version__,
            "sentence_transformers": __import__("sentence_transformers").__version__,
            "torch": __import__("torch").__version__,
            "numpy": np.__version__,
            "huggingface_hub": __import__("huggingface_hub").__version__,
        },
        "validation": {
            "retrieval_smoke": "resources/validation/retrieval_smoke.json",
            "self_ranks": val["self_ranks"],
        },
        "no_llm": True,
        "no_trace_mapping": True,
    }
    (PHASE2 / "RESOURCE_MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("[done] index + validation + manifest")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        err = PHASE2 / "validation" / "phase2_error.txt"
        err.parent.mkdir(parents=True, exist_ok=True)
        err.write_text(f"{type(e).__name__}: {e}\n", encoding="utf-8")
        print(f"[FAIL] {type(e).__name__}: {e}", file=sys.stderr)
        raise
