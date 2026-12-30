"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

EngineType = Literal["kokoro", "mock"]
FormatType = Literal["mp3", "wav"]

DEFAULT_KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/kokoro-v1.0.onnx"
)
DEFAULT_KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/voices-v1.0.bin"
)


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_int(value: str | None, default: int, *, minimum: int = 1) -> int:
    if value is None:
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return max(minimum, parsed)


@dataclass(frozen=True)
class Settings:
    """Immutable application settings."""

    app_name: str = "HearthVoice"
    data_dir: Path = Path("./data")
    tts_engine: EngineType = "kokoro"
    kokoro_model_url: str = DEFAULT_KOKORO_MODEL_URL
    kokoro_voices_url: str = DEFAULT_KOKORO_VOICES_URL
    kokoro_model_filename: str = "kokoro-v1.0.onnx"
    kokoro_voices_filename: str = "voices-v1.0.bin"
    auto_download_models: bool = True
    max_text_chars: int = 200_000
    max_upload_bytes: int = 10 * 1024 * 1024
    max_concurrent_jobs: int = 1
    onnx_threads: int = 2
    onnx_allow_spinning: bool = False
    chunk_max_chars: int = 320
    default_voice: str = "bm_lewis"
    default_format: FormatType = "mp3"
    default_speed: float = 1.0
    ephemeral_ttl_seconds: int = 3600
    public_url: str | None = None
    log_level: str = "INFO"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def previews_dir(self) -> Path:
        return self.data_dir / "previews"

    @property
    def ephemeral_dir(self) -> Path:
        return self.data_dir / "ephemeral"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "hearthvoice.db"

    def ensure_directories(self) -> None:
        """Create required persistent storage directories."""
        for directory in (
            self.data_dir,
            self.audio_dir,
            self.models_dir,
            self.previews_dir,
            self.ephemeral_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from environment variables with safe defaults."""
        raw_engine = os.getenv("HEARTHVOICE_TTS_ENGINE", "kokoro").strip().lower()
        tts_engine: EngineType = "mock" if raw_engine == "mock" else "kokoro"

        raw_fmt = os.getenv("HEARTHVOICE_DEFAULT_FORMAT", "mp3").strip().lower()
        default_format: FormatType = "wav" if raw_fmt == "wav" else "mp3"

        upload_mb = _parse_int(os.getenv("HEARTHVOICE_MAX_UPLOAD_MB"), 10, minimum=1)

        return cls(
            app_name=os.getenv("HEARTHVOICE_APP_NAME", "HearthVoice").strip()
            or "HearthVoice",
            data_dir=Path(os.getenv("HEARTHVOICE_DATA_DIR", "./data")),
            tts_engine=tts_engine,
            kokoro_model_url=os.getenv(
                "HEARTHVOICE_KOKORO_MODEL_URL", DEFAULT_KOKORO_MODEL_URL
            ).strip(),
            kokoro_voices_url=os.getenv(
                "HEARTHVOICE_KOKORO_VOICES_URL", DEFAULT_KOKORO_VOICES_URL
            ).strip(),
            kokoro_model_filename=os.getenv(
                "HEARTHVOICE_KOKORO_MODEL_FILENAME", "kokoro-v1.0.onnx"
            ).strip(),
            kokoro_voices_filename=os.getenv(
                "HEARTHVOICE_KOKORO_VOICES_FILENAME", "voices-v1.0.bin"
            ).strip(),
            auto_download_models=_parse_bool(
                os.getenv("HEARTHVOICE_AUTO_DOWNLOAD_MODELS"), True
            ),
            max_text_chars=_parse_int(
                os.getenv("HEARTHVOICE_MAX_TEXT_CHARS"), 200_000, minimum=500
            ),
            max_upload_bytes=upload_mb * 1024 * 1024,
            max_concurrent_jobs=_parse_int(
                os.getenv("HEARTHVOICE_MAX_CONCURRENT_JOBS"), 1, minimum=1
            ),
            onnx_threads=_parse_int(
                os.getenv("HEARTHVOICE_ONNX_THREADS") or os.getenv("OMP_NUM_THREADS"),
                2,
                minimum=1,
            ),
            onnx_allow_spinning=_parse_bool(
                os.getenv("HEARTHVOICE_ONNX_ALLOW_SPINNING"), False
            ),
            chunk_max_chars=_parse_int(
                os.getenv("HEARTHVOICE_CHUNK_MAX_CHARS"), 320, minimum=80
            ),
            default_voice=os.getenv("HEARTHVOICE_DEFAULT_VOICE", "bm_lewis").strip()
            or "bm_lewis",
            default_format=default_format,
            ephemeral_ttl_seconds=_parse_int(
                os.getenv("HEARTHVOICE_EPHEMERAL_TTL_SECONDS"), 3600, minimum=60
            ),
            public_url=(os.getenv("HEARTHVOICE_PUBLIC_URL") or "").strip().rstrip("/")
            or None,
            log_level=os.getenv("HEARTHVOICE_LOG_LEVEL", "INFO").strip().upper(),
        )
