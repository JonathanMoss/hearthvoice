"""History library endpoints: list, search, inspect, stream/download, rename, delete."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse

from app.jobs import clip_record_to_detail, clip_record_to_summary
from app.models import ClipDetail, ClipUpdateRequest, HistoryListResponse

router = APIRouter(prefix="/api/history", tags=["history"])


def _safe_download_filename(title: str, fmt: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._ -]+", "", title).strip()
    slug = re.sub(r"\s+", "_", slug)[:60] or "hearthvoice_clip"
    return f"{slug}.{fmt}"


def _resolve_audio_path(audio_dir: Path, filename: str) -> Path:
    resolved_dir = audio_dir.resolve()
    candidate = (resolved_dir / Path(filename).name).resolve()
    if resolved_dir not in candidate.parents:
        raise HTTPException(status_code=400, detail="Invalid audio path.")
    return candidate


@router.get("", response_model=HistoryListResponse)
async def list_history(
    request: Request,
    q: str | None = Query(default=None, max_length=200),
    voice_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> HistoryListResponse:
    """Search and paginate saved speech clips."""
    repository = request.app.state.repository
    records, total = repository.list_clips(
        query=q,
        voice_id=voice_id,
        limit=limit,
        offset=offset,
    )
    return HistoryListResponse(
        items=[clip_record_to_summary(r) for r in records],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{clip_id}", response_model=ClipDetail)
async def get_clip(clip_id: str, request: Request) -> ClipDetail:
    """Fetch full clip details including original source text."""
    record = request.app.state.repository.get_clip(clip_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    return clip_record_to_detail(record)


@router.get("/{clip_id}/audio")
async def get_clip_audio(
    clip_id: str,
    request: Request,
    download: bool = Query(default=False),
) -> FileResponse:
    """Stream (with HTTP Range support) or download a saved clip's audio file."""
    settings = request.app.state.settings
    record = request.app.state.repository.get_clip(clip_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Clip not found.")

    audio_path = _resolve_audio_path(settings.audio_dir, record.filename)
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="Audio file is missing from storage.")

    media_type = "audio/mpeg" if record.format == "mp3" else "audio/wav"
    download_name = _safe_download_filename(record.title, record.format)
    disposition = "attachment" if download else "inline"

    return FileResponse(
        path=audio_path,
        media_type=media_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{download_name}"',
            "Cache-Control": "private, max-age=3600",
        },
    )


@router.patch("/{clip_id}", response_model=ClipDetail)
async def update_clip(
    clip_id: str,
    payload: ClipUpdateRequest,
    request: Request,
) -> ClipDetail:
    """Rename a saved clip."""
    updated = request.app.state.repository.update_clip_title(clip_id, payload.title)
    if updated is None:
        raise HTTPException(status_code=404, detail="Clip not found.")
    return clip_record_to_detail(updated)


@router.delete("/{clip_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_clip(clip_id: str, request: Request) -> Response:
    """Delete a clip record and remove its audio file from disk."""
    settings = request.app.state.settings
    deleted = request.app.state.repository.delete_clip(clip_id)
    if deleted is None:
        raise HTTPException(status_code=404, detail="Clip not found.")

    audio_path = _resolve_audio_path(settings.audio_dir, deleted.filename)
    audio_path.unlink(missing_ok=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
