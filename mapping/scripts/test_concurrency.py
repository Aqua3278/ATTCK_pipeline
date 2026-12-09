#!/usr/bin/env python3
"""Concurrency smoke test for the LLMClient counters/logs (no API calls).

Verifies that concurrent _bump() calls do not lose increments and that concurrent
_log() appends produce one well-formed JSON line per call.
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "candidates" / "scripts"))
sys.path.insert(0, str(ROOT / "mapping" / "scripts"))

from phase3_lib import LLMClient as CandLLMClient  # noqa: E402
from mapping_lib import LLMClient as JudgeLLMClient  # noqa: E402


def hammer(client, threads: int, per_thread: int, log_path: Path) -> tuple[int, int]:
    def work(tid: int) -> None:
        for i in range(per_thread):
            client._bump("calls")
            client._bump("prompt_tokens", 3)
            client._log({"ok": True, "tid": tid, "i": i})

    ts = [threading.Thread(target=work, args=(t,)) for t in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    for ln in lines:
        json.loads(ln)
    return client.stats["calls"], len(lines)


def main() -> int:
    env = {"LLM_BASE_URL": "https://api.deepseek.com", "LLM_API_KEY": "dummy", "LLM_MODEL": "deepseek-flash"}
    threads, per_thread = 8, 500
    expected = threads * per_thread
    ok = True

    with tempfile.TemporaryDirectory() as td:
        for name, cls in (("phase3", CandLLMClient), ("phase4", JudgeLLMClient)):
            log_path = Path(td) / f"{name}.jsonl"
            client = cls(env, log_path)
            calls, n_lines = hammer(client, threads, per_thread, log_path)
            good = calls == expected and n_lines == expected and client.stats["prompt_tokens"] == expected * 3
            ok = ok and good
            print(
                f"{name}: calls={calls}/{expected} lines={n_lines}/{expected} "
                f"prompt_tokens={client.stats['prompt_tokens']}/{expected * 3} -> {'PASS' if good else 'FAIL'}"
            )

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
