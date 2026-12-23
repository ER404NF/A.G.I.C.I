"""``GET /api/v1/meta/capabilities`` (M2.25, M2.52).

Owner-only (M1.9). Read-only, sanitized by an explicit allowlist
(``meta/models.py``): never API keys, secret paths, endpoints or raw
registry models.

A plain ``def`` handler: the registry is a small YAML file parsed per
request, which FastAPI runs in its threadpool rather than blocking the
event loop.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse

from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.config import Settings, get_settings, provider_credentials_present
from trading_platform.data_sources.config_loader import load_registry_from_yaml
from trading_platform.data_sources.metrics import DEFAULT_METRICS
from trading_platform.db.models.user import User
from trading_platform.meta.models import CapabilitiesResponse
from trading_platform.meta.service import CapabilityService, CredentialLookup

router = APIRouter(prefix="/meta", tags=["meta"])


def get_credential_lookup() -> CredentialLookup:
    return provider_credentials_present


@router.get("/capabilities", response_model=CapabilitiesResponse)
def list_capabilities(
    _owner: Annotated[User, Depends(require_owner)],
    settings: Annotated[Settings, Depends(get_settings)],
    credential_lookup: Annotated[CredentialLookup, Depends(get_credential_lookup)],
) -> CapabilitiesResponse:
    try:
        registry = load_registry_from_yaml(settings.data.source_config)
    except Exception as exc:
        # The registry is validated at startup, so this is a mid-run
        # corruption; never leak the parser's message/path to the client.
        raise ApiError(
            ErrorCode.SERVICE_UNAVAILABLE, "Data-source status is temporarily unavailable."
        ) from exc
    service = CapabilityService(
        registry,
        credential_lookup,
        ai_configured=settings.ai.configured,
        installed_app=settings.desktop_mode,
        switched_off=() if settings.market_data_coinbase_enabled else ("coinbase",),
    )
    return CapabilitiesResponse(capabilities=service.list_public_capabilities())


PROMETHEUS_TEXT = "text/plain; version=0.0.4; charset=utf-8"


@router.get("/data-source-metrics", response_class=PlainTextResponse)
def data_source_metrics(_owner: Annotated[User, Depends(require_owner)]) -> PlainTextResponse:
    """M0.47: the ten data-provider metrics of THIS process in the Prometheus text format.

    Owner-only. Provider ids, statuses and counts only: a label can never carry a URL or a key (the
    registry in ``data_sources/metrics.py`` refuses anything outside the ten metrics). The worker
    and the news collector are separate processes with their own registries.
    """

    return PlainTextResponse(DEFAULT_METRICS.render_prometheus(), media_type=PROMETHEUS_TEXT)
