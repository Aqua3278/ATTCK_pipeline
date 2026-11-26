# ATT&CK Trace Mapping Pipeline

An end-to-end pipeline for converting penetration-testing agent traces into
evidence-backed MITRE ATT&CK Enterprise parent-technique mappings.

## Pipeline

```text
raw agent logs
    -> trace/       normalized traces
    -> candidates/  LLM-only candidate discovery
    -> mapping/     evidence-based technique verification
    -> analysis/    statistics, figures, and reports
```

The formal Phase 3 policy is `llm_only`, configured in `config/paths.yaml`.
The formal runner does not load ATTACK-BERT or FAISS. Historical vector
ablations remain isolated under `experiments/` and do not affect formal output.

## Layout

| Directory | Role |
|---|---|
| `trace/` | Trace adapters, schema, tests, and normalized inputs |
| `resources/` | ATT&CK source data and derived parent-technique catalog |
| `candidates/` | Formal Phase 3 candidate discovery |
| `mapping/` | Formal Phase 4 evidence verification |
| `analysis/` | Read-only result analysis |
| `experiments/` | Reproducible ablation runs and archived comparisons |
| `checks/` | Manual review material |

## Formal run

```text
cd ATTCK_pipeline/trace
python run_poc.py

cd ../candidates
python scripts/run_phase3.py --smoke
python scripts/run_phase3.py --full

cd ../mapping
python scripts/run_mapping.py --smoke
python scripts/run_mapping.py --full

cd ../analysis
python scripts/build_analysis.py
```

The LLM endpoint and key are read from `.env`. The offline Phase 3 contract
check is:

```text
python candidates/scripts/validate_formal_llm_only.py
```

## Reproducibility

Each stage records its input paths, model configuration, prompt fingerprints,
and summary statistics. Generated logs and checkpoints are operational files;
the JSON results and reports are the durable research artifacts.
