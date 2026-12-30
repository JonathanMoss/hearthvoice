"""Shared headless speech synthesis service for OpenAI-compatible API and MCP."""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np

from app.audio import (
    AudioEncodingError,
    compute_waveform_peaks,
    float32_to_pcm16,
    is_ffmpeg_available,
    save_audio,
    stitch_audio_segments,
)
from app.chunker import count_words, make_excerpt, suggest_title
from app.config import Settings
from app.database import ClipRecord, ClipRepository, utc_now_iso
from app.ephemeral import EphemeralStore
from app.jobs import JobValidationError
from app.markup import parse_markup_to_chunks, strip_markup_for_display
from app.tts.base import TTSProvider, VoiceInfo

HeadlessFormat = Literal["mp3", "wav", "pcm"]

# Maps OpenAI standard voice names and common short names to Kokoro voice IDs.
VOICE_ALIASES: dict[str, str] = {
    "alloy": "bm_lewis",
    "ash": "bm_george",
    "ballad": "bm_fable",
    "coral": "bf_alice",
    "echo": "am_michael",
    "fable": "bm_fable",
    "nova": "af_nova",
    "onyx": "am_onyx",
    "sage": "bf_isabella",
    "shimmer": "bf_emma",
    "verse": "bm_daniel",
}


@dataclass(frozen=True)
class HeadlessSynthesisResult:
    """Result of a synchronous headless synthesis call."""

    format: HeadlessFormat
    media_type: str
    duration_seconds: float
    file_size_bytes: int
    voice_id: str
    voice_name: str
    title: str
    saved_to_library: bool
    clip_id: str | None = None
    ephemeral_token: str | None = None
    expires_in_seconds: int | None = None
    audio_bytes: bytes | None = None


def resolve_voice(
    provider: TTSProvider,
    requested_voice: str | None,
    default_voice: str,
) -> VoiceInfo:
    """Resolve an exact voice ID, OpenAI alias, or friendly voice name."""
    raw = (requested_voice or "").strip()
    if not raw:
        voice = provider.get_voice(default_voice)
        if voice is None:
            raise JobValidationError(f"Default voice '{default_voice}' is unavailable.")
        return voice

    # 1. Exact Kokoro voice ID (e.g. "bm_lewis")
    direct = provider.get_voice(raw)
    if direct is not None:
        return direct

    lowered = raw.lower()
    # 2. Case-insensitive voice ID
    direct_lower = provider.get_voice(lowered)
    if direct_lower is not None:
        return direct_lower

    # 3. OpenAI alias (e.g. "alloy" -> "bm_lewis")
    aliased_id = VOICE_ALIASES.get(lowered)
    if aliased_id is not None:
        aliased = provider.get_voice(aliased_id)
        if aliased is not None:
            return aliased

    # 4. Friendly display name (e.g. "Lewis" -> "bm_lewis")
    for candidate in provider.list_voices():
        if candidate.name.lower() == lowered:
            return candidate

    raise JobValidationError(
        f"Unknown voice '{requested_voice}'. Call list_voices or GET /api/voices to see valid IDs."
    )


class HeadlessSynthesisService:
    """Executes synchronous TTS requests while sharing CPU concurrency limits."""

    def __init__(
        self,
        settings: Settings,
        repository: ClipRepository,
        provider: TTSProvider,
        ephemeral_store: EphemeralStore,
        semaphore: asyncio.Semaphore,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._provider = provider
        self._ephemeral = ephemeral_store
        self._semaphore = semaphore

    async def synthesize(
        self,
        *,
        text: str,
        voice: str | None = None,
        speed: float = 1.0,
        fmt: HeadlessFormat | None = None,
        title: str | None = None,
        save_to_library: bool = False,
        store_ephemeral: bool = False,
        return_bytes: bool = False,
    ) -> HeadlessSynthesisResult:
        """Synthesize text synchronously, saving to library, ephemeral store, or memory."""
        if not text or not text.strip():
            raise JobValidationError("Input text must not be empty.")
        if len(text) > self._settings.max_text_chars:
            raise JobValidationError(
                f"Text exceeds maximum allowed length of {self._settings.max_text_chars:,} characters."
            )
        if not 0.5 <= float(speed) <= 2.0:
            raise JobValidationError("Speed must be between 0.5 and 2.0.")

        resolved_voice = resolve_voice(
            self._provider, voice, self._settings.default_voice
        )

        resolved_fmt: HeadlessFormat = fmt or self._settings.default_format
        if resolved_fmt == "mp3" and not is_ffmpeg_available():
            if fmt is None:
                resolved_fmt = "wav"
            else:
                raise JobValidationError(
                    "MP3 output requires ffmpeg, which is unavailable on this server. Use 'wav' or 'pcm'."
                )

        if save_to_library and resolved_fmt == "pcm":
            raise JobValidationError(
                "Raw PCM output cannot be saved to the library; choose 'mp3' or 'wav'."
            )

        chunks = parse_markup_to_chunks(text, max_chars=self._settings.chunk_max_chars)
        if not chunks:
            raise JobValidationError("Text contains no speakable content.")

        display_text = strip_markup_for_display(text) or text
        resolved_title = (
            " ".join(title.split()).strip()
            if title and title.strip()
            else suggest_title(display_text)
        )

        async with self._semaphore:
            await asyncio.to_thread(self._provider.ensure_ready)

            segments: list[tuple[np.ndarray, int]] = []
            pauses: list[int] = []
            for chunk in chunks:
                chunk_speed = chunk.speed if chunk.speed is not None else float(speed)
                if chunk.has_phoneme_overrides:
                    samples, sr = await asyncio.to_thread(
                        self._provider.synthesize_spans,
                        chunk.spans,
                        resolved_voice.id,
                        chunk_speed,
                    )
                else:
                    samples, sr = await asyncio.to_thread(
                        self._provider.synthesize,
                        chunk.text,
                        resolved_voice.id,
                        chunk_speed,
                    )
                segments.append((samples, sr))
                pauses.append(chunk.pause_after_ms)

            leading_pause_ms = chunks[0].leading_pause_ms if chunks else 0
            stitched, sample_rate = await asyncio.to_thread(
                stitch_audio_segments,
                segments,
                pauses,
                leading_pause_ms=leading_pause_ms,
            )

        if resolved_fmt == "pcm":
            pcm_bytes = await asyncio.to_thread(float32_to_pcm16, stitched)
            duration_s = round(float(stitched.size) / float(sample_rate), 2)
            return HeadlessSynthesisResult(
                format="pcm",
                media_type="audio/pcm",
                duration_seconds=duration_s,
                file_size_bytes=len(pcm_bytes),
                voice_id=resolved_voice.id,
                voice_name=resolved_voice.name,
                title=resolved_title,
                saved_to_library=False,
                audio_bytes=pcm_bytes if return_bytes else None,
            )

        media_type = "audio/mpeg" if resolved_fmt == "mp3" else "audio/wav"

        if save_to_library:
            clip_id = uuid.uuid4().hex
            filename = f"{clip_id}.{resolved_fmt}"
            output_path = self._settings.audio_dir / filename

            def _save_lib() -> tuple[float, int, list[float]]:
                peaks = compute_waveform_peaks(stitched, num_bins=96)
                dur, size = save_audio(stitched, sample_rate, output_path, resolved_fmt)
                return dur, size, peaks

            duration_s, size_b, peaks = await asyncio.to_thread(_save_lib)
            record = ClipRecord(
                id=clip_id,
                title=resolved_title,
                text=text,
                excerpt=make_excerpt(display_text),
                voice_id=resolved_voice.id,
                voice_name=resolved_voice.name,
                speed=round(float(speed), 2),
                format=resolved_fmt,
                filename=filename,
                file_size_bytes=size_b,
                duration_seconds=duration_s,
                word_count=count_words(display_text),
                peaks=peaks,
                source_filename=None,
                created_at=utc_now_iso(),
            )
            self._repository.create_clip(record)
            payload_bytes = (
                await asyncio.to_thread(output_path.read_bytes) if return_bytes else None
            )
            return HeadlessSynthesisResult(
                format=resolved_fmt,
                media_type=media_type,
                duration_seconds=duration_s,
                file_size_bytes=size_b,
                voice_id=resolved_voice.id,
                voice_name=resolved_voice.name,
                title=resolved_title,
                saved_to_library=True,
                clip_id=clip_id,
                audio_bytes=payload_bytes,
            )

        if store_ephemeral:
            token = uuid.uuid4().hex
            filename = f"{token}.{resolved_fmt}"
            output_path = self._ephemeral.directory / filename
            duration_s, size_b = await asyncio.to_thread(
                save_audio, stitched, sample_rate, output_path, resolved_fmt
            )
            self._ephemeral.register(
                token=token,
                filename=filename,
                fmt=resolved_fmt,
                media_type=media_type,
                title=resolved_title,
                voice_id=resolved_voice.id,
                voice_name=resolved_voice.name,
                duration_seconds=duration_s,
                file_size_bytes=size_b,
            )
            payload_bytes = (
                await asyncio.to_thread(output_path.read_bytes) if return_bytes else None
            )
            return HeadlessSynthesisResult(
                format=resolved_fmt,
                media_type=media_type,
                duration_seconds=duration_s,
                file_size_bytes=size_b,
                voice_id=resolved_voice.id,
                voice_name=resolved_voice.name,
                title=resolved_title,
                saved_to_library=False,
                ephemeral_token=token,
                expires_in_seconds=self._ephemeral.ttl_seconds,
                audio_bytes=payload_bytes,
            )

        # Pure in-memory return without persisting to library or ephemeral directory.
        def _encode_temp() -> tuple[float, bytes]:
            with tempfile.TemporaryDirectory(dir=str(self._settings.ephemeral_dir)) as tmp:
                out = Path(tmp) / f"speech.{resolved_fmt}"
                dur, _ = save_audio(stitched, sample_rate, out, resolved_fmt)
                return dur, out.read_bytes()

        try:
            duration_s, raw_bytes = await asyncio.to_thread(_encode_temp)
        except AudioEncodingError:
            raise

        return HeadlessSynthesisResult(
            format=resolved_fmt,
            media_type=media_type,
            duration_seconds=duration_s,
            file_size_bytes=len(raw_bytes),
            voice_id=resolved_voice.id,
            voice_name=resolved_voice.name,
            title=resolved_title,
            saved_to_library=False,
            audio_bytes=raw_bytes,
        )
