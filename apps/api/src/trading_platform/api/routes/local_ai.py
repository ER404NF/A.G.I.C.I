"""This computer and the local AI models.

``GET /api/v1/local-ai`` and ``POST /api/v1/local-ai/pulls``.

Owner only, and the POST needs CSRF. The GET reads the machine, suggests a model and reports the
app's own starting limits for chats, browsers and AI traders. The POST asks the local Ollama server
to download one model from the app's fixed list. Nothing here touches a broker, a wallet or an
order.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.db.models.user import User
from trading_platform.local_ai.catalog import BY_TAG
from trading_platform.local_ai.hardware import Hardware, detect_hardware
from trading_platform.local_ai.ollama import OllamaClient, PullManager, PullState, ollama_base_url
from trading_platform.local_ai.recommend import advise, capacity

router = APIRouter(prefix="/local-ai", tags=["local-ai"])


class HardwareOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ram_gb: float | None
    cpu_name: str | None
    cpu_cores: int | None
    gpu_name: str | None
    vram_gb: float | None
    unified_memory: bool
    disk_free_gb: float | None


class ModelAdviceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tag: str
    name: str
    download_gb: float
    summary: str
    fit: Literal["fast", "slow", "too_big", "no_disk"]
    recommended: bool
    reason: str
    installed: bool


class CapacityOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chats: int
    browsers: int
    traders: int
    basis: str


class PullOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tag: str
    status: str
    percent: float | None
    done: bool
    error: str | None


class LocalAiOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ollama_running: bool
    ollama_version: str | None
    hardware: HardwareOut
    capacity: CapacityOut
    models: list[ModelAdviceOut]
    pulls: list[PullOut]


class PullIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tag: str


def get_hardware() -> Hardware:
    return detect_hardware()


def get_ollama_client() -> OllamaClient:
    try:
        return OllamaClient(ollama_base_url())
    except ValueError as exc:
        raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, f"{exc}.") from None


def get_pull_manager(request: Request) -> PullManager:
    manager = getattr(request.app.state, "local_ai_pulls", None)
    if manager is None:
        manager = PullManager()
        request.app.state.local_ai_pulls = manager
    return manager


def _pull_out(state: PullState) -> PullOut:
    return PullOut(
        tag=state.tag,
        status=state.status,
        percent=state.percent,
        done=state.done,
        error=state.error,
    )


@router.get("", response_model=LocalAiOut)
async def get_local_ai(
    _owner: Annotated[User, Depends(require_owner)],
    hardware: Annotated[Hardware, Depends(get_hardware)],
    client: Annotated[OllamaClient, Depends(get_ollama_client)],
    pulls: Annotated[PullManager, Depends(get_pull_manager)],
) -> LocalAiOut:
    version = await client.version()
    installed = {tag for tag, _ in await client.installed()} if version else set()
    return LocalAiOut(
        ollama_running=version is not None,
        ollama_version=version,
        hardware=HardwareOut(
            ram_gb=hardware.ram_gb,
            cpu_name=hardware.cpu_name,
            cpu_cores=hardware.cpu_cores,
            gpu_name=hardware.gpu_name,
            vram_gb=hardware.vram_gb,
            unified_memory=hardware.unified_memory,
            disk_free_gb=hardware.disk_free_gb,
        ),
        capacity=CapacityOut(**asdict(capacity(hardware))),
        models=[
            ModelAdviceOut(
                tag=a.model.tag,
                name=a.model.name,
                download_gb=a.model.download_gb,
                summary=a.model.summary,
                fit=a.fit,
                recommended=a.recommended,
                reason=a.reason,
                installed=a.model.tag in installed,
            )
            for a in advise(hardware)
        ],
        pulls=[_pull_out(s) for s in pulls.states.values()],
    )


@router.post(
    "/pulls", response_model=PullOut, status_code=202, dependencies=[Depends(require_csrf)]
)
async def start_pull(
    body: PullIn,
    _owner: Annotated[User, Depends(require_owner)],
    client: Annotated[OllamaClient, Depends(get_ollama_client)],
    pulls: Annotated[PullManager, Depends(get_pull_manager)],
) -> PullOut:
    if body.tag not in BY_TAG:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "That model is not on the list.")
    if await client.version() is None:
        raise ApiError(
            ErrorCode.SERVICE_UNAVAILABLE,
            "Ollama is not running on this computer. Install and start it, then try again.",
        )
    running = pulls.active()  # after the last wait, so two clicks cannot both pass
    if running is not None:
        raise ApiError(
            ErrorCode.CONFLICT, f"{running.tag} is still downloading. Wait for it to finish."
        )
    return _pull_out(pulls.start(body.tag, client))
