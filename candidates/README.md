# Candidate Discovery

Phase 3 builds an English behavior description for each usable trace step and
asks an LLM to select candidate MITRE ATT&CK Enterprise parent techniques.

## Formal policy

The formal pipeline is LLM-only:

- the complete parent catalog is scanned in batches;
- each parent technique appears once per sufficient step;
- `merged_candidates.json` is the Phase 4 input;
- no FAISS index or ATT&CK-BERT model is loaded;
- an LLM failure is recorded and is not replaced by vector retrieval.

The candidate source in formal output is therefore always `llm`.

## Run

```text
cd ATTCK_pipeline/candidates
python scripts/run_phase3.py --smoke
python scripts/run_phase3.py --full
```

The runner reads `config/paths.yaml` and writes the current Phase 3 outputs in
this directory. The full run produces:

| File | Purpose |
|---|---|
| `behavior_descriptions.json` | Normalized behavior records |
| `llm_candidates.json` | LLM candidate lists |
| `merged_candidates.json` | Candidate records consumed by Phase 4 |
| `outputs/summary_stats.json` | Run statistics |

Offline contract checks do not call the API:

```text
python scripts/validate_formal_llm_only.py
```

Historical vector-based ablations remain under `experiments/` for provenance
only. They are not part of the formal Phase 3 path.
