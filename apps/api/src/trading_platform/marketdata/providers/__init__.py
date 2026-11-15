"""Provider-facing contracts for M4: adapter protocol, errors, retry, policy, resolver.

Concrete adapters (Alpaca, Coinbase, ...) live beside these and may only talk to the rest of the
system through these contracts (M4.100): provider JSON is validated into a provider DTO and then
normalized into a canonical object, never mapped by matching field names.
"""
