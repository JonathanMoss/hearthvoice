"""Speech synthesis, job progress (REST + SSE), and document extraction endpoints."""

from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse

from app.chunker import count_words, estimate_duration_seconds
from app.jobs import JobValidationError
from app.models import ExtractResponse, JobSchema, SynthesizeRequest
from app.parsers import DocumentParseError, extract_document

router = APIRouter(prefix="/api", tags=["synthesis"])


@router.post(
    "/synthesize",
    response_model=JobSchema,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_synthesis_job(
    payload: SynthesizeRequest,
    request: Request,
) -> JobSchema:
    """Enqueue a new text-to-speech synthesis job."""
    job_manager = request.app.state.job_manager
    try:
        return await job_manager.enqueue(
            text=payload.text,
            voice_id=payload.voice_id,
            speed=payload.speed,
            fmt=payload.format,
            title=payload.title,
            source_filename=payload.source_filename,
        )
    except JobValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs/{job_id}", response_model=JobSchema)
async def get_job_status(job_id: str, request: Request) -> JobSchema:
    """Poll current status and progress for a synthesis job."""
    job = request.app.state.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Synthesis job not found.")
    return job


@router.delete("/jobs/{job_id}", response_model=JobSchema)
async def cancel_job(job_id: str, request: Request) -> JobSchema:
    """Cancel a queued or running synthesis job."""
    job = await request.app.state.job_manager.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Synthesis job not found.")
    return job


@router.get("/jobs/{job_id}/events")
async def stream_job_events(job_id: str, request: Request) -> StreamingResponse:
    """Stream Server-Sent Events (SSE) with live synthesis progress."""
    job_manager = request.app.state.job_manager
    if job_manager.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Synthesis job not found.")

    async def event_stream():
        async for snapshot in job_manager.subscribe(job_id):
            yield f"event: progress\ndata: {snapshot.model_dump_json()}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/jobs/{job_id}/chunks/{chunk_index}")
async def get_job_chunk_audio(
    job_id: str,
    chunk_index: int,
    request: Request,
) -> FileResponse:
    """Stream an individual synthesized WAV chunk for progressive playback."""
    chunk_path = request.app.state.job_manager.get_chunk_path(job_id, chunk_index)
    if chunk_path is None:
        raise HTTPException(
            status_code=404, detail="Audio chunk is not ready or no longer available."
        )
    return FileResponse(
        path=chunk_path,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post("/extract", response_model=ExtractResponse)
async def extract_uploaded_file(
    request: Request,
    file: UploadFile = File(...),
) -> ExtractResponse:
    """Extract clean readable text from an uploaded .txt, .md, or .pdf file."""
    settings = request.app.state.settings
    # Read up to limit + 1 byte so oversized uploads are rejected without loading gigabytes.
    raw_bytes = await file.read(settings.max_upload_bytes + 1)
    try:
        extracted = extract_document(
            file.filename,
            raw_bytes,
            max_upload_bytes=settings.max_upload_bytes,
            max_text_chars=settings.max_text_chars,
        )
    except DocumentParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ExtractResponse(
        text=extracted.text,
        suggested_title=extracted.suggested_title,
        source_filename=extracted.source_filename,
        file_type=extracted.file_type,
        word_count=count_words(extracted.text),
        char_count=len(extracted.text),
        estimated_seconds=estimate_duration_seconds(extracted.text),
    )
