# Runbook: moving to another model or provider

The provider layer is vendor-neutral (`assistant/providers/base.py`); only the adapter and
configuration are NVIDIA-specific. The default model is configuration, never a constant in domain code.

## Same provider, new model

1. Set `AI_MODEL` (and `AI_MODEL_FAST` / `AI_MODEL_DEEP` if they differ). The identifier is validated
   (letters, digits and `. _ : / @ + -`, no spaces).
2. Run the capability probe for it; a capability is a claim until a probe ran, and a failed probe beats a
   declaration. Streaming and tool calling must be demonstrated, not assumed.
3. Read real answers against their citations (see `ai-model-regression.md`). Runs record the model, so
   old and new can be compared.

## A different provider

1. Write an adapter implementing `LLMProvider` with its own mocked-transport tests (see
   `tests/unit/assistant/test_nvidia_nim.py` for the shape: exact request, every status, retries only
   for transient failures, no key in any error or repr).
2. Register it in `assistant/providers/factory.py`. The M1.32 boundary test allows an HTTP client only in
   provider adapters, by exact path: add the new file to that list and say so in an ADR.
3. The key stays server-only (`SecretStr`, redacted everywhere). Nothing in the browser changes.
4. There is no automatic fallback between providers, by design. Switching is a decision with an ADR.
