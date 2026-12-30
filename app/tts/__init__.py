"""Text-to-Speech provider abstractions and factory."""

from __future__ import annotations

from app.config import Settings
from app.tts.base import EngineStatus, TTSProvider, TTSProviderError, VoiceInfo
from app.tts.kokoro import KokoroONNXProvider
from app.tts.mock import MockTTSProvider


def create_tts_provider(settings: Settings) -> TTSProvider:
    """Instantiate the configured TTS provider."""
    if settings.tts_engine == "mock":
        return MockTTSProvider()
    return KokoroONNXProvider(settings)


__all__ = [
    "EngineStatus",
    "KokoroONNXProvider",
    "MockTTSProvider",
    "TTSProvider",
    "TTSProviderError",
    "VoiceInfo",
    "create_tts_provider",
]
