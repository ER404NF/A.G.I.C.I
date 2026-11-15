# Runbook: "the assistant kept asking for tools"

**What the user sees:** a warning "AI_TOOL_LOOP" followed by an answer from what was gathered, or the
failure `AI_TOOL_LOOP` ("The assistant kept asking for tools and gave no answer.").

## What the bounds are

At most 8 rounds, 20 calls and 2 identical calls (same tool, same arguments, however spaced) per turn
(`assistant/tools/loop_guard.py`). Over a bound the model is told no more tools exist and must answer
from the evidence it has; if it still only asks for tools, the turn fails. This is working as designed.

## If it happens often

1. Read the tool trace of a few runs: `ai_tool_calls` lists the calls in order with their argument hash,
   ok/reason and evidence ids. Repeated identical hashes mean the model is re-asking for something it
   already has: usually a result that was too large and was left out by the context budget
   (`results_omitted` on the run). Narrower tool arguments (a shorter range, fewer items) fix it.
2. A tool that always fails (`ok = false`, the same `reason`) makes the model retry: fix the tool or see
   `ai-tool-failure.md`.
3. Do not raise the bounds to hide it. The bounds are part of the safety case (M10.61).
