# Review current implementation against specification

Review the current change against its task packet and milestone source.
Check for: - missing requirements; - weakened MUST/MUST NOT behavior; -
provider-specific leakage into canonical contracts; - point-in-time
leakage; - AI authority violations; - PAPER/LIVE boundary violations; -
broker retry/idempotency errors; - missing negative/failure tests; -
unverified mutable API assumptions.

Report findings with source section and severity. Do not approve solely
because tests pass.
