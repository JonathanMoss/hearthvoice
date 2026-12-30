"""FastAPI application factory, lifecycle management, and static web serving."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import Settings
from app.database import ClipRepository
from app.ephemeral import EphemeralStore
from app.jobs import JobManager
from app.routes import health, history, mcp, openai_api, synthesis, voices
from app.synthesis_service import HeadlessSynthesisService
from app.tts import TTSProvider, create_tts_provider

STATIC_DIR = Path(__file__).resolve().parent / "static"

logger = logging.getLogger(__name__)


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )


def create_app(
    settings: Settings | None = None,
    provider: TTSProvider | None = None,
    *,
    warmup_on_start: bool = True,
) -> FastAPI:
    """Create and configure the HearthVoice FastAPI application."""
    app_settings = settings or Settings.from_env()
    _configure_logging(app_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app_settings.ensure_directories()
        repository = ClipRepository(app_settings.db_path)
        tts_provider = provider or create_tts_provider(app_settings)
        synthesis_semaphore = asyncio.Semaphore(app_settings.max_concurrent_jobs)
        ephemeral_store = EphemeralStore(
            app_settings.ephemeral_dir,
            ttl_seconds=app_settings.ephemeral_ttl_seconds,
        )
        job_manager = JobManager(
            app_settings, repository, tts_provider, semaphore=synthesis_semaphore
        )
        headless_service = HeadlessSynthesisService(
            app_settings,
            repository,
            tts_provider,
            ephemeral_store,
            synthesis_semaphore,
        )

        app.state.settings = app_settings
        app.state.repository = repository
        app.state.provider = tts_provider
        app.state.ephemeral_store = ephemeral_store
        app.state.synthesis_semaphore = synthesis_semaphore
        app.state.job_manager = job_manager
        app.state.headless_service = headless_service
        app.state.preview_locks = {}

        warmup_task: asyncio.Task[None] | None = None
        if warmup_on_start and (
            app_settings.tts_engine != "kokoro" or app_settings.auto_download_models
        ):
            async def _warmup() -> None:
                try:
                    await voices.prewarm_voice_previews(
                        settings=app_settings,
                        provider=tts_provider,
                        preview_locks=app.state.preview_locks,
                        semaphore=synthesis_semaphore,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Background warmup/pre-rendering deferred: %s", exc)

            warmup_task = asyncio.create_task(_warmup(), name="tts-warmup")

        try:
            yield
        finally:
            if warmup_task is not None and not warmup_task.done():
                warmup_task.cancel()
            await job_manager.shutdown()
            repository.close()

    app = FastAPI(
        title=app_settings.app_name,
        version=__version__,
        lifespan=lifespan,
    )

    app.include_router(health.router)
    app.include_router(voices.router)
    app.include_router(synthesis.router)
    app.include_router(history.router)
    app.include_router(openai_api.router)
    app.include_router(mcp.router)

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
