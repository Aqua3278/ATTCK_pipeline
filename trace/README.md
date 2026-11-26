# Trace Normalization

This stage converts the four penetration-testing agent log formats into a
shared Trace JSON schema.

## Entry points

- `run_poc.py` parses the formal four-run corpus into `outputs/`.
- `build_subset_xbow020_4agents.py` builds the isolated XBEN-020 subset used
  by the candidate ablation.

## Layout

| Path | Purpose |
|---|---|
| `adapters/` | Agent-specific parsers |
| `adapters/pat_events.py` | Colleague harness: `pentest-agent-trace` `events.jsonl` → Trace 0.1 |
| `run_pat_events.py` | CLI for the PAT structured-run adapter |
| `parsers/common.py` | Shared status and serialization rules |
| `schema/trace_schema.json` | Trace schema version 0.1 |
| `outputs/` | Formal Trace inputs |
| `subsets/` | Experiment-only Trace subsets |
| `tests/` | Adapter tests |

Raw logs under the repository's `预实验日志/` directory are read-only inputs.
Formal Phase 3 reads `outputs/`; the XBEN-020 ablation reads its subset.

### PAT structured runs (colleague package)

```bash
cd ATTCK_pipeline/trace
python run_pat_events.py --run-dir ../../demo-cairn-xben045-1119-2207\(1\).tar/demo-cairn-xben045-1119-2207\(1\)
# or: python run_pat_events.py --events /path/to/events.jsonl --out outputs/cairn_xben045_pat.json
```

Selection rule: only `tool_call` events with non-empty `payload.arguments`
(model-declared). Host noise with only `executed_argv` is skipped.
`returned_to_model` becomes `raw_output`.
