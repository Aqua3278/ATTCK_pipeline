# Decision-card schema

All decision cards use one shared schema. Fields may be empty arrays when there is no grounded content — do **not** invent rules to fill them.

Phase-4 statuses are binary: `retained` | `rejected` only. Do not instruct the model to emit `uncertain`.

## Required top-level shape

```text
technique_id, technique_name, card_tier="decision"
official_description, core_behavior, primary_objects
necessary_conditions, retention_conditions, supporting_evidence
exclusion_conditions, uncertain_conditions
confusable_techniques, positive_examples, negative_examples
source_basis, review_status, notes
```

`uncertain_conditions` is kept for schema compatibility but should remain **empty**. Former “ambiguous → uncertain” cases belong in `exclusion_conditions` as REJECT when the defining behavior cannot be established from the current step.

## Field roles

| Field | Meaning | Judge handling |
| --- | --- | --- |
| `necessary_conditions` | Must hold for the observed action to qualify under the definition | unmet / contradicted → `rejected` |
| `retention_conditions` | When mapping is appropriate | guide positive `retained`; failed/blocked attempts still count when defining behavior was attempted |
| `supporting_evidence` | Typical helpful cues (`evidence`/`why`/`source_nature`) | **not** a mandatory checklist |
| `exclusion_conditions` | Clearly out of scope, or defining behavior not established | → `rejected` |
| `uncertain_conditions` | **Deprecated (empty)** | do not use; never prefer a third status |

Each condition preferably includes `source_nature` and, when grounded in the official text, `source_quote` as an exact substring of `official_description`. Project-specific items may have an empty `source_quote`.

## Removed legacy fields

Do not use `decision_conditions` or `insufficient_evidence` in new/edited cards.
