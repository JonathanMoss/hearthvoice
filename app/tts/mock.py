"""Deterministic, lightweight mock TTS provider for unit tests and offline demos."""

from __future__ import annotations

import hashlib
import time

import numpy as np

from app.tts.base import EngineStatus, TTSProvider, TTSProviderError


class MockTTSProvider(TTSProvider):
    """Generates clean, voice-distinct harmonic PCM audio without external weights."""

    def __init__(self, *, sample_rate: int = 24000, chunk_delay_s: float = 0.0) -> None:
        self._sample_rate = sample_rate
        self._chunk_delay_s = chunk_delay_s

    @property
    def name(self) -> str:
        return "mock"

    def status(self) -> EngineStatus:
        return EngineStatus(
            engine=self.name,
            state="ready",
            detail="Mock synthesis engine ready (deterministic audio tones).",
        )

    def ensure_ready(self) -> None:
        return None

    def synthesize(
        self,
        text: str,
        voice_id: str,
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        voice = self.get_voice(voice_id)
        if voice is None:
            raise TTSProviderError(f"Unknown voice '{voice_id}'.")

        if self._chunk_delay_s > 0:
            time.sleep(self._chunk_delay_s)

        # Derive a pleasant fundamental frequency per voice ID.
        digest = hashlib.sha256(voice_id.encode("utf-8")).digest()
        base_hz = 190.0 + (digest[0] % 180)
        if voice.gender == "female":
            base_hz += 70.0

        word_count = max(1, len(text.split()))
        duration_s = max(0.18, min(2.5, (word_count * 0.09) / max(0.5, speed)))
        num_samples = max(1, int(self._sample_rate * duration_s))

        t = np.linspace(0.0, duration_s, num_samples, endpoint=False, dtype=np.float32)
        # Gentle speech-like amplitude modulation + harmonic tone.
        syllable_env = 0.55 + 0.45 * np.sin(2.0 * np.pi * 4.5 * t)
        signal = (
            0.35 * np.sin(2.0 * np.pi * base_hz * t)
            + 0.12 * np.sin(2.0 * np.pi * (base_hz * 1.5) * t)
        ) * syllable_env

        # Soft fade-in and fade-out to avoid clicks.
        fade = min(num_samples // 8, int(self._sample_rate * 0.02))
        if fade > 1:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            signal[:fade] *= ramp
            signal[-fade:] *= ramp[::-1]

        return signal.astype(np.float32), self._sample_rate
