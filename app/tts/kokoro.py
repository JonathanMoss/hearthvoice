"""Kokoro-82M ONNX CPU text-to-speech provider with automatic model caching."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from app.config import Settings
from app.markup import PhonemeSpan
from app.tts.base import EngineStatus, TTSProvider, TTSProviderError

logger = logging.getLogger(__name__)
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?])")


class KokoroONNXProvider(TTSProvider):
    """Local CPU neural TTS powered by kokoro-onnx."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._kokoro: Any | None = None
        self._state: str = "not_downloaded"
        self._detail: str = "Model files have not been downloaded yet."
        self._refresh_initial_state()

    @property
    def name(self) -> str:
        return "kokoro-onnx"

    @property
    def model_path(self) -> Path:
        return self._settings.models_dir / self._settings.kokoro_model_filename

    @property
    def voices_path(self) -> Path:
        return self._settings.models_dir / self._settings.kokoro_voices_filename

    def _models_present(self) -> bool:
        return (
            self.model_path.is_file()
            and self.model_path.stat().st_size > 0
            and self.voices_path.is_file()
            and self.voices_path.stat().st_size > 0
        )

    def _refresh_initial_state(self) -> None:
        if self._models_present():
            self._state = "ready"
            self._detail = "Kokoro ONNX model cached and ready on CPU."
        else:
            self._state = "not_downloaded"
            self._detail = (
                "Kokoro ONNX model (~350 MB) will download automatically on first use."
                if self._settings.auto_download_models
                else "Kokoro ONNX model files missing from models directory."
            )

    def status(self) -> EngineStatus:
        with self._lock:
            return EngineStatus(
                engine=self.name,
                state=self._state,  # type: ignore[arg-type]
                detail=self._detail,
            )

    def _download_file(self, url: str, destination: Path, label: str) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        part_path = destination.with_name(f"{destination.name}.part")
        logger.info("Downloading %s from %s", label, url)
        try:
            with httpx.stream(
                "GET",
                url,
                follow_redirects=True,
                timeout=httpx.Timeout(connect=30.0, read=120.0, write=30.0, pool=30.0),
            ) as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length") or 0)
                downloaded = 0
                with part_path.open("wb") as fh:
                    for chunk in response.iter_bytes(chunk_size=1024 * 256):
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = int((downloaded / total) * 100)
                            self._detail = f"Downloading {label} ({pct}%)..."
            part_path.replace(destination)
            logger.info("Finished downloading %s (%d bytes)", label, destination.stat().st_size)
        except Exception as exc:
            part_path.unlink(missing_ok=True)
            raise TTSProviderError(f"Failed to download {label}: {exc}") from exc

    def _ensure_models_downloaded(self) -> None:
        if self._models_present():
            return

        if not self._settings.auto_download_models:
            self._state = "error"
            self._detail = (
                f"Model files not found at {self._settings.models_dir} and auto-download is disabled."
            )
            raise TTSProviderError(self._detail)

        self._state = "downloading"
        self._detail = "Downloading Kokoro ONNX voice model (~350 MB)..."
        try:
            if not self.model_path.is_file() or self.model_path.stat().st_size == 0:
                self._download_file(
                    self._settings.kokoro_model_url,
                    self.model_path,
                    "Kokoro model",
                )
            if not self.voices_path.is_file() or self.voices_path.stat().st_size == 0:
                self._download_file(
                    self._settings.kokoro_voices_url,
                    self.voices_path,
                    "Kokoro voices",
                )
        except Exception as exc:
            self._state = "error"
            self._detail = str(exc)
            raise

    def ensure_ready(self) -> None:
        with self._lock:
            if self._kokoro is not None:
                return
            self._ensure_models_downloaded()
            try:
                from kokoro_onnx import Kokoro
            except ImportError as exc:
                self._state = "error"
                self._detail = "kokoro-onnx package is not installed in this environment."
                raise TTSProviderError(self._detail) from exc

            try:
                if hasattr(Kokoro, "from_session"):
                    import onnxruntime as ort

                    sess_options = ort.SessionOptions()
                    sess_options.intra_op_num_threads = self._settings.onnx_threads
                    sess_options.inter_op_num_threads = 1
                    sess_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                    spin = "1" if self._settings.onnx_allow_spinning else "0"
                    sess_options.add_session_config_entry(
                        "session.intra_op.allow_spinning", spin
                    )
                    sess_options.add_session_config_entry(
                        "session.inter_op.allow_spinning", spin
                    )
                    session = ort.InferenceSession(
                        str(self.model_path),
                        sess_options=sess_options,
                        providers=["CPUExecutionProvider"],
                    )
                    self._kokoro = Kokoro.from_session(session, str(self.voices_path))
                else:
                    self._kokoro = Kokoro(str(self.model_path), str(self.voices_path))

                self._state = "ready"
                self._detail = (
                    f"Kokoro ONNX engine loaded on CPU ({self._settings.onnx_threads} thread"
                    f"{'' if self._settings.onnx_threads == 1 else 's'})."
                )
            except Exception as exc:
                self._state = "error"
                self._detail = f"Failed to initialize Kokoro ONNX: {exc}"
                raise TTSProviderError(self._detail) from exc

    def synthesize(
        self,
        text: str,
        voice_id: str,
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        voice = self.get_voice(voice_id)
        if voice is None:
            raise TTSProviderError(f"Unknown voice '{voice_id}'.")

        self.ensure_ready()
        assert self._kokoro is not None

        try:
            samples, sample_rate = self._kokoro.create(
                text,
                voice=voice.id,
                speed=float(speed),
                lang=voice.lang,
            )
            return np.asarray(samples, dtype=np.float32), int(sample_rate)
        except Exception as exc:
            raise TTSProviderError(f"Kokoro synthesis failed: {exc}") from exc

    def synthesize_spans(
        self,
        spans: Sequence[PhonemeSpan],
        voice_id: str,
        speed: float = 1.0,
    ) -> tuple[np.ndarray, int]:
        if not any(span.is_phonemes for span in spans):
            return super().synthesize_spans(spans, voice_id, speed)

        voice = self.get_voice(voice_id)
        if voice is None:
            raise TTSProviderError(f"Unknown voice '{voice_id}'.")

        self.ensure_ready()
        assert self._kokoro is not None

        parts: list[str] = []
        for span in spans:
            if span.is_phonemes:
                ipa = span.text.strip()
                if ipa:
                    parts.append(ipa)
            else:
                raw = span.text.strip()
                if not raw:
                    continue
                phonemized = self._kokoro.tokenizer.phonemize(raw, voice.lang).strip()
                if phonemized:
                    parts.append(phonemized)

        combined_phonemes = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", " ".join(parts)).strip()
        if not combined_phonemes:
            raise TTSProviderError("Pronunciation override produced no phonemes.")

        try:
            samples, sample_rate = self._kokoro.create(
                combined_phonemes,
                voice=voice.id,
                speed=float(speed),
                lang=voice.lang,
                is_phonemes=True,
            )
            return np.asarray(samples, dtype=np.float32), int(sample_rate)
        except Exception as exc:
            raise TTSProviderError(f"Kokoro phoneme synthesis failed: {exc}") from exc
