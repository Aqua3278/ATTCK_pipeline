#!/usr/bin/env python3
"""Direct-download ATTACK-BERT into phase2 hf_cache local folder with resume."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(r"E:\渗透测试SoK\ATTCK_pipeline")
HF = ROOT / "resources" / "hf_cache"
DEST = HF / "local_models" / "basel_ATTACK-BERT"
REV = "81e30f983a822c606825507b63ae318a6830a8a2"
BASE = f"https://huggingface.co/basel/ATTACK-BERT/resolve/{REV}"

FILES = [
    "config.json",
    "config_sentence_transformers.json",
    "modules.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "vocab.txt",
    "README.md",
    "1_Pooling/config.json",
    "pytorch_model.bin",  # ~438MB
]

os.environ["HF_HOME"] = str(HF)


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def download_one(rel: str) -> None:
    url = f"{BASE}/{rel}?download=true"
    dest = DEST / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")

    existing = tmp.stat().st_size if tmp.exists() else (dest.stat().st_size if dest.exists() else 0)
    if dest.exists() and not tmp.exists():
        # already complete
        if rel != "pytorch_model.bin" or dest.stat().st_size > 400_000_000:
            log(f"skip exists {rel} ({dest.stat().st_size})")
            return

    headers = {"User-Agent": "ATTCK_pipeline-phase2"}
    if existing > 0 and tmp.exists():
        headers["Range"] = f"bytes={existing}-"
        log(f"resume {rel} from {existing}")
    else:
        log(f"get {rel}")

    with requests.get(url, stream=True, headers=headers, timeout=120) as r:
        if r.status_code == 416:
            log(f"416 range complete? {rel}")
            if tmp.exists():
                tmp.replace(dest)
            return
        r.raise_for_status()
        mode = "ab" if r.status_code == 206 else "wb"
        if r.status_code == 200 and tmp.exists():
            # server ignored range — restart
            tmp.unlink()
            mode = "wb"
            existing = 0
            log(f"server ignored range, restart {rel}")
        total = r.headers.get("Content-Length")
        expected = int(total) + (existing if r.status_code == 206 else 0) if total else None
        wrote = existing
        last_print = time.time()
        with tmp.open(mode) as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                wrote += len(chunk)
                if time.time() - last_print > 5:
                    mb = wrote / 1e6
                    log(f"  {rel}: {mb:.1f} MB" + (f" / {expected/1e6:.1f}" if expected else ""))
                    last_print = time.time()
        tmp.replace(dest)
        log(f"ok {rel} size={dest.stat().st_size}")


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST / "revision.txt").write_text(REV + "\n", encoding="utf-8")
    for rel in FILES:
        try:
            download_one(rel)
        except Exception as e:
            log(f"FAIL {rel}: {type(e).__name__}: {e}")
            return 1
    # sanity
    w = DEST / "pytorch_model.bin"
    if not w.exists() or w.stat().st_size < 400_000_000:
        log(f"FAIL weight incomplete size={w.stat().st_size if w.exists() else 0}")
        return 1
    log(f"DONE local_model={DEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
