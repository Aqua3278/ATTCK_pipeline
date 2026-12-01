#!/usr/bin/env python3
"""LLM-assisted enrichment of technique_base cards (official-definition only).

Pipeline per card:
  official_description → LLM JSON → schema check → source_quote check → merge

Writes validated enrichment to staging first. Use --promote to merge into
knowledge/technique_base/*.json. Does not modify decision_cards or Phase 4.

Examples:
  python _enrich_technique_base_llm.py --ids T1005 --promote
  python _enrich_technique_base_llm.py --limit 5
  python _enrich_technique_base_llm.py --resume --promote
  python _enrich_technique_base_llm.py --ids T1005 --retry-failed --promote
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BASE_DIR = Path(__file__).resolve().parent
PROMPT_FILE = BASE_DIR / "_enrichment_prompt.txt"
STAGING_DIR = BASE_DIR / "_enrichment_staging"
RAW_DIR = STAGING_DIR / "raw_llm"
VALIDATED_DIR = STAGING_DIR / "validated"
REPORT_DIR = BASE_DIR / "_enrichment_reports"
PROGRESS_PATH = STAGING_DIR / "progress.jsonl"

SCRIPTS = ROOT / "mapping" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from mapping_lib import LLMClient, load_dotenv  # noqa: E402

TID_RE = re.compile(r"^T\d{4}$")
NEW_FIELDS = (
    "behavior_summary",
    "behavior_components",
    "definition_constraints",
    "generation_metadata",
)
FORBIDDEN_KEYS = {
    "necessary_conditions",
    "disqualifiers",
    "confusable_techniques",
    "attacker_vs_victim_scope",
    "execution_scope",
    "success_conditions",
}


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def load_system_prompt() -> str:
    return PROMPT_FILE.read_text(encoding="utf-8").strip()


def list_base_cards() -> list[Path]:
    return sorted(p for p in BASE_DIR.glob("T*.json") if TID_RE.match(p.stem))


def load_progress() -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not PROGRESS_PATH.is_file():
        return out
    for line in PROGRESS_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        tid = row.get("technique_id")
        if tid:
            out[str(tid)] = row
    return out


def append_progress(row: dict) -> None:
    PROGRESS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with PROGRESS_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def quote_in_description(desc: str, quote: str) -> bool:
    """Require exact contiguous substring match in official_description."""
    if not isinstance(quote, str) or not quote.strip():
        return False
    if quote in desc:
        return True
    # Allow only trivial whitespace normalization on both sides.
    norm_desc = re.sub(r"\s+", " ", desc)
    norm_quote = re.sub(r"\s+", " ", quote.strip())
    return bool(norm_quote) and norm_quote in norm_desc


def _as_evidence_list(items: Any) -> list[dict[str, str]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for it in items:
        if isinstance(it, dict):
            value = str(it.get("value") or "").strip()
            quote = str(it.get("source_quote") or "")
            if value:
                out.append({"value": value, "source_quote": quote})
        elif isinstance(it, str) and it.strip():
            # Reject bare strings: missing quote means drop.
            continue
    return out


def filter_evidence(items: list[dict[str, str]], desc: str) -> tuple[list[dict[str, str]], int]:
    kept: list[dict[str, str]] = []
    dropped = 0
    for it in items:
        if quote_in_description(desc, it.get("source_quote") or ""):
            kept.append({"value": it["value"], "source_quote": it["source_quote"]})
        else:
            dropped += 1
    return kept, dropped


def validate_and_normalize(parsed: dict, card: dict) -> tuple[dict | None, dict]:
    """Return enrichment payload or None; always return diagnostics."""
    diag: dict[str, Any] = {
        "ok": False,
        "schema_ok": False,
        "quotes_dropped": 0,
        "errors": [],
    }
    if not isinstance(parsed, dict):
        diag["errors"].append("parsed_not_object")
        return None, diag

    for bad in FORBIDDEN_KEYS:
        if bad in parsed:
            diag["errors"].append(f"forbidden_key:{bad}")
            return None, diag

    tid = str(parsed.get("technique_id") or "").strip().upper()
    if tid and tid != card["technique_id"]:
        diag["errors"].append(f"technique_id_mismatch:{tid}")
        # Still allow if only enrichment fields are usable; force card id later.

    desc = card.get("official_description") or ""
    summary = str(parsed.get("behavior_summary") or "").strip()
    summary_quote = str(parsed.get("behavior_summary_source_quote") or "")
    if summary and summary_quote and not quote_in_description(desc, summary_quote):
        diag["errors"].append("behavior_summary_source_quote_invalid")
        summary = ""  # drop summary rather than keep ungrounded text with bad quote
        diag["quotes_dropped"] += 1
    elif summary and not summary_quote:
        # Summary without quote: keep only if non-empty Chinese-ish content;
        # still prefer grounded. Mark as weak and keep (user asked Chinese summary).
        diag["warnings"] = diag.get("warnings", []) + ["summary_without_quote"]

    comps = parsed.get("behavior_components")
    if comps is None:
        comps = {}
    if not isinstance(comps, dict):
        diag["errors"].append("behavior_components_not_object")
        return None, diag

    actions_raw = _as_evidence_list(comps.get("actions"))
    objects_raw = _as_evidence_list(comps.get("objects"))
    purpose_raw = _as_evidence_list(comps.get("purpose"))
    constraints_raw = _as_evidence_list(parsed.get("definition_constraints"))

    actions, d1 = filter_evidence(actions_raw, desc)
    objects, d2 = filter_evidence(objects_raw, desc)
    purpose, d3 = filter_evidence(purpose_raw, desc)
    constraints, d4 = filter_evidence(constraints_raw, desc)
    diag["quotes_dropped"] += d1 + d2 + d3 + d4

    diag["schema_ok"] = True
    enrichment = {
        "behavior_summary": summary,
        "behavior_components": {
            "actions": actions,
            "objects": objects,
            "purpose": purpose,
        },
        "definition_constraints": constraints,
    }
    diag["ok"] = True
    diag["empty_fields"] = {
        "behavior_summary": not bool(summary),
        "actions": len(actions) == 0,
        "objects": len(objects) == 0,
        "purpose": len(purpose) == 0,
        "definition_constraints": len(constraints) == 0,
    }
    return enrichment, diag


def merge_card(card: dict, enrichment: dict, *, model: str) -> dict:
    out = dict(card)
    out["behavior_summary"] = enrichment["behavior_summary"]
    out["behavior_components"] = enrichment["behavior_components"]
    out["definition_constraints"] = enrichment["definition_constraints"]
    out["generation_metadata"] = {
        "method": "llm_assisted",
        "model": model,
        "source": "MITRE ATT&CK official description",
        "enriched_at_utc": datetime.now(timezone.utc).isoformat(),
        "builder": "_enrich_technique_base_llm.py",
    }
    # Preserve legacy evidence fields untouched.
    return out


def build_user_payload(card: dict) -> str:
    return json.dumps(
        {
            "technique_id": card["technique_id"],
            "technique_name": card.get("technique_name"),
            "official_description": card.get("official_description") or "",
            "instructions": [
                "Extract only from official_description.",
                "source_quote must be an exact substring of official_description.",
                "Prefer empty arrays over invented content.",
            ],
        },
        ensure_ascii=False,
    )


def promote_card(validated_path: Path) -> None:
    card = json.loads(validated_path.read_text(encoding="utf-8"))
    tid = card["technique_id"]
    dest = BASE_DIR / f"{tid}.json"
    dest.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def field_fill_stats(cards: list[dict]) -> dict[str, Any]:
    n = len(cards) or 1
    counts = {
        "behavior_summary": 0,
        "actions": 0,
        "objects": 0,
        "purpose": 0,
        "definition_constraints": 0,
    }
    empty_any = 0
    for c in cards:
        comps = c.get("behavior_components") or {}
        flags = {
            "behavior_summary": bool(str(c.get("behavior_summary") or "").strip()),
            "actions": bool(comps.get("actions")),
            "objects": bool(comps.get("objects")),
            "purpose": bool(comps.get("purpose")),
            "definition_constraints": bool(c.get("definition_constraints")),
        }
        for k, v in flags.items():
            if v:
                counts[k] += 1
        if not all(flags.values()):
            empty_any += 1
    return {
        "cards": len(cards),
        "cards_with_any_empty_field": empty_any,
        "fill_rate": {k: round(v / n, 4) for k, v in counts.items()},
        "fill_counts": counts,
    }


def write_report(
    *,
    report_path: Path,
    selected: list[str],
    results: list[dict],
    validated_cards: list[dict],
    sample_ids: list[str],
    model: str,
) -> dict:
    ok = [r for r in results if r.get("status") == "success"]
    fail = [r for r in results if r.get("status") != "success"]
    quote_pass = [r for r in ok if r.get("quotes_dropped", 0) == 0]
    schema_pass = [r for r in results if r.get("schema_ok")]

    # Field delta vs original keys
    sample_compare = []
    for tid in sample_ids:
        vp = VALIDATED_DIR / f"{tid}.json"
        op = BASE_DIR / f"{tid}.json"
        if not vp.is_file():
            continue
        new_c = json.loads(vp.read_text(encoding="utf-8"))
        old_c = json.loads(op.read_text(encoding="utf-8")) if op.is_file() else {}
        added = [k for k in NEW_FIELDS if k in new_c]
        preserved = [
            k
            for k in (
                "supporting_evidence",
                "insufficient_evidence",
                "decision_conditions",
                "source_basis",
                "review_status",
                "core_behavior",
                "official_description",
            )
            if old_c.get(k) == new_c.get(k)
        ]
        sample_compare.append(
            {
                "technique_id": tid,
                "added_fields": added,
                "legacy_fields_unchanged": preserved,
                "behavior_summary": new_c.get("behavior_summary"),
                "actions": [x.get("value") for x in (new_c.get("behavior_components") or {}).get("actions") or []],
                "objects": [x.get("value") for x in (new_c.get("behavior_components") or {}).get("objects") or []],
                "purpose": [x.get("value") for x in (new_c.get("behavior_components") or {}).get("purpose") or []],
                "definition_constraints": [
                    x.get("value") for x in new_c.get("definition_constraints") or []
                ],
            }
        )

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "selected_count": len(selected),
        "processed": len(results),
        "success_count": len(ok),
        "failure_count": len(fail),
        "schema_ok_count": len(schema_pass),
        "quote_check_zero_drop_count": len(quote_pass),
        "quote_drops_total": sum(int(r.get("quotes_dropped") or 0) for r in results),
        "fill_stats": field_fill_stats(validated_cards),
        "failures": fail,
        "sample_review_ids": sample_ids,
        "sample_compare": sample_compare,
        "notes": [
            "Validated cards live under _enrichment_staging/validated/ until --promote.",
            "Legacy supporting_evidence / insufficient_evidence / decision_conditions preserved.",
            "Phase 4 judge fields were not updated in this run.",
        ],
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md_path = report_path.with_suffix(".md")
    lines = [
        f"# technique_base enrichment report ({report['created_at_utc']})",
        "",
        f"- model: `{model}`",
        f"- selected: {report['selected_count']}",
        f"- success: {report['success_count']}",
        f"- failure: {report['failure_count']}",
        f"- schema_ok: {report['schema_ok_count']}",
        f"- quote_check zero-drop successes: {report['quote_check_zero_drop_count']}",
        f"- quotes dropped (items): {report['quote_drops_total']}",
        f"- cards with any empty new field: {report['fill_stats']['cards_with_any_empty_field']}",
        "",
        "## Fill rates",
        "",
    ]
    for k, v in report["fill_stats"]["fill_rate"].items():
        lines.append(f"- {k}: {v:.1%} ({report['fill_stats']['fill_counts'][k]})")
    lines += ["", "## Sample cards", ""]
    for s in sample_compare:
        lines.append(f"### {s['technique_id']}")
        lines.append(f"- summary: {s['behavior_summary']}")
        lines.append(f"- actions: {s['actions']}")
        lines.append(f"- objects: {s['objects']}")
        lines.append(f"- purpose: {s['purpose']}")
        lines.append(f"- constraints: {s['definition_constraints']}")
        lines.append("")
    if fail:
        lines += ["## Failures", ""]
        for f in fail:
            lines.append(f"- {f.get('technique_id')}: {f.get('error')}")
        lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return report


def process_one(
    card_path: Path,
    *,
    llm: LLMClient,
    system: str,
    promote: bool,
) -> dict:
    card = json.loads(card_path.read_text(encoding="utf-8"))
    tid = card["technique_id"]
    t0 = time.time()
    try:
        parsed, meta = llm.chat_json(system, build_user_payload(card))
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        (RAW_DIR / f"{tid}.json").write_text(
            json.dumps({"llm": parsed, "meta": meta}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        enrichment, diag = validate_and_normalize(parsed, card)
        if not enrichment or not diag.get("ok"):
            row = {
                "technique_id": tid,
                "status": "failed",
                "schema_ok": bool(diag.get("schema_ok")),
                "error": ";".join(diag.get("errors") or ["validation_failed"]),
                "quotes_dropped": diag.get("quotes_dropped", 0),
                "elapsed_s": round(time.time() - t0, 3),
            }
            append_progress(row)
            return row

        merged = merge_card(card, enrichment, model=llm.model)
        VALIDATED_DIR.mkdir(parents=True, exist_ok=True)
        out_path = VALIDATED_DIR / f"{tid}.json"
        out_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if promote:
            promote_card(out_path)
        row = {
            "technique_id": tid,
            "status": "success",
            "schema_ok": True,
            "quotes_dropped": diag.get("quotes_dropped", 0),
            "empty_fields": diag.get("empty_fields"),
            "warnings": diag.get("warnings") or [],
            "promoted": bool(promote),
            "elapsed_s": round(time.time() - t0, 3),
        }
        append_progress(row)
        return row
    except Exception as e:
        row = {
            "technique_id": tid,
            "status": "failed",
            "schema_ok": False,
            "error": str(e)[:500],
            "elapsed_s": round(time.time() - t0, 3),
        }
        append_progress(row)
        return row


def main() -> int:
    ap = argparse.ArgumentParser(description="Enrich technique_base via LLM with quote checks")
    ap.add_argument("--ids", nargs="*", help="Specific technique IDs")
    ap.add_argument("--limit", type=int, default=0, help="Process at most N cards")
    ap.add_argument("--resume", action="store_true", help="Skip IDs already successful in progress")
    ap.add_argument("--retry-failed", action="store_true", help="Only retry failed IDs from progress")
    ap.add_argument("--promote", action="store_true", help="Write validated cards into technique_base/")
    ap.add_argument("--promote-only", action="store_true", help="Promote existing validated cards; no LLM")
    ap.add_argument("--sample", type=int, default=20, help="Sample size for report")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    all_paths = list_base_cards()
    by_id = {p.stem: p for p in all_paths}
    if args.ids:
        selected_ids = [i.upper() for i in args.ids]
    else:
        selected_ids = [p.stem for p in all_paths]

    progress = load_progress()
    if args.retry_failed:
        selected_ids = [
            tid
            for tid, row in progress.items()
            if row.get("status") != "success" and tid in by_id
        ]
    elif args.resume:
        selected_ids = [
            tid for tid in selected_ids if progress.get(tid, {}).get("status") != "success"
        ]

    if args.limit and args.limit > 0:
        selected_ids = selected_ids[: args.limit]

    if args.promote_only:
        promoted = 0
        for tid in selected_ids or [p.stem for p in VALIDATED_DIR.glob("T*.json")]:
            vp = VALIDATED_DIR / f"{tid}.json"
            if vp.is_file():
                promote_card(vp)
                promoted += 1
        print(f"[promote-only] promoted={promoted}")
        return 0

    env = load_dotenv(ROOT / ".env")
    system = load_system_prompt()
    log_path = REPORT_DIR / f"llm_{utc_stamp()}.jsonl"
    llm = LLMClient(env, log_path)

    results: list[dict] = []
    validated_cards: list[dict] = []
    print(f"[enrich] model={llm.model} n={len(selected_ids)} promote={args.promote}")
    for i, tid in enumerate(selected_ids, 1):
        path = by_id.get(tid)
        if not path:
            row = {"technique_id": tid, "status": "failed", "error": "card_missing"}
            results.append(row)
            append_progress(row)
            continue
        print(f"[{i}/{len(selected_ids)}] {tid} ...", flush=True)
        row = process_one(path, llm=llm, system=system, promote=args.promote)
        results.append(row)
        print(
            f"  -> {row.get('status')} quotes_dropped={row.get('quotes_dropped')} "
            f"err={row.get('error')}",
            flush=True,
        )
        vp = VALIDATED_DIR / f"{tid}.json"
        if vp.is_file():
            validated_cards.append(json.loads(vp.read_text(encoding="utf-8")))

    # Include previously validated for fill stats when resume subset
    if not validated_cards:
        validated_cards = [
            json.loads(p.read_text(encoding="utf-8")) for p in sorted(VALIDATED_DIR.glob("T*.json"))
        ]

    pool = [c["technique_id"] for c in validated_cards]
    rng = random.Random(args.seed)
    sample_ids = pool[:]
    if len(sample_ids) > args.sample:
        sample_ids = rng.sample(sample_ids, args.sample)
    sample_ids = sorted(sample_ids)
    # Always include T1005 when present
    if "T1005" in pool and "T1005" not in sample_ids:
        sample_ids = sorted(set(sample_ids[:-1] + ["T1005"])) if len(sample_ids) >= args.sample else sorted(set(sample_ids + ["T1005"]))

    report_path = REPORT_DIR / f"enrichment_report_{utc_stamp()}.json"
    report = write_report(
        report_path=report_path,
        selected=selected_ids,
        results=results,
        validated_cards=validated_cards,
        sample_ids=sample_ids,
        model=llm.model,
    )
    print(
        f"[enrich] done success={report['success_count']} fail={report['failure_count']} "
        f"report={report_path}"
    )
    return 0 if report["failure_count"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
