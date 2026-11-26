# Analysis

Phase 5 reads the Phase 3 and Phase 4 JSON outputs and produces statistics,
figures, validation data, and a Markdown report. It does not call an LLM or
modify earlier stages.

## Run

```text
cd ATTCK_pipeline/analysis
python scripts/build_analysis.py
```

Outputs are written to `data/`, `figures/`, `validation/`, and `report/`.
The analysis must be regenerated after a new formal LLM-only Phase 3/4 run;
the checked-in outputs may reflect an earlier run.

Candidate-path ablation analysis is separate and lives under
`experiments/scripts/`.
