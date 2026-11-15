# Runbook: answers are being withheld ("AI_ANSWER_UNVERIFIED")

**What the user sees:** the fixed statement "I don't have enough verified project data to answer that."
with an offer to look something up, and a warning. The drafted answer is never shown.

## Why it happens

The verifier (`assistant/verifier.py`) rejects an answer that cites an id it was never given, cites a
source that was not known at the time under study, or has a sentence with a number that neither cites a
source nor says `[general]`. The model gets one stricter retry with the exact reasons; if that fails
too, the fixed statement is shown. The rejected drafts are kept on the run's record in memory only.

## Steps

1. How often: `ai_runs` rows with `insufficient_evidence = true` and `regenerations >= 1`.
2. Why: reproduce with the same question against the scripted provider, or read the log. Typical causes:
   the model does arithmetic in prose (a derived figure with no source), uses a number from an earlier
   answer (earlier answers are context, not evidence; prompt v4 says so), or cites an id that the
   context budget withdrew (`results_omitted > 0`: ask a narrower question).
3. The fix is the prompt, the tool output (is the figure in a citable object?) or the question, never a
   looser verifier. A number-free claim, or a real source cited for something it does not say, is a known
   limit of a deterministic check and is listed in ADR-0058.
