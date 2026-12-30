"""Health check and library statistics endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app import __version__
from app.audio import is_ffmpeg_available
from app.models import EngineStatusSchema, HealthResponse, StatsResponse

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthResponse)
async def get_health(request: Request) -> HealthResponse:
    """Return service health, TTS engine readiness, and server limits."""
    settings = request.app.state.settings
    provider = request.app.state.provider
    engine_status = provider.status()

    ffmpeg_ok = is_ffmpeg_available()
    default_fmt = settings.default_format
    if default_fmt == "mp3" and not ffmpeg_ok:
        default_fmt = "wav"

    return HealthResponse(
        status="degraded" if engine_status.state == "error" else "ok",
        version=__version__,
        engine=EngineStatusSchema(
            engine=engine_status.engine,
            state=engine_status.state,
            detail=engine_status.detail,
            ffmpeg_available=ffmpeg_ok,
            default_voice=settings.default_voice,
            default_format=default_fmt,
            max_text_chars=settings.max_text_chars,
            max_upload_bytes=settings.max_upload_bytes,
        ),
    )


@router.get("/stats", response_model=StatsResponse)
async def get_stats(request: Request) -> StatsResponse:
    """Return library clip count, total duration, disk usage, and active jobs."""
    repository = request.app.state.repository
    job_manager = request.app.state.job_manager
    total_clips, total_duration, total_size = repository.get_stats()
    return StatsResponse(
        total_clips=total_clips,
        total_duration_seconds=total_duration,
        total_size_bytes=total_size,
        active_jobs=job_manager.active_job_count,
    )
