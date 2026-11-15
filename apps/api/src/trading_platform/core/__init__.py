"""Domain-specific runtime primitives (settings, clock, ids, logging, security).

Source: spec/milestones/M01.md, M1.3 repository layout and M1.5.2 (backend
package identity, which forbids catch-all modules named ``app``/``utils``/
``helpers``/``common``). This package holds cross-cutting *application*
concerns — as opposed to ``data_sources``, which holds the M0 provider
boundary — each in its own domain-named module rather than one dumping
ground.
"""

from __future__ import annotations
