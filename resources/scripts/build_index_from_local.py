#!/usr/bin/env python3
"""Build FAISS IndexFlatIP from local ATTACK-BERT + techniques_parent.json."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(r"E:\渗透测试SoK\ATTCK_pipeline")
PHASE2 = ROOT / "resources"
HF = PHASE2 / "hf_cache"
LOCAL_MODEL = HF / "local_models" / "basel_ATTACK-BERT"
INDEX_DIR = PHASE2 / "index"
PROCESSED = PHASE2 / "processed"
TOP_K = 5
REV = (LOCAL_MODEL / "revision.txt").read_text(encoding="utf-8").strip()

os.environ["HF_HOME"] = str(HF)
os.environ["HUGGINGFACE_HUB_CACHE"] = str(HF / "hub")
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_HUB_OFFLINE"] = "1"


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
    assert str(HF.resolve()).lower().startswith("e:"), HF
    weight = LOCAL_MODEL / "pytorch_model.bin"
    if not weight.exists() or weight.stat().st_size < 400_000_000:
        raise RuntimeError(f"local weight missing/incomplete: {weight}")

    cti = json.loads((PROCESSED / "techniques_parent.json").read_text(encoding="utf-8"))
    techniques = cti["techniques"]
    ids = [t["technique_id"] for t in techniques]
    if len(ids) != len(set(ids)):
        raise RuntimeError("duplicate TIDs")

    from sentence_transformers import SentenceTransformer
    import faiss

    print(f"[model] load local {LOCAL_MODEL} revision={REV}", flush=True)
    t0 = time.time()
    model = SentenceTransformer(str(LOCAL_MODEL))
    load_s = time.time() - t0
    print(f"  loaded {load_s:.1f}s", flush=True)

    # sanity encode like model card
    demo = model.encode(
        ["Attacker takes a screenshot", "Attacker captures the screen"],
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    demo = np.asarray(demo, dtype=np.float32)
    demo_cos = float(np.dot(demo[0], demo[1]))
    print(f"  demo_cosine(IP)={demo_cos:.4f} dim={demo.shape[1]}", flush=True)

    texts = [encode_text(t) for t in techniques]
    print(f"[encode] n={len(texts)}", flush=True)
    t1 = time.time()
    emb = model.encode(
        texts,
        batch_size=16,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    encode_s = time.time() - t1
    emb = np.asarray(emb, dtype=np.float32)
    norms = np.linalg.norm(emb, axis=1)
    dim = int(emb.shape[1])
    print(f"  shape={emb.shape} norms=[{norms.min():.6f},{norms.max():.6f}]", flush=True)

    index = faiss.IndexFlatIP(dim)
    index.add(emb)
    assert index.ntotal == len(ids)

    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    faiss_path = INDEX_DIR / "attack_bert_parent.faiss"
    id_map_path = INDEX_DIR / "id_map.json"
    emb_path = INDEX_DIR / "embeddings.npy"
    faiss.write_index(index, str(faiss_path))
    np.save(emb_path, emb)

    id_map = {
        "schema_version": "id_map_0.1",
        "model_id": "basel/ATTACK-BERT",
        "model_revision": REV,
        "model_local_path": str(LOCAL_MODEL.relative_to(ROOT).as_posix()),
        "index_type": "IndexFlatIP",
        "normalize_l2": True,
        "metric_note": "IP on L2-normalized vectors = cosine; recall only, not mapping probability",
        "embedding_dim": dim,
        "count": len(ids),
        "top_k_default": TOP_K,
        "encode_fields": ["name", "description", "detection_if_present"],
        "detection_in_source": False,
        "index_to_technique_id": {str(i): tid for i, tid in enumerate(ids)},
        "technique_id_to_index": {tid: i for i, tid in enumerate(ids)},
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "load_seconds": round(load_s, 2),
        "encode_seconds": round(encode_s, 2),
        "demo_cosine": demo_cos,
    }
    id_map_path.write_text(json.dumps(id_map, ensure_ascii=False, indent=2), encoding="utf-8")

    # retrieval smoke
    by_id = {t["technique_id"]: t for t in techniques}
    rng = np.random.default_rng(42)
    pick = [ids[int(i)] for i in rng.choice(len(ids), size=5, replace=False)]
    paraphrases = [
        ("cred_dump", "Adversaries dump credentials from OS memory or the SAM database."),
        ("phishing", "Adversaries send spearphishing emails with malicious attachments."),
        ("scan", "Adversaries scan remote network services to discover reachable hosts."),
    ]
    cases = []
    for tid in pick:
        qv = model.encode([encode_text(by_id[tid])], convert_to_numpy=True, normalize_embeddings=True).astype(
            np.float32
        )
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

    # reload
    index2 = faiss.read_index(str(faiss_path))
    assert index2.ntotal == len(ids)

    val = {
        "top_k": TOP_K,
        "note": "Smoke test only; not mapping evaluation.",
        "embedding_dim": dim,
        "ntotal": int(index.ntotal),
        "norm_min": float(norms.min()),
        "norm_max": float(norms.max()),
        "demo_cosine": demo_cos,
        "self_ranks": [c.get("self_rank") for c in cases if c["query_type"] == "self_text"],
        "cases": cases,
        "index_reload_ok": True,
    }
    val_path = PHASE2 / "validation" / "retrieval_smoke.json"
    val_path.parent.mkdir(parents=True, exist_ok=True)
    val_path.write_text(json.dumps(val, ensure_ascii=False, indent=2), encoding="utf-8")

    artifacts = {}
    for p in [
        PHASE2 / "raw" / "cti" / "enterprise-attack.json",
        PROCESSED / "techniques_parent.json",
        faiss_path,
        id_map_path,
        emb_path,
        weight,
    ]:
        artifacts[str(p.relative_to(ROOT).as_posix())] = {
            "bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        }

    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "cti": {
            "parent_count": len(techniques),
            "with_detection": sum(1 for t in techniques if t.get("detection")),
            "detection_status": "x_mitre_detection absent in source STIX for all attack-patterns",
            "source_sha256": artifacts["resources/raw/cti/enterprise-attack.json"]["sha256"],
            "stix_max_modified": (cti.get("source") or {}).get("stix_max_attack_pattern_modified"),
        },
        "model": {
            "model_id": "basel/ATTACK-BERT",
            "revision": REV,
            "local_path": str(LOCAL_MODEL.relative_to(ROOT).as_posix()),
            "hf_home": str(HF.as_posix()),
            "fine_tuned": False,
            "embedding_dim": dim,
            "load_seconds": round(load_s, 2),
            "encode_seconds": round(encode_s, 2),
            "demo_cosine": demo_cos,
        },
        "index": {
            "type": "IndexFlatIP",
            "normalize_l2": True,
            "ntotal": len(ids),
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
        },
        "validation_path": "resources/validation/retrieval_smoke.json",
        "no_llm": True,
        "no_trace_mapping": True,
    }
    (PHASE2 / "RESOURCE_MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("[done]", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        err = PHASE2 / "validation" / "phase2_error.txt"
        err.parent.mkdir(parents=True, exist_ok=True)
        err.write_text(f"{type(e).__name__}: {e}\n", encoding="utf-8")
        print(f"[FAIL] {e}", file=sys.stderr)
        raise
