# ATT&CK Knowledge Base (mapping aids)

```text
knowledge/
├── general_rules/       # shared Phase-4 mapping principles
├── technique_base/      # one deterministic base card per parent technique
└── decision_cards/      # special overlays for boundary-prone techniques
```

- **Official Description** remains authoritative.
- **technique_base**: deterministic core clause + generic evidence hygiene, plus optional LLM-assisted
  `behavior_summary` / `behavior_components` / `definition_constraints` grounded by validated
  `source_quote` snippets (`_enrich_technique_base_llm.py`). Phase 4 receives only
  `behavior_summary` + component **values** (no `source_quote`); `definition_constraints`
  are **not** passed to the judge and must not be treated as hard necessary conditions.
- **decision_cards**: human/LLM-assisted boundary cards (iterative; T1059/T1083/T1016 use retain/exclude/uncertain taxonomy).
- Detection is intentionally **not** required.

Rebuild / enrich base cards:

```text
cd ATTCK_pipeline/knowledge/technique_base
python _build_technique_base.py          # deterministic scaffold only
python _enrich_technique_base_llm.py --resume --promote
```

## Evidence taxonomy (decision cards)

Write and judge these types separately; do not collapse them:

| Type | Field | Meaning | Model handling |
| --- | --- | --- | --- |
| 必要条件 | `necessary_conditions` | Must hold per technique definition / attribution | Unmet → do not retain |
| 保留条件 | `retention_conditions` | When mapping this technique is appropriate | Guides positive retain |
| 支持证据 | `supporting_evidence` | Typical behaviors/results that help | Combine with definition; **not** a mandatory checklist |
| 排除条件 | `exclusion_conditions` | Clearly out of scope | Do not retain |
| 不确定情况 | `uncertain_conditions` | Evidence too weak to decide | Prefer `uncertain` |

Legacy fields `decision_conditions` / `insufficient_evidence` have been removed from decision cards; use the taxonomy above only.

## Shared principle: actor / location / object

`general_rules` requires distinguishing who acts, where execution happens, and what object is acted on. Agent-local Bash/Python, `ls`/`find`, or `ip addr`/`ip route` alone must not be mapped as target-environment T1059 / T1083 / T1016.

A/B/C experiment:

```text
cd ATTCK_pipeline/mapping/scripts
python run_kb_abc_experiment.py --variants B,C
```
