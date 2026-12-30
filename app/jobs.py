"""Asynchronous synthesis job manager with concurrency limits, progress, and SSE."""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from app.audio import (
    AudioEncodingError,
    is_ffmpeg_available,
    save_audio_from_wav_chunks,
    stitch_audio_segments,
    write_wav,
)
from app.chunker import count_words, make_excerpt, suggest_title
from app.config import Settings
from app.database import ClipRecord, ClipRepository, utc_now_iso
from app.markup import SynthesisChunk, parse_markup_to_chunks, strip_markup_for_display
from app.models import AudioFormat, ClipDetail, ClipSummary, JobSchema, JobStatus
from app.tts.base import TTSProvider, TTSProviderError

logger = logging.getLogger(__name__)

MAX_RETAINED_JOBS = 100
TERMINAL_STATUSES: set[JobStatus] = {"completed", "failed", "cancelled"}


def clip_record_to_summary(record: ClipRecord) -> ClipSummary:
    """Convert a database ClipRecord to an API ClipSummary."""
    return ClipSummary(
        id=record.id,
        title=record.title,
        excerpt=record.excerpt,
        voice_id=record.voice_id,
        voice_name=record.voice_name,
        speed=record.speed,
        format=record.format,  # type: ignore[arg-type]
        file_size_bytes=record.file_size_bytes,
        duration_seconds=record.duration_seconds,
        word_count=record.word_count,
        peaks=record.peaks,
        source_filename=record.source_filename,
        created_at=record.created_at,
        audio_url=f"/api/history/{record.id}/audio",
        download_url=f"/api/history/{record.id}/audio?download=1",
    )


def clip_record_to_detail(record: ClipRecord) -> ClipDetail:
    """Convert a database ClipRecord to an API ClipDetail."""
    summary = clip_record_to_summary(record)
    return ClipDetail(**summary.model_dump(), text=record.text)


@dataclass
class _JobState:
    id: str
    status: JobStatus
    progress: float
    completed_chunks: int
    total_chunks: int
    message: str
    voice_id: str
    voice_name: str
    format: AudioFormat
    title: str
    created_at: str
    updated_at: str
    ready_chunks: int = 0
    chunk_durations: list[float] = field(default_factory=list)
    chunk_dir: Path | None = None
    clip_id: str | None = None
    clip: ClipSummary | None = None
    error: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    task: asyncio.Task[None] | None = None
    cleanup_task: asyncio.Task[None] | None = None
    subscribers: set[asyncio.Queue[JobSchema]] = field(default_factory=set)

    def to_schema(self) -> JobSchema:
        return JobSchema(
            id=self.id,
            status=self.status,
            progress=round(max(0.0, min(1.0, self.progress)), 4),
            completed_chunks=self.completed_chunks,
            total_chunks=self.total_chunks,
            ready_chunks=self.ready_chunks,
            chunk_durations=list(self.chunk_durations),
            message=self.message,
            voice_id=self.voice_id,
            voice_name=self.voice_name,
            format=self.format,
            title=self.title,
            clip_id=self.clip_id,
            clip=self.clip,
            error=self.error,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


class JobValidationError(ValueError):
    """Raised when a synthesis request fails domain validation."""


class JobManager:
    """Manages bounded concurrent synthesis jobs with live progress notifications."""

    def __init__(
        self,
        settings: Settings,
        repository: ClipRepository,
        provider: TTSProvider,
        semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._provider = provider
        self._semaphore = semaphore or asyncio.Semaphore(settings.max_concurrent_jobs)
        self._jobs: OrderedDict[str, _JobState] = OrderedDict()

    @property
    def active_job_count(self) -> int:
        return sum(
            1 for job in self._jobs.values() if job.status in {"queued", "running"}
        )

    def _cleanup_chunk_dir(self, job: _JobState) -> None:
        if job.chunk_dir is not None:
            shutil.rmtree(job.chunk_dir, ignore_errors=True)
            job.chunk_dir = None

    def _schedule_chunk_cleanup(self, job: _JobState, delay_s: float = 30.0) -> None:
        """Keep temp chunk WAVs briefly after completion so live players hand off cleanly."""
        if job.chunk_dir is None:
            return

        async def _delayed_cleanup() -> None:
            try:
                await asyncio.sleep(delay_s)
            except asyncio.CancelledError:
                pass
            finally:
                self._cleanup_chunk_dir(job)

        job.cleanup_task = asyncio.create_task(
            _delayed_cleanup(), name=f"tts-cleanup-{job.id[:8]}"
        )

    def _prune_history(self) -> None:
        while len(self._jobs) > MAX_RETAINED_JOBS:
            oldest_id, oldest = next(iter(self._jobs.items()))
            if oldest.status in TERMINAL_STATUSES:
                self._cleanup_chunk_dir(oldest)
                self._jobs.pop(oldest_id, None)
            else:
                break

    def get_chunk_path(self, job_id: str, chunk_index: int) -> Path | None:
        """Return the WAV file path for a ready progressive playback chunk."""
        job = self._jobs.get(job_id)
        if job is None or job.chunk_dir is None:
            return None
        if chunk_index < 0 or chunk_index >= job.ready_chunks:
            return None
        candidate = (job.chunk_dir / f"{chunk_index:06d}.wav").resolve()
        if job.chunk_dir.resolve() not in candidate.parents:
            return None
        return candidate if candidate.is_file() else None

    def _notify(self, job: _JobState) -> None:
        job.updated_at = utc_now_iso()
        snapshot = job.to_schema()
        for queue in list(job.subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(snapshot)
            except asyncio.QueueFull:
                pass

    def get_job(self, job_id: str) -> JobSchema | None:
        job = self._jobs.get(job_id)
        return job.to_schema() if job is not None else None

    async def enqueue(
        self,
        *,
        text: str,
        voice_id: str,
        speed: float,
        fmt: AudioFormat,
        title: str | None = None,
        source_filename: str | None = None,
    ) -> JobSchema:
        """Validate inputs, register a job, and schedule background execution."""
        if len(text) > self._settings.max_text_chars:
            raise JobValidationError(
                f"Text exceeds maximum allowed length of {self._settings.max_text_chars:,} characters."
            )

        voice = self._provider.get_voice(voice_id)
        if voice is None:
            raise JobValidationError(f"Unknown voice '{voice_id}'.")

        if fmt == "mp3" and not is_ffmpeg_available():
            raise JobValidationError(
                "MP3 export requires ffmpeg, which is unavailable on this server. Please select WAV."
            )

        chunks = parse_markup_to_chunks(text, max_chars=self._settings.chunk_max_chars)
        if not chunks:
            raise JobValidationError("Text contains no speakable content.")

        display_text = strip_markup_for_display(text) or text
        resolved_title = title or suggest_title(
            display_text, source_filename=source_filename
        )
        now = utc_now_iso()
        job_id = uuid.uuid4().hex

        chunk_dir = self._settings.ephemeral_dir / f"job_{job_id}"
        chunk_dir.mkdir(parents=True, exist_ok=True)

        job = _JobState(
            id=job_id,
            status="queued",
            progress=0.0,
            completed_chunks=0,
            total_chunks=len(chunks),
            message="Queued for synthesis...",
            voice_id=voice.id,
            voice_name=voice.name,
            format=fmt,
            title=resolved_title,
            created_at=now,
            updated_at=now,
            chunk_dir=chunk_dir,
        )
        self._jobs[job_id] = job
        self._prune_history()

        job.task = asyncio.create_task(
            self._run_job(
                job=job,
                original_text=text,
                chunks=chunks,
                voice_name=voice.name,
                speed=speed,
                source_filename=source_filename,
            ),
            name=f"tts-job-{job_id[:8]}",
        )
        return job.to_schema()

    async def _run_job(
        self,
        *,
        job: _JobState,
        original_text: str,
        chunks: list[SynthesisChunk],
        voice_name: str,
        speed: float,
        source_filename: str | None,
    ) -> None:
        try:
            async with self._semaphore:
                if job.cancel_event.is_set():
                    job.status = "cancelled"
                    job.message = "Synthesis cancelled."
                    self._notify(job)
                    return

                job.status = "running"
                job.message = "Preparing voice model..."
                self._notify(job)

                await asyncio.to_thread(self._provider.ensure_ready)

                chunk_wav_paths: list[Path] = []
                total = len(chunks)
                assert job.chunk_dir is not None

                for idx, chunk in enumerate(chunks):
                    if job.cancel_event.is_set():
                        job.status = "cancelled"
                        job.message = "Synthesis cancelled."
                        self._cleanup_chunk_dir(job)
                        self._notify(job)
                        return

                    job.message = f"Generating speech (part {idx + 1} of {total})..."
                    self._notify(job)

                    chunk_speed = chunk.speed if chunk.speed is not None else speed
                    chunk_path = job.chunk_dir / f"{idx:06d}.wav"

                    def _synth_and_write_chunk(
                        c=chunk, spd=chunk_speed, out_p=chunk_path
                    ) -> float:
                        if c.has_phoneme_overrides:
                            samples, sr = self._provider.synthesize_spans(
                                c.spans, job.voice_id, spd
                            )
                        else:
                            samples, sr = self._provider.synthesize(
                                c.text, job.voice_id, spd
                            )
                        framed, out_sr = stitch_audio_segments(
                            [(samples, sr)],
                            [c.pause_after_ms],
                            leading_pause_ms=c.leading_pause_ms,
                        )
                        write_wav(framed, out_sr, out_p)
                        return round(float(framed.size) / float(out_sr), 3)

                    chunk_dur = await asyncio.to_thread(_synth_and_write_chunk)
                    chunk_wav_paths.append(chunk_path)

                    job.completed_chunks = idx + 1
                    job.ready_chunks = idx + 1
                    job.chunk_durations.append(chunk_dur)
                    # Reserve last 10% for stitching and encoding.
                    job.progress = (job.completed_chunks / total) * 0.9
                    self._notify(job)

                if job.cancel_event.is_set():
                    job.status = "cancelled"
                    job.message = "Synthesis cancelled."
                    self._cleanup_chunk_dir(job)
                    self._notify(job)
                    return

                job.message = (
                    "Encoding MP3 audio..."
                    if job.format == "mp3"
                    else "Finalizing WAV audio..."
                )
                job.progress = 0.94
                self._notify(job)

                clip_id = uuid.uuid4().hex
                filename = f"{clip_id}.{job.format}"
                output_path = self._settings.audio_dir / filename

                duration_seconds, file_size_bytes, peaks = await asyncio.to_thread(
                    save_audio_from_wav_chunks,
                    chunk_wav_paths,
                    output_path,
                    job.format,
                )

                display_text = strip_markup_for_display(original_text) or original_text
                record = ClipRecord(
                    id=clip_id,
                    title=job.title,
                    text=original_text,
                    excerpt=make_excerpt(display_text),
                    voice_id=job.voice_id,
                    voice_name=voice_name,
                    speed=round(float(speed), 2),
                    format=job.format,
                    filename=filename,
                    file_size_bytes=file_size_bytes,
                    duration_seconds=duration_seconds,
                    word_count=count_words(display_text),
                    peaks=peaks,
                    source_filename=source_filename,
                    created_at=utc_now_iso(),
                )
                self._repository.create_clip(record)

                job.clip_id = clip_id
                job.clip = clip_record_to_summary(record)
                job.progress = 1.0
                job.status = "completed"
                job.message = "Ready to listen."
                self._notify(job)
                self._schedule_chunk_cleanup(job)

        except asyncio.CancelledError:
            job.status = "cancelled"
            job.message = "Synthesis cancelled."
            self._cleanup_chunk_dir(job)
            self._notify(job)
        except (TTSProviderError, AudioEncodingError, ValueError) as exc:
            logger.warning("Job %s failed: %s", job.id, exc)
            job.status = "failed"
            job.error = str(exc)
            job.message = "Synthesis failed."
            self._cleanup_chunk_dir(job)
            self._notify(job)
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.exception("Unexpected error in job %s", job.id)
            job.status = "failed"
            job.error = f"Unexpected synthesis error: {exc}"
            job.message = "Synthesis failed."
            self._cleanup_chunk_dir(job)
            self._notify(job)

    async def cancel_job(self, job_id: str) -> JobSchema | None:
        """Request cancellation of a queued or running job."""
        job = self._jobs.get(job_id)
        if job is None:
            return None

        if job.status in TERMINAL_STATUSES:
            return job.to_schema()

        job.cancel_event.set()
        if job.status == "queued" and job.task is not None:
            job.task.cancel()
        job.status = "cancelled"
        job.message = "Synthesis cancelled."
        self._notify(job)
        return job.to_schema()

    async def subscribe(self, job_id: str) -> AsyncIterator[JobSchema]:
        """Yield job status updates until the job reaches a terminal state."""
        job = self._jobs.get(job_id)
        if job is None:
            return

        queue: asyncio.Queue[JobSchema] = asyncio.Queue(maxsize=32)
        job.subscribers.add(queue)
        try:
            current = job.to_schema()
            yield current
            if current.status in TERMINAL_STATUSES:
                return

            while True:
                try:
                    update = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    # Emit heartbeat snapshot so proxies keep SSE connections open.
                    update = job.to_schema()
                yield update
                if update.status in TERMINAL_STATUSES:
                    return
        finally:
            job.subscribers.discard(queue)

    async def shutdown(self) -> None:
        """Cancel all in-flight tasks gracefully and clean temporary chunk folders."""
        tasks: list[asyncio.Task[None]] = []
        for job in self._jobs.values():
            if job.status not in TERMINAL_STATUSES:
                job.cancel_event.set()
                if job.task is not None and not job.task.done():
                    job.task.cancel()
                    tasks.append(job.task)
            if job.cleanup_task is not None and not job.cleanup_task.done():
                job.cleanup_task.cancel()
                tasks.append(job.cleanup_task)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for job in self._jobs.values():
            self._cleanup_chunk_dir(job)
