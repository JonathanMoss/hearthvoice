"""OpenAI-compatible TTS API (/v1/audio/speech) and ephemeral audio serving."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.audio import AudioEncodingError
from app.jobs import JobValidationError
from app.routes.history import _safe_download_filename
from app.synthesis_service import VOICE_ALIASES
from app.tts.base import TTSProviderError

router = APIRouter(tags=["headless-api"])


class OpenAISpeechRequest(BaseModel):
    """OpenAI-compatible text-to-speech payload."""

    model: str = Field(default="kokoro")
    input: str = Field(..., min_length=1, description="Text (or bracket markup) to speak.")
    voice: str = Field(default="bm_lewis")
    response_format: Literal["mp3", "wav", "pcm"] = Field(default="mp3")
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    save_to_library: bool = Field(
        default=False,
        description="Optional HearthVoice extension: save clip into the family Library.",
    )
    title: str | None = Field(default=None, max_length=120)


@router.post("/v1/audio/speech")
async def create_openai_speech(
    payload: OpenAISpeechRequest,
    request: Request,
) -> Response:
    """Generate speech synchronously in OpenAI-compatible format."""
    service = request.app.state.headless_service
    try:
        result = await service.synthesize(
            text=payload.input,
            voice=payload.voice,
            speed=payload.speed,
            fmt=payload.response_format,
            title=payload.title,
            save_to_library=payload.save_to_library,
            store_ephemeral=False,
            return_bytes=True,
        )
    except JobValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (TTSProviderError, AudioEncodingError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    headers = {
        "X-HearthVoice-Voice": result.voice_id,
        "X-HearthVoice-Duration": str(result.duration_seconds),
        "Content-Disposition": f'inline; filename="speech.{result.format}"',
    }
    if result.clip_id:
        headers["X-HearthVoice-Clip-Id"] = result.clip_id

    return Response(
        content=result.audio_bytes or b"",
        media_type=result.media_type,
        headers=headers,
    )


@router.get("/v1/models")
async def list_openai_models() -> dict:
    """OpenAI-compatible models discovery endpoint."""
    return {
        "object": "list",
        "data": [
            {"id": "kokoro", "object": "model", "owned_by": "hearthvoice"},
            {"id": "tts-1", "object": "model", "owned_by": "hearthvoice"},
            {"id": "tts-1-hd", "object": "model", "owned_by": "hearthvoice"},
        ],
    }


@router.get("/v1/audio/voices")
async def list_openai_voices(request: Request) -> dict:
    """List available Kokoro voices and OpenAI voice aliases."""
    provider = request.app.state.provider
    settings = request.app.state.settings
    return {
        "default_voice": settings.default_voice,
        "voices": [
            {
                "id": v.id,
                "name": v.name,
                "gender": v.gender,
                "accent": v.accent,
                "lang": v.lang,
                "description": v.description,
            }
            for v in provider.list_voices()
        ],
        "aliases": dict(VOICE_ALIASES),
    }


@router.get("/api/ephemeral/{token}")
async def get_ephemeral_audio(
    token: str,
    request: Request,
    download: bool = Query(default=False),
) -> FileResponse:
    """Stream or download a temporary non-library clip created by MCP."""
    store = request.app.state.ephemeral_store
    found = store.get(token)
    if found is None:
        raise HTTPException(
            status_code=404, detail="Ephemeral audio clip not found or has expired."
        )
    clip, path = found
    disposition = "attachment" if download else "inline"
    download_name = _safe_download_filename(clip.title, clip.format)
    return FileResponse(
        path=path,
        media_type=clip.media_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{download_name}"',
            "Cache-Control": "private, max-age=300",
        },
    )
