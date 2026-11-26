# Resources

This directory contains the MITRE ATT&CK data used by the formal mapping
pipeline and the model assets retained for historical ablation replay.

| Path | Purpose |
|---|---|
| `raw/cti/enterprise-attack.json` | Source ATT&CK STIX bundle |
| `processed/techniques_parent.json` | Parent-only ATT&CK catalog |
| `processed/deprecated_parent_techniques.json` | Deprecated catalog entries |
| `index/` | ATTACK-BERT/FAISS assets for historical experiments |
| `hf_cache/` | Local ATTACK-BERT model cache |
| `scripts/` | Resource preparation and validation tools |
| `RESOURCE_MANIFEST.json` | Resource fingerprints and provenance |

The formal Phase 3 runner uses only the raw and processed ATT&CK catalog. The
FAISS index and model cache are not loaded by the formal LLM-only method, but
remain available so that the completed ablation results can be audited or
reproduced.
