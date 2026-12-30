"""Voice catalog and cached voice preview endpoints."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from app.audio import write_wav
from app.config import Settings
from app.models import VoiceSchema
from app.tts.base import TTSProvider, TTSProviderError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/voices", tags=["voices"])


async def ensure_voice_preview(
    voice_id: str,
    *,
    settings: Settings,
    provider: TTSProvider,
    preview_locks: dict[str, asyncio.Lock],
    semaphore: asyncio.Semaphore | None = None,
) -> tuple[str, object]:
    """Ensure a cached WAV preview exists on disk and return (voice_id, path)."""
    voice = provider.get_voice(voice_id)
    if voice is None:
        raise HTTPException(status_code=404, detail=f"Voice '{voice_id}' not found.")

    preview_path = settings.previews_dir / f"{voice.id}.wav"
    if preview_path.is_file() and preview_path.stat().st_size > 0:
        return voice.id, preview_path

    lock = preview_locks.setdefault(voice.id, asyncio.Lock())
    async with lock:
        if preview_path.is_file() and preview_path.stat().st_size > 0:
            return voice.id, preview_path
        try:
            if semaphore is not None:
                async with semaphore:
                    samples, sr = await asyncio.to_thread(
                        provider.synthesize,
                        voice.sample_text,
                        voice.id,
                        1.0,
                    )
            else:
                samples, sr = await asyncio.to_thread(
                    provider.synthesize,
                    voice.sample_text,
                    voice.id,
                    1.0,
                )
            await asyncio.to_thread(write_wav, samples, sr, preview_path)
        except TTSProviderError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return voice.id, preview_path


async def prewarm_voice_previews(
    *,
    settings: Settings,
    provider: TTSProvider,
    preview_locks: dict[str, asyncio.Lock],
    semaphore: asyncio.Semaphore | None = None,
) -> int:
    """Pre-render any missing voice previews in catalog order (British first)."""
    await asyncio.to_thread(provider.ensure_ready)
    rendered = 0
    for voice in provider.list_voices():
        preview_path = settings.previews_dir / f"{voice.id}.wav"
        if preview_path.is_file() and preview_path.stat().st_size > 0:
            continue
        try:
            await ensure_voice_preview(
                voice.id,
                settings=settings,
                provider=provider,
                preview_locks=preview_locks,
                semaphore=semaphore,
            )
            rendered += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Failed to pre-render preview for %s: %s", voice.id, exc)
    if rendered > 0:
        logger.info("Pre-rendered %d voice preview sample(s).", rendered)
    return rendered


@router.get("", response_model=list[VoiceSchema])
async def list_voices(request: Request) -> list[VoiceSchema]:
    """List all supported voices with accent, gender, and style descriptions."""
    provider = request.app.state.provider
    return [
        VoiceSchema(
            id=v.id,
            name=v.name,
            gender=v.gender,
            accent=v.accent,
            lang=v.lang,
            description=v.description,
        )
        for v in provider.list_voices()
    ]


@router.get("/{voice_id}/preview")
async def get_voice_preview(voice_id: str, request: Request) -> FileResponse:
    """Return a short cached WAV sample for the requested voice."""
    vid, preview_path = await ensure_voice_preview(
        voice_id,
        settings=request.app.state.settings,
        provider=request.app.state.provider,
        preview_locks=request.app.state.preview_locks,
        semaphore=getattr(request.app.state, "synthesis_semaphore", None),
    )
    return FileResponse(
        path=preview_path,
        media_type="audio/wav",
        filename=f"{vid}_preview.wav",
        headers={"Cache-Control": "public, max-age=86400"},
    )
