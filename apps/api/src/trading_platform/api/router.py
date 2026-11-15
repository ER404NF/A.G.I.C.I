"""Root API router — mounted at ``/api/v1`` (M1.5.4).

Source: spec/milestones/M01.md, M1.5.4 (API version prefix).

Registered: ``GET /api/v1/system/info``, the M1.8.8 auth routes
(``auth/login``, ``auth/logout``, ``auth/me``, via ``auth/router.py``),
``WS /api/v1/ws/system`` (M1.14, ``api/system_ws.py``) and the M1.15.4
job routes (``jobs/self-test``, ``jobs/{job_id}``, ``jobs/router.py``).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from trading_platform.api.market_ws import router as market_ws_router
from trading_platform.api.routes.ai import router as ai_router
from trading_platform.api.routes.ai_conversations import router as ai_conversations_router
from trading_platform.api.routes.ai_runs import router as ai_runs_router
from trading_platform.api.routes.ai_status import router as ai_status_router
from trading_platform.api.routes.drawings import router as drawings_router
from trading_platform.api.routes.event_outcomes import router as event_outcomes_router
from trading_platform.api.routes.events import router as events_router
from trading_platform.api.routes.evidence import router as evidence_router
from trading_platform.api.routes.fundamentals import router as fundamentals_router
from trading_platform.api.routes.indicator_layouts import router as indicator_layouts_router
from trading_platform.api.routes.indicators import router as indicators_router
from trading_platform.api.routes.instrument_master import router as instrument_master_router
from trading_platform.api.routes.instruments import router as instruments_router
from trading_platform.api.routes.instruments import venues_router
from trading_platform.api.routes.macro import router as macro_router
from trading_platform.api.routes.market_data import router as market_data_router
from trading_platform.api.routes.market_data_backfill import router as market_data_backfill_router
from trading_platform.api.routes.meta import router as meta_router
from trading_platform.api.routes.news import router as news_router
from trading_platform.api.routes.reference_data import router as reference_data_router
from trading_platform.api.routes.replay import router as replay_router
from trading_platform.api.routes.scheduled_events import router as scheduled_events_router
from trading_platform.api.routes.watchlists import router as watchlists_router
from trading_platform.api.system_ws import router as system_ws_router
from trading_platform.auth.router import router as auth_router
from trading_platform.core.config import Settings, get_settings
from trading_platform.core.constants import APP_VERSION
from trading_platform.jobs.router import router as jobs_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(system_ws_router)
router.include_router(market_ws_router)
router.include_router(jobs_router)
router.include_router(meta_router)
router.include_router(instruments_router)
router.include_router(instrument_master_router)
router.include_router(market_data_router)
router.include_router(indicators_router)
router.include_router(indicator_layouts_router)
router.include_router(drawings_router)
router.include_router(market_data_backfill_router)
router.include_router(reference_data_router)
router.include_router(fundamentals_router)
router.include_router(news_router)
router.include_router(events_router)
router.include_router(evidence_router)
router.include_router(event_outcomes_router)
router.include_router(replay_router)
router.include_router(scheduled_events_router)
router.include_router(macro_router)
router.include_router(venues_router)
router.include_router(watchlists_router)
router.include_router(ai_router)
router.include_router(ai_conversations_router)
router.include_router(ai_runs_router)
router.include_router(ai_status_router)


@router.get("/system/info")
def get_system_info(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    """Non-sensitive build info only (M1.5.4) — never secrets or internals."""

    return {
        "app": settings.app_name,
        "version": APP_VERSION,
        "environment": settings.app_env,
        "api_version": "v1",
    }
