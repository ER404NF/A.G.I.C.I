# Runbook: an answer used something not known at the time under study

In point-in-time mode (a question with `as_of`, or a replay conversation) every tool applies the limit
itself and the verifier rejects a cited source that was first observed after it. A leak means one of those
failed. Start from `point-in-time-leak-investigation.md` for the data layer, then:

1. Find the run: `ai_runs.as_of` is the constraint; `ai_evidence` rows have `first_observed_at` and
   `published_at` next to it. Any row with `first_observed_at > as_of` is the leak.
2. Which tool: `ai_evidence.tool_name`. Each time-aware tool has an integration test that shows a later
   revision, correction, filing or drawing edit is invisible earlier
   (`tests/integration/test_assistant_*_postgres.py`). Reproduce with the same data.
3. Known sources of risk, all handled but worth re-reading: the store keeps only the latest revision of a
   bar or a drawing, so a revised bar is withheld in a replay and counted; a drawing changed after the
   moment is withheld; filings count from the later of acceptance and first sight.
4. Model knowledge is not data: a model may know later events. The prompt forbids using them and the
   verifier checks citations, but a sentence with no number and no citation is not caught
   deterministically (a recorded limit, ADR-0058).
