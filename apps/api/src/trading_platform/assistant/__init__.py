"""M10: the in-product AI assistant.

The model is one untrusted component (M10.7): it plans and writes, the application validates,
authorizes and executes. Nothing in this package can place an order, read a broker secret, open an
arbitrary URL, run SQL or a shell; the tool registry that will say what it can do is read-only
(M10.12) and the provider layer below only moves text and declared tool calls.
"""
