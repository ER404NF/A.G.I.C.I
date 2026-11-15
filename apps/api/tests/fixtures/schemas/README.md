# Third-party JSON schemas used by contract tests

Saved copies, so the checks run offline. Refresh by downloading again and re-running the contract tests.

| File | Source | Fetched | Used by |
|---|---|---|---|
| `compose-spec.json` | https://raw.githubusercontent.com/compose-spec/compose-spec/main/schema/compose-spec.json (Compose Specification, Apache-2.0) | 2026-11-03 | `tests/contract/test_config_file_schemas.py` |
| `github-workflow.json` | https://raw.githubusercontent.com/SchemaStore/schemastore/master/src/schemas/json/github-workflow.json (SchemaStore, Apache-2.0) | 2026-11-03 | `tests/contract/test_config_file_schemas.py` |

Both schemas accept some unknown keys, so passing them is a structure check, not a typo check; the
contract tests around them cover the keys that matter.
