# Runbook: the assistant got worse after a model or prompt change

There is no automatic evaluation yet (the frozen corpus of M10.59-M10.64 is not built), so a regression is
found by people or by the deterministic checks below.

## 1. Find what changed

Every run records `provider`, `model`, `prompt_version` and the tool registry's version and fingerprint
(`ai_runs`). Compare a good run and a bad one: a different `model` is a model change, a different
`prompt_version` is a prompt change (`assistant/prompts.py`; any wording change bumps the version), a
different fingerprint is a tool change.

## 2. Check the deterministic parts first

* The suite: `uv run pytest -q -p no:cacheprovider tests/unit/assistant` and the
  `tests/integration/test_assistant_*` and `test_ai_*` files.
  Citations, the verifier, point-in-time rules and the tool boundary do not depend on the model; if they
  fail, it is our code.
* If they pass, the model is the variable: look at `regenerations` and `insufficient_evidence` in
  recent runs. A rise in regenerations means the model stopped citing; a rise in insufficient evidence
  means it stopped using tools.

## 3. Go back

Set `AI_MODEL` / `AI_MODEL_FAST` back to the previous identifier, or restore the previous prompt text and
version. Prompt text lives in code and in git; there is no hidden prompt store.

## 4. Before trying again

Run the capability probe for the new model, and read a few real answers against their citations. Do not
fine-tune or add retrieval to compensate for a model that cannot cite; that was ruled out until an
evaluation exists (M10.127).
