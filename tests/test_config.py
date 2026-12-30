"""Unit tests for application configuration parsing."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings


def test_settings_defaults_and_directories(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path / "hv")
    cfg.ensure_directories()

    assert cfg.audio_dir.is_dir()
    assert cfg.models_dir.is_dir()
    assert cfg.previews_dir.is_dir()
    assert cfg.db_path == tmp_path / "hv" / "hearthvoice.db"


def test_settings_from_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HEARTHVOICE_APP_NAME", "FamilyVoice")
    monkeypatch.setenv("HEARTHVOICE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HEARTHVOICE_TTS_ENGINE", "mock")
    monkeypatch.setenv("HEARTHVOICE_AUTO_DOWNLOAD_MODELS", "false")
    monkeypatch.setenv("HEARTHVOICE_MAX_TEXT_CHARS", "12000")
    monkeypatch.setenv("HEARTHVOICE_MAX_UPLOAD_MB", "4")
    monkeypatch.setenv("HEARTHVOICE_MAX_CONCURRENT_JOBS", "2")
    monkeypatch.setenv("HEARTHVOICE_ONNX_THREADS", "3")
    monkeypatch.setenv("HEARTHVOICE_ONNX_ALLOW_SPINNING", "true")
    monkeypatch.setenv("HEARTHVOICE_CHUNK_MAX_CHARS", "240")
    monkeypatch.setenv("HEARTHVOICE_DEFAULT_VOICE", "bf_emma")
    monkeypatch.setenv("HEARTHVOICE_DEFAULT_FORMAT", "wav")
    monkeypatch.setenv("HEARTHVOICE_LOG_LEVEL", "debug")

    cfg = Settings.from_env()
    assert cfg.app_name == "FamilyVoice"
    assert cfg.data_dir == tmp_path
    assert cfg.tts_engine == "mock"
    assert cfg.auto_download_models is False
    assert cfg.max_text_chars == 12000
    assert cfg.max_upload_bytes == 4 * 1024 * 1024
    assert cfg.max_concurrent_jobs == 2
    assert cfg.onnx_threads == 3
    assert cfg.onnx_allow_spinning is True
    assert cfg.chunk_max_chars == 240
    assert cfg.default_voice == "bf_emma"
    assert cfg.default_format == "wav"
    assert cfg.log_level == "DEBUG"


def test_settings_from_env_invalid_values_fallback(monkeypatch) -> None:
    monkeypatch.setenv("HEARTHVOICE_TTS_ENGINE", "unknown")
    monkeypatch.setenv("HEARTHVOICE_DEFAULT_FORMAT", "ogg")
    monkeypatch.setenv("HEARTHVOICE_AUTO_DOWNLOAD_MODELS", "maybe")
    monkeypatch.setenv("HEARTHVOICE_MAX_TEXT_CHARS", "not-a-number")
    monkeypatch.setenv("HEARTHVOICE_MAX_CONCURRENT_JOBS", "0")

    cfg = Settings.from_env()
    assert cfg.tts_engine == "kokoro"
    assert cfg.default_format == "mp3"
    assert cfg.auto_download_models is True
    assert cfg.max_text_chars == 200_000
    assert cfg.max_concurrent_jobs == 1
