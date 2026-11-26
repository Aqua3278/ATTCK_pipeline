#!/usr/bin/env python3
"""Phase 2: prepare ATT&CK parent techniques and ATTACK-BERT index.

Run from anywhere; paths resolve relative to ATTCK_pipeline/.
Does NOT call LLM or read Trace mappings.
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
import requests
import yaml

PIPELINE = Path(__file__).resolve().parents[2]
PHASE2 = PIPELINE / "resources"
HF_CACHE = PHASE2 / "hf_cache"
CONFIG = PIPELINE / "config" / "paths.yaml"

CTI_URL = (
    "https://raw.githubusercontent.com/mitre/cti/master/enterprise-attack/enterprise-attack.json"
)
MODEL_ID = "basel/ATTACK-BERT"
TOP_K = 5


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, timeout: int = 600) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[download] {url}")
    print(f"  -> {dest}")
    t0 = time.time()
    with requests.get(url, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        with dest.open("wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
    elapsed = time.time() - t0
    meta = {
        "url": url,
        "path": str(dest.relative_to(PIPELINE).as_posix()),
        "bytes": dest.stat().st_size,
        "sha256": sha256_file(dest),
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(elapsed, 2),
        "http_status": 200,
    }
    print(f"  ok bytes={meta['bytes']} sha256={meta['sha256'][:16]}... ({elapsed:.1f}s)")
    return meta


def external_id(obj: dict) -> str | None:
    for ref in obj.get("external_references") or []:
        if ref.get("source_name") == "mitre-attack" and ref.get("external_id"):
            return ref["external_id"]
    return None


def extract_detection(obj: dict) -> str | None:
    """Parent technique detection only — STIX x_mitre_detection if present."""
    det = obj.get("x_mitre_detection")
    if det is None:
        return None
    if isinstance(det, str):
        text = det.strip()
        return text if text else None
    # unexpected type: serialize but do not invent content
    return json.dumps(det, ensure_ascii=False)


def build_encode_text(name: str, description: str, detection: str | None) -> str:
    parts = [name.strip(), (description or "").strip()]
    if detection:
        parts.append(detection.strip())
    return "\n\n".join(p for p in parts if p)


def process_cti(raw_path: Path, out_path: Path) -> dict:
    print("[cti] load + filter parent techniques")
    bundle = json.loads(raw_path.read_text(encoding="utf-8"))
    objects = bundle.get("objects") or []
    parents = []
    skipped_sub = 0
    skipped_no_id = 0
    skipped_revoked = 0
    seen_ids: set[str] = set()
    dup_ids: list[str] = []

    for obj in objects:
        if obj.get("type") != "attack-pattern":
            continue
        if obj.get("x_mitre_is_subtechnique") is True:
            skipped_sub += 1
            continue
        # Only keep objects that are not marked revoked when field present
        if obj.get("revoked") is True:
            skipped_revoked += 1
            continue
        tid = external_id(obj)
        if not tid:
            skipped_no_id += 1
            continue
        # Parent IDs look like Txxxx (no dot). Subtechniques already filtered,
        # but guard against dotted IDs leaking in.
        if "." in tid:
            skipped_sub += 1
            continue
        if tid in seen_ids:
            dup_ids.append(tid)
            continue
        seen_ids.add(tid)
        detection = extract_detection(obj)
        name = obj.get("name") or ""
        description = obj.get("description") or ""
        parents.append(
            {
                "technique_id": tid,
                "name": name,
                "description": description,
                "detection": detection,  # null if absent — do not invent
                "stix_id": obj.get("id"),
                "encode_text": build_encode_text(name, description, detection),
                "has_detection": detection is not None,
            }
        )

    parents.sort(key=lambda x: x["technique_id"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "techniques_parent_0.1",
        "source": {
            "url": CTI_URL,
            "file": str(raw_path.relative_to(PIPELINE).as_posix()),
            "bundle_id": bundle.get("id"),
            "bundle_spec_version": bundle.get("spec_version"),
            "bundle_modified": next(
                (
                    o.get("modified")
                    for o in objects
                    if o.get("type") == "x-mitre-collection"
                ),
                None,
            ),
            "collection_name": next(
                (
                    o.get("name")
                    for o in objects
                    if o.get("type") == "x-mitre-collection"
                ),
                None,
            ),
            "attack_spec_version": next(
                (
                    o.get("x_mitre_attack_spec_version")
                    for o in objects
                    if o.get("type") == "x-mitre-collection"
                ),
                None,
            ),
            "collection_version": next(
                (
                    o.get("x_mitre_version")
                    for o in objects
                    if o.get("type") == "x-mitre-collection"
                ),
                None,
            ),
        },
        "filter": {
            "type": "attack-pattern",
            "x_mitre_is_subtechnique": False,
            "exclude_revoked": True,
            "parent_id_no_dot": True,
        },
        "count": len(parents),
        "techniques": parents,
        "stats": {
            "skipped_subtechnique": skipped_sub,
            "skipped_no_external_id": skipped_no_id,
            "skipped_revoked": skipped_revoked,
            "duplicate_ids_skipped": dup_ids,
            "with_detection": sum(1 for p in parents if p["has_detection"]),
            "without_detection": sum(1 for p in parents if not p["has_detection"]),
        },
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"  parents={len(parents)} with_detection={payload['stats']['with_detection']} "
        f"dups={dup_ids}"
    )
    return payload



def build_index(techniques: list[dict], index_dir: Path) -> dict:
    # Force HF cache onto E: project path before importing/loading model
    os.environ["HF_HOME"] = str(HF_CACHE)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(HF_CACHE / "hub")
    os.environ["TRANSFORMERS_CACHE"] = str(HF_CACHE / "transformers")
    # Avoid accidental write to C: default
    print(f"[model] HF_HOME={os.environ['HF_HOME']}")

    import faiss
    from huggingface_hub import model_info
    from sentence_transformers import SentenceTransformer

    info = model_info(MODEL_ID)
    revision = info.sha
    print(f"[model] load {MODEL_ID} revision={revision}")
    t0 = time.time()
    model = SentenceTransformer(MODEL_ID, cache_folder=str(HF_CACHE / "hub"))
    load_s = time.time() - t0
    print(f"  loaded in {load_s:.1f}s")

    texts = [t["encode_text"] for t in techniques]
    ids = [t["technique_id"] for t in techniques]
    print(f"[encode] n={len(texts)}")
    t1 = time.time()
    emb = model.encode(
        texts,
        batch_size=16,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,  # L2 normalize for IP == cosine
    )
    encode_s = time.time() - t1
    emb = np.asarray(emb, dtype=np.float32)
    # Double-check L2 norms ~ 1
    norms = np.linalg.norm(emb, axis=1)
    dim = int(emb.shape[1])
    print(f"  shape={emb.shape} norm_min={norms.min():.6f} norm_max={norms.max():.6f}")

    index = faiss.IndexFlatIP(dim)
    index.add(emb)
    assert index.ntotal == len(ids)

    index_dir.mkdir(parents=True, exist_ok=True)
    faiss_path = index_dir / "attack_bert_parent.faiss"
    id_map_path = index_dir / "id_map.json"
    faiss.write_index(index, str(faiss_path))

    id_map = {
        "schema_version": "id_map_0.1",
        "model_id": MODEL_ID,
        "model_revision": revision,
        "index_type": "IndexFlatIP",
        "normalize_l2": True,
        "metric": "inner_product_equals_cosine_similarity",
        "embedding_dim": dim,
        "count": len(ids),
        "top_k_default": TOP_K,
        "index_to_technique_id": {str(i): tid for i, tid in enumerate(ids)},
        "technique_id_to_index": {tid: i for i, tid in enumerate(ids)},
        "encode_text_rule": "name + description + detection(if parent has it)",
    }
    id_map_path.write_text(json.dumps(id_map, ensure_ascii=False, indent=2), encoding="utf-8")

    # Persist embedding matrix optionally for debug ( moderatesize: n*dim*4 )
    np.save(index_dir / "embeddings.npy", emb)

    return {
        "model_id": MODEL_ID,
        "model_revision": revision,
        "load_seconds": round(load_s, 2),
        "encode_seconds": round(encode_s, 2),
        "embedding_dim": dim,
        "ntotal": int(index.ntotal),
        "norm_min": float(norms.min()),
        "norm_max": float(norms.max()),
        "faiss_path": str(faiss_path.relative_to(PIPELINE).as_posix()),
        "id_map_path": str(id_map_path.relative_to(PIPELINE).as_posix()),
        "embeddings_path": str((index_dir / "embeddings.npy").relative_to(PIPELINE).as_posix()),
        "hf_home": str(HF_CACHE.relative_to(PIPELINE).as_posix()),
        "cache_on_e_drive": str(HF_CACHE).lower().startswith("e:"),
    }


def run_retrieval_tests(techniques: list[dict], index_meta: dict) -> dict:
    import faiss
    from sentence_transformers import SentenceTransformer

    os.environ["HF_HOME"] = str(HF_CACHE)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(HF_CACHE / "hub")

    index = faiss.read_index(str(PIPELINE / index_meta["faiss_path"]))
    id_map = json.loads((PIPELINE / index_meta["id_map_path"]).read_text(encoding="utf-8"))
    model = SentenceTransformer(MODEL_ID, cache_folder=str(HF_CACHE / "hub"))

    by_id = {t["technique_id"]: t for t in techniques}
    # Deterministic sample queries: use known technique encode texts + a few paraphrases
    sample_ids = [
        techniques[0]["technique_id"],
        techniques[len(techniques) // 3]["technique_id"],
        techniques[len(techniques) // 2]["technique_id"],
        techniques[(2 * len(techniques)) // 3]["technique_id"],
        techniques[-1]["technique_id"],
    ]
    paraphrases = [
        {
            "label": "paraphrase_credential_dump",
            "text": "Adversaries dump credentials from operating system memory or SAM database.",
        },
        {
            "label": "paraphrase_phishing",
            "text": "Adversaries send spearphishing emails with malicious attachments to gain access.",
        },
        {
            "label": "paraphrase_network_scan",
            "text": "Adversaries scan remote hosts and network services to discover systems.",
        },
    ]

    results = []
    for tid in sample_ids:
        q = by_id[tid]["encode_text"]
        qv = model.encode([q], convert_to_numpy=True, normalize_embeddings=True).astype(np.float32)
        scores, idxs = index.search(qv, TOP_K)
        hits = []
        for score, ix in zip(scores[0].tolist(), idxs[0].tolist()):
            hit_tid = id_map["index_to_technique_id"][str(ix)]
            hits.append(
                {
                    "rank": len(hits) + 1,
                    "index": int(ix),
                    "technique_id": hit_tid,
                    "name": by_id[hit_tid]["name"],
                    "score_ip": float(score),
                    "id_map_consistent": id_map["technique_id_to_index"][hit_tid] == ix,
                }
            )
        results.append(
            {
                "query_type": "self_encode_text",
                "query_technique_id": tid,
                "query_name": by_id[tid]["name"],
                "self_rank": next((h["rank"] for h in hits if h["technique_id"] == tid), None),
                "hits": hits,
            }
        )

    for p in paraphrases:
        qv = model.encode([p["text"]], convert_to_numpy=True, normalize_embeddings=True).astype(
            np.float32
        )
        scores, idxs = index.search(qv, TOP_K)
        hits = []
        for score, ix in zip(scores[0].tolist(), idxs[0].tolist()):
            hit_tid = id_map["index_to_technique_id"][str(ix)]
            hits.append(
                {
                    "rank": len(hits) + 1,
                    "index": int(ix),
                    "technique_id": hit_tid,
                    "name": by_id[hit_tid]["name"],
                    "score_ip": float(score),
                    "valid_parent_id": hit_tid in by_id and "." not in hit_tid,
                }
            )
        results.append({"query_type": "paraphrase", "label": p["label"], "text": p["text"], "hits": hits})

    out = {
        "top_k": TOP_K,
        "note": "Scores are Inner Product after L2 norm (cosine). For recall testing only, not mapping confidence.",
        "cases": results,
    }
    val_path = PHASE2 / "validation" / "retrieval_smoke.json"
    val_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def assert_cache_on_e() -> list[str]:
    problems = []
    if not str(HF_CACHE).lower().startswith("e:"):
        problems.append(f"HF_CACHE not on E: {HF_CACHE}")
    # Spot-check that hub files landed under project cache
    hub = HF_CACHE / "hub"
    if not hub.exists():
        problems.append(f"expected hub cache missing: {hub}")
    return problems


def main() -> int:
    print(f"PIPELINE={PIPELINE}")
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}

    raw_cti = PIPELINE / cfg.get("cti_raw", "resources/raw/cti/enterprise-attack.json")
    processed_cti = PIPELINE / cfg.get(
        "cti_processed", "resources/processed/techniques_parent.json"
    )
    index_dir = PIPELINE / cfg.get("index_dir", "resources/index")

    download_meta = []
    # 1) CTI
    download_meta.append(download(CTI_URL, raw_cti))
    cti = process_cti(raw_cti, processed_cti)

    parent_ids = {t["technique_id"] for t in cti["techniques"]}
    if len(parent_ids) != len(cti["techniques"]):
        raise RuntimeError("duplicate technique IDs in processed set")

    # 2) model + index
    index_meta = build_index(cti["techniques"], index_dir)
    cache_problems = assert_cache_on_e()
    if cache_problems:
        raise RuntimeError("HF cache location problems: " + "; ".join(cache_problems))

    # 4) retrieval smoke
    retrieval = run_retrieval_tests(cti["techniques"], index_meta)

    # file checksums for key artifacts
    artifacts = {}
    for p in [
        raw_cti,
        processed_cti,
        index_dir / "attack_bert_parent.faiss",
        index_dir / "id_map.json",
        index_dir / "embeddings.npy",
    ]:
        artifacts[str(p.relative_to(PIPELINE).as_posix())] = {
            "bytes": p.stat().st_size,
            "sha256": sha256_file(p),
        }

    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "pipeline_root": str(PIPELINE),
        "downloads": download_meta,
        "cti": {
            "parent_count": cti["count"],
            "source": cti["source"],
            "stats": cti["stats"],
        },
        "model_index": index_meta,
        "artifacts": artifacts,
        "retrieval_smoke_path": "resources/validation/retrieval_smoke.json",
        "dependencies": {
            "python": sys.version,
            "faiss": __import__("faiss").__version__,
            "sentence_transformers": __import__("sentence_transformers").__version__,
            "torch": __import__("torch").__version__,
            "numpy": np.__version__,
        },
        "constraints": {
            "no_llm_calls": True,
            "no_trace_mapping": True,
            "hf_cache": str(HF_CACHE),
        },
    }
    man_path = PHASE2 / "RESOURCE_MANIFEST.json"
    man_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] manifest -> {man_path}")
    # also dump summary for report writer
    (PHASE2 / "validation" / "phase2_summary.json").write_text(
        json.dumps(
            {
                "parent_count": cti["count"],
                "embedding_dim": index_meta["embedding_dim"],
                "ntotal": index_meta["ntotal"],
                "model_revision": index_meta["model_revision"],
                "retrieval_self_ranks": [
                    c.get("self_rank")
                    for c in retrieval["cases"]
                    if c.get("query_type") == "self_encode_text"
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        err_path = PHASE2 / "validation" / "phase2_error.txt"
        err_path.parent.mkdir(parents=True, exist_ok=True)
        err_path.write_text(f"{type(e).__name__}: {e}\n", encoding="utf-8")
        print(f"[FAIL] {type(e).__name__}: {e}", file=sys.stderr)
        raise
