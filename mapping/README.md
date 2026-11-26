# Evidence Mapping

Phase 4 verifies Phase 3 candidates against the command, parameters, and
output recorded in the current trace step. Each candidate receives one of
`retained`, `uncertain`, or `rejected`.

## Run

```text
cd ATTCK_pipeline/mapping
python scripts/run_mapping.py --smoke
python scripts/run_mapping.py --full
```

| Path | Purpose |
|---|---|
| `scripts/run_mapping.py` | Formal Phase 4 runner |
| `scripts/mapping_lib.py` | Input loading, prompting, and normalization |
| `scripts/judgment_rules.py` | Evidence and consistency rules |
| `prompts/technique_verify_v2.txt` | Verification system prompt |
| `mapping_results.json` | Candidate-level judgments |
| `step_mapping_summary.json` | Step-level summary |

The ablation runners reuse the verifier but write to isolated experiment
directories; they do not overwrite these formal outputs.
