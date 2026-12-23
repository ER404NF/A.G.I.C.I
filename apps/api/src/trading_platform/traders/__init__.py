"""AI traders: named, retire-able trading identities, each bound to ONE demo wallet.

This package holds the roster and the retirement record only. It does not decide or place any
trade: an AI trader can only ever propose, and the wallet's own risk limits approve or refuse
(ADR-0101). Retiring one deletes nothing.
"""
