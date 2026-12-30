"""Unit tests for MockTTSProvider, KokoroONNXProvider, and provider factory."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.tts import KokoroONNXProvider, MockTTSProvider, TTSProviderError, create_tts_provider


def test_mock_provider_synthesizes_deterministic_audio() -> None:
    provider = MockTTSProvider(sample_rate=24000)
    assert provider.name == "mock"
    assert provider.status().state == "ready"
    assert len(provider.list_voices()) >= 15

    slow_samples, sr = provider.synthesize("Hello family at home today", "af_heart", speed=0.8)
    fast_samples, sr2 = provider.synthesize("Hello family at home today", "af_heart", speed=1.6)
    assert sr == sr2 == 24000
    assert slow_samples.size > fast_samples.size
    assert float(np.max(np.abs(slow_samples))) <= 1.0

    with pytest.raises(TTSProviderError, match="Unknown voice"):
        provider.synthesize("Hello", "nonexistent_voice")


def test_provider_factory(tmp_path: Path) -> None:
    mock_cfg = Settings(data_dir=tmp_path, tts_engine="mock")
    kokoro_cfg = Settings(data_dir=tmp_path, tts_engine="kokoro")
    assert isinstance(create_tts_provider(mock_cfg), MockTTSProvider)
    assert isinstance(create_tts_provider(kokoro_cfg), KokoroONNXProvider)


def test_kokoro_provider_missing_models_without_autodownload(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, tts_engine="kokoro", auto_download_models=False)
    cfg.ensure_directories()
    provider = KokoroONNXProvider(cfg)

    assert provider.status().state == "not_downloaded"
    with pytest.raises(TTSProviderError, match="auto-download is disabled"):
        provider.ensure_ready()
    assert provider.status().state == "error"


def test_kokoro_provider_autodownload_and_synthesis(monkeypatch, tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, tts_engine="kokoro", auto_download_models=True)
    cfg.ensure_directories()
    provider = KokoroONNXProvider(cfg)

    # Fake httpx.stream for deterministic offline model download
    class FakeResponse:
        headers = {"content-length": "10"}

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self, chunk_size: int = 1024):
            yield b"0123456789"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("app.tts.kokoro.httpx.stream", lambda *a, **kw: FakeResponse())

    # Inject a fake kokoro_onnx module
    calls: list[dict] = []

    class FakeTokenizer:
        def phonemize(self, text: str, lang: str) -> str:
            return f"ph({text}:{lang})"

    class FakeKokoro:
        def __init__(self, model_path: str, voices_path: str) -> None:
            self.model_path = model_path
            self.voices_path = voices_path
            self.tokenizer = FakeTokenizer()

        def create(
            self,
            text: str,
            voice: str,
            speed: float,
            lang: str,
            is_phonemes: bool = False,
        ):
            calls.append(
                {
                    "text": text,
                    "voice": voice,
                    "speed": speed,
                    "lang": lang,
                    "is_phonemes": is_phonemes,
                }
            )
            return np.ones(1200, dtype=np.float32) * 0.25, 24000

    fake_module = types.ModuleType("kokoro_onnx")
    fake_module.Kokoro = FakeKokoro  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "kokoro_onnx", fake_module)

    samples, sr = provider.synthesize("Cheerio!", "bf_emma", speed=1.15)
    assert sr == 24000
    assert samples.size == 1200
    assert provider.status().state == "ready"
    assert provider.model_path.read_bytes() == b"0123456789"
    assert provider.voices_path.read_bytes() == b"0123456789"
    assert calls == [
        {
            "text": "Cheerio!",
            "voice": "bf_emma",
            "speed": 1.15,
            "lang": "en-gb",
            "is_phonemes": False,
        }
    ]

    # Seamless inline IPA spans call create(..., is_phonemes=True)
    from app.markup import PhonemeSpan

    spans = (
        PhonemeSpan("Hello ", is_phonemes=False),
        PhonemeSpan("kəkˈɔːɹoʊ", is_phonemes=True),
        PhonemeSpan(", friend!", is_phonemes=False),
    )
    samples2, sr2 = provider.synthesize_spans(spans, "af_heart", speed=1.0)
    assert sr2 == 24000 and samples2.size == 1200
    assert calls[-1] == {
        "text": "ph(Hello:en-us) kəkˈɔːɹoʊ ph(, friend!:en-us)",
        "voice": "af_heart",
        "speed": 1.0,
        "lang": "en-us",
        "is_phonemes": True,
    }

    with pytest.raises(TTSProviderError, match="Unknown voice"):
        provider.synthesize("Hi", "invalid_id")


def test_kokoro_provider_configures_onnx_session_threads_and_no_spinning(
    monkeypatch, tmp_path: Path
) -> None:
    cfg = Settings(
        data_dir=tmp_path,
        tts_engine="kokoro",
        auto_download_models=False,
        onnx_threads=2,
        onnx_allow_spinning=False,
    )
    cfg.ensure_directories()
    (cfg.models_dir / cfg.kokoro_model_filename).write_bytes(b"fake-onnx")
    (cfg.models_dir / cfg.kokoro_voices_filename).write_bytes(b"fake-voices")

    captured: dict = {}

    class FakeExecutionMode:
        ORT_SEQUENTIAL = "sequential"

    class FakeSessionOptions:
        def __init__(self) -> None:
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0
            self.execution_mode = None
            self.config_entries: dict[str, str] = {}

        def add_session_config_entry(self, key: str, value: str) -> None:
            self.config_entries[key] = value

    class FakeInferenceSession:
        def __init__(self, model_path: str, sess_options=None, providers=None) -> None:
            captured["model_path"] = model_path
            captured["sess_options"] = sess_options
            captured["providers"] = providers

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.ExecutionMode = FakeExecutionMode  # type: ignore[attr-defined]
    fake_ort.SessionOptions = FakeSessionOptions  # type: ignore[attr-defined]
    fake_ort.InferenceSession = FakeInferenceSession  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    class FakeKokoroWithFromSession:
        @classmethod
        def from_session(cls, session, voices_path: str):
            captured["session"] = session
            captured["voices_path"] = voices_path
            return cls()

    fake_kokoro_mod = types.ModuleType("kokoro_onnx")
    fake_kokoro_mod.Kokoro = FakeKokoroWithFromSession  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "kokoro_onnx", fake_kokoro_mod)

    provider = KokoroONNXProvider(cfg)
    provider.ensure_ready()

    opts = captured["sess_options"]
    assert opts.intra_op_num_threads == 2
    assert opts.inter_op_num_threads == 1
    assert opts.execution_mode == "sequential"
    assert opts.config_entries["session.intra_op.allow_spinning"] == "0"
    assert opts.config_entries["session.inter_op.allow_spinning"] == "0"
    assert captured["providers"] == ["CPUExecutionProvider"]
    assert "2 threads" in provider.status().detail
