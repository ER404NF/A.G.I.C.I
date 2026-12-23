"""Process-wide constants with no single natural domain home.

Source: spec/milestones/M01.md, M1.5.4 (API version prefix,
`system/info` response shape).
"""

from __future__ import annotations

from importlib.metadata import version

# The version is written in one place, apps/api/pyproject.toml; this is what was installed from it.
APP_VERSION = version("trading-platform")
API_VERSION_PREFIX = "/api/v1"
