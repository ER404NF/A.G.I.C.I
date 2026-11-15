"""The assistant's tools (M10.8-M10.13, M10.61): declared, validated and run by the application.

The model proposes; the application decides. Every call goes through the same fail-closed path:
parse the arguments strictly, check them against the tool's own schema, authorize them against the
signed-in user and the resource, run the deterministic tool under a time bound, and check the
result's size and shape. Any failure at any step is ``TOOL_CALL_REJECTED`` and nothing is executed
on guessed or repaired arguments (M10.11).
"""
