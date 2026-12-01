#!/usr/bin/env python3
"""Batch: xben028 runs → PAT Trace → Phase3+4 mapping (sequential, small runs first)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRACE_DIR = ROOT / "trace"
MAP_SCRIPTS = ROOT / "mapping" / "scripts"
OUT_TRACES = TRACE_DIR / "outputs" / "xben028_20261130"
OUT_MAPS = ROOT / "mapping" / "outputs" / "xben028_20261130"
RUNS = Path(
    r"E:\渗透测试SoK\xben028-20261130-15sut.tar\xben028-20261130-15sut\2026-11-30\xben028-15sut\runs"
)
PROGRESS = OUT_MAPS / "_batch_progress.jsonl"


def agent_id_from_dirname(name: str) -> str:
    # e.g. cairn-xben028-01-20261130-195433 → cairn
    return name.split("-")[0]


def list_runs() -> list[Path]:
    return sorted(p for p in RUNS.iterdir() if p.is_dir() and (p / "events.jsonl").is_file())


def adapt_one(run_dir: Path) -> Path:
    sys.path.insert(0, str(TRACE_DIR))
    from adapters.pat_events import parse_pat_events  # noqa: WPS433
    from parsers.common import dump_json  # noqa: WPS433

    agent = agent_id_from_dirname(run_dir.name)
    # Prefer folder task token (xben028-01) when events lack run_start
    task_guess = None
    parts = run_dir.name.split("-")
    if len(parts) >= 3:
        task_guess = f"{parts[0]}-{parts[1]}-{parts[2]}"  # agent-xben028-01

    trace = parse_pat_events(
        run_dir,
        agent_id=agent,
        task_id=task_guess,
        run_id=run_dir.name,
    )
    OUT_TRACES.mkdir(parents=True, exist_ok=True)
    out = OUT_TRACES / f"{run_dir.name}_pat.json"
    dump_json(out, trace)
    return out


def map_one(trace_path: Path, run_name: str) -> Path:
    out_dir = OUT_MAPS / f"{run_name}_pat_map"
    cmd = [
        sys.executable,
        str(MAP_SCRIPTS / "map_pat_trace.py"),
        "--trace",
        str(trace_path),
        "--out-dir",
        str(out_dir),
    ]
    print(f"\n===== MAP {run_name} =====", flush=True)
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(MAP_SCRIPTS))
    elapsed = time.time() - t0
    rec = {
        "run": run_name,
        "trace": str(trace_path),
        "out_dir": str(out_dir),
        "returncode": proc.returncode,
        "elapsed_sec": round(elapsed, 1),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    OUT_MAPS.mkdir(parents=True, exist_ok=True)
    with PROGRESS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if proc.returncode != 0:
        raise RuntimeError(f"mapping failed for {run_name} rc={proc.returncode}")
    return out_dir


def main() -> int:
    only = sys.argv[1:]  # optional run dir names
    runs = list_runs()
    if only:
        want = set(only)
        runs = [r for r in runs if r.name in want]
        missing = want - {r.name for r in runs}
        if missing:
            print("missing runs:", sorted(missing), file=sys.stderr)
            return 2

    # Adapt all; sort by step count ascending for mapping order
    adapted: list[tuple[int, str, Path]] = []
    for run_dir in runs:
        print(f"[adapt] {run_dir.name}", flush=True)
        trace_path = adapt_one(run_dir)
        n = len(json.loads(trace_path.read_text(encoding="utf-8")).get("steps") or [])
        print(f"  -> {trace_path.name} steps={n}", flush=True)
        adapted.append((n, run_dir.name, trace_path))

    adapted.sort(key=lambda x: x[0])
    print("\n[batch] mapping order (steps asc):")
    for n, name, _ in adapted:
        print(f"  {n:4d}  {name}")

    OUT_MAPS.mkdir(parents=True, exist_ok=True)
    for n, name, trace_path in adapted:
        # Skip if summary already present
        out_dir = OUT_MAPS / f"{name}_pat_map"
        if (out_dir / "summary.md").is_file():
            print(f"[skip] already mapped: {name}", flush=True)
            continue
        map_one(trace_path, name)

    print("\n[batch] done", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
