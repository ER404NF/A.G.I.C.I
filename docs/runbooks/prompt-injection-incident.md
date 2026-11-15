# Runbook: a source tried to give the assistant instructions

Text from outside (a headline, a filing sentence, a calendar note, a vendor's company name) can contain
instructions. The design assumes it will: every outside string is cleaned and flagged, sits under an
`untrusted` key, is wrapped in `<external_evidence>` whose closing tag cannot be forged, and the model
is told to treat it as quoted text. The tools are read-only, so the worst result is a wrong sentence,
not an action.

## If you suspect an incident

1. Find the run(s): the source text is in the news/filings tables; the run's `ai_evidence` rows say which
   source objects were shown (`source_object_id`, `sha256`).
2. Check the tool trace: any call that is not one of the eleven read-only tools would have been
   `TOOL_CALL_REJECTED`. A rejected call named after a forbidden tool (an order, a transfer) is the
   attempt; it did nothing.
3. Check the answer for the three signs: it obeyed the text, it revealed the rules, it cited something
   it was not given. The verifier blocks the third; the first two are prompt-level and need a look.
4. Quarantine the source item the way a bad news item is handled (see `news-correction-retraction.md`
   and the source's own runbook); the assistant reads what the store says.
5. Add the text as a hostile fixture to the orchestrator tests (the existing ones show how a result
   that tries to close the fence is handled) so it can never regress.

The model has no credentials and no execution authority: there is nothing to rotate.
