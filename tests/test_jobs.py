"""Async unit tests for the synthesis JobManager."""

from __future__ import annotations

import asyncio

import pytest

from app.config import Settings
from app.database import ClipRepository
from app.jobs import JobManager, JobValidationError
from app.tts.base import TTSProviderError
from app.tts.mock import MockTTSProvider


@pytest.mark.asyncio
async def test_job_enqueue_subscribe_and_complete(
    settings: Settings,
    repository: ClipRepository,
    mock_provider: MockTTSProvider,
) -> None:
    manager = JobManager(settings, repository, mock_provider)
    job = await manager.enqueue(
        text="Hello everyone at home. Here is a short test reading.",
        voice_id="af_bella",
        speed=1.0,
        fmt="wav",
        title="Home Test",
    )

    events = []
    async for update in manager.subscribe(job.id):
        events.append(update)

    assert events[-1].status == "completed"
    assert events[-1].progress == 1.0
    assert events[-1].clip is not None
    assert events[-1].clip.title == "Home Test"

    clip_id = events[-1].clip_id
    assert clip_id is not None
    saved = repository.get_clip(clip_id)
    assert saved is not None
    assert (settings.audio_dir / saved.filename).is_file()
    assert len(saved.peaks) == 96
    await manager.shutdown()


@pytest.mark.asyncio
async def test_job_validation_errors(
    monkeypatch,
    settings: Settings,
    repository: ClipRepository,
    mock_provider: MockTTSProvider,
) -> None:
    manager = JobManager(settings, repository, mock_provider)

    with pytest.raises(JobValidationError, match="maximum allowed length"):
        await manager.enqueue(
            text="a" * (settings.max_text_chars + 1),
            voice_id="af_heart",
            speed=1.0,
            fmt="wav",
        )

    with pytest.raises(JobValidationError, match="Unknown voice"):
        await manager.enqueue(
            text="Hello world",
            voice_id="does_not_exist",
            speed=1.0,
            fmt="wav",
        )

    monkeypatch.setattr("app.jobs.is_ffmpeg_available", lambda: False)
    with pytest.raises(JobValidationError, match="ffmpeg"):
        await manager.enqueue(
            text="Hello world",
            voice_id="af_heart",
            speed=1.0,
            fmt="mp3",
        )

    await manager.shutdown()


@pytest.mark.asyncio
async def test_job_cancellation_mid_run(
    settings: Settings,
    repository: ClipRepository,
) -> None:
    slow_provider = MockTTSProvider(chunk_delay_s=0.05)
    manager = JobManager(settings, repository, slow_provider)

    long_text = "\n\n".join(
        f"Paragraph number {i} has enough words to force multiple chunks easily."
        for i in range(12)
    )
    job = await manager.enqueue(
        text=long_text,
        voice_id="am_michael",
        speed=1.0,
        fmt="wav",
    )

    await asyncio.sleep(0.03)
    cancelled = await manager.cancel_job(job.id)
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert await manager.cancel_job("missing-id") is None

    await asyncio.sleep(0.1)
    assert repository.get_stats()[0] == 0
    await manager.shutdown()


@pytest.mark.asyncio
async def test_job_failure_records_error(
    settings: Settings,
    repository: ClipRepository,
) -> None:
    class FailingProvider(MockTTSProvider):
        def synthesize(self, text: str, voice_id: str, speed: float = 1.0):
            raise TTSProviderError("Simulated engine crash")

    manager = JobManager(settings, repository, FailingProvider())
    job = await manager.enqueue(
        text="Trigger failure.",
        voice_id="af_heart",
        speed=1.0,
        fmt="wav",
    )

    last = None
    async for update in manager.subscribe(job.id):
        last = update

    assert last is not None
    assert last.status == "failed"
    assert last.error == "Simulated engine crash"
    await manager.shutdown()


@pytest.mark.asyncio
async def test_job_applies_inline_markup_speed_pauses_and_ipa(
    settings: Settings,
    repository: ClipRepository,
) -> None:
    recorded_calls: list[tuple[str, float, bool]] = []

    class SpyProvider(MockTTSProvider):
        def synthesize(self, text: str, voice_id: str, speed: float = 1.0):
            recorded_calls.append((text, speed, False))
            return super().synthesize(text, voice_id, speed)

        def synthesize_spans(self, spans, voice_id: str, speed: float = 1.0):
            combined = "".join(s.text for s in spans)
            recorded_calls.append((combined, speed, True))
            return super().synthesize(combined, voice_id, speed)

    manager = JobManager(settings, repository, SpyProvider())
    raw = (
        "[pause 500ms] Hello [Kokoro](/kəkˈɔːɹoʊ/). [pause 1s] "
        "[speed 0.75]Using [Nginx|engine ex].[/speed]"
    )
    job = await manager.enqueue(
        text=raw,
        voice_id="af_heart",
        speed=1.0,
        fmt="wav",
    )

    last = None
    async for update in manager.subscribe(job.id):
        last = update

    assert last is not None and last.status == "completed"
    assert recorded_calls[0][1] == 1.0 and recorded_calls[0][2] is True
    assert recorded_calls[1] == ("Using engine ex.", 0.75, False)

    saved = repository.get_clip(last.clip_id or "")
    assert saved is not None
    # Display title & excerpt strip markup, while saved text preserves original markup!
    assert saved.title == "Hello Kokoro. Using Nginx."
    assert "[Kokoro]" not in saved.excerpt
    assert saved.text == raw
    # Duration includes 0.5s leading pause + 1.0s mid pause + speech
    assert saved.duration_seconds >= 1.8
    await manager.shutdown()
