"""Re-exports the shared health-check mechanism (spec/milestones/M00.md M0.37).

Suggested check interval for Alpaca: 60s while market is open (M0.37).
The mechanism itself now lives in `trading_platform.data_sources.health`,
shared across adapters — see that module for the generic implementation.
"""

from trading_platform.data_sources.health import HealthStatus, ProviderHealth, check_health

__all__ = ["HealthStatus", "ProviderHealth", "check_health"]
