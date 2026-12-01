# Decision-card schema

All decision cards use one shared schema. Fields may be empty arrays when there is no grounded content — do **not** invent rules to fill them.

## Required top-level shape

```text
technique_id, technique_name, card_tier="decision"
official_description, core_behavior, primary_objects
necessary_conditions, retention_conditions, supporting_evidence
exclusion_conditions, uncertain_conditions
confusable_techniques, positive_examples, negative_examples
source_basis, review_status, notes
```

## Field roles

| Field | Meaning | Judge handling |
| --- | --- | --- |
| `necessary_conditions` | Must hold to retain | unmet → do not retain |
| `retention_conditions` | When mapping is appropriate | guide positive retain; avoid over-rejection |
| `supporting_evidence` | Typical helpful cues (`evidence`/`why`/`source_nature`) | **not** a mandatory checklist |
| `exclusion_conditions` | Clearly out of scope | do not retain |
| `uncertain_conditions` | Evidence too weak | prefer `uncertain` |

Each condition preferably includes `source_nature` and, when grounded in the official text, `source_quote` as an exact substring of `official_description`. Project-specific items may have an empty `source_quote`.

## Removed legacy fields

Do not use `decision_conditions` or `insufficient_evidence` in new/edited cards.
