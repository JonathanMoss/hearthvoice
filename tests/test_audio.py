"""Unit tests for audio stitching, waveform peaks, WAV output, and MP3 encoding."""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from app.audio import (
    AudioEncodingError,
    compute_waveform_peaks,
    encode_mp3_from_wav,
    save_audio,
    save_audio_from_wav_chunks,
    stitch_audio_segments,
    write_wav,
)


def test_stitch_audio_segments_inserts_pauses_and_normalizes() -> None:
    sr = 24000
    seg1 = np.full(2400, 1.4, dtype=np.float32)  # exceeds 0.95 -> triggers headroom scaling
    seg2 = np.zeros((1200, 2), dtype=np.float32)  # stereo -> downmixed to mono
    stitched, out_sr = stitch_audio_segments([(seg1, sr), (seg2, sr)], pauses_ms=[100, 0])

    assert out_sr == sr
    assert stitched.ndim == 1
    assert stitched.size == 2400 + 2400 + 1200
    assert float(np.max(np.abs(stitched))) == pytest.approx(0.92, abs=1e-3)


def test_stitch_audio_segments_errors() -> None:
    with pytest.raises(AudioEncodingError):
        stitch_audio_segments([])

    seg = np.zeros(100, dtype=np.float32)
    with pytest.raises(ValueError):
        stitch_audio_segments([(seg, 24000)], pauses_ms=[0, 100])

    with pytest.raises(AudioEncodingError, match="Mismatched sample rates"):
        stitch_audio_segments([(seg, 24000), (seg, 16000)])


def test_compute_waveform_peaks() -> None:
    t = np.linspace(0, 1, 4800, dtype=np.float32)
    signal = np.sin(2 * np.pi * 440 * t) * t  # ramp up
    peaks = compute_waveform_peaks(signal, num_bins=32)

    assert len(peaks) == 32
    assert all(0.05 <= p <= 1.0 for p in peaks)
    assert peaks[-1] > peaks[0]
    assert compute_waveform_peaks(np.array([], dtype=np.float32), num_bins=8) == [0.05] * 8
    assert compute_waveform_peaks(np.zeros(100, dtype=np.float32), num_bins=4) == [0.05] * 4
    assert compute_waveform_peaks(signal, num_bins=0) == []


def test_write_and_save_wav(tmp_path: Path) -> None:
    sr = 24000
    samples = np.sin(np.linspace(0, 10, sr // 2, dtype=np.float32)) * 0.5
    out = tmp_path / "sample.wav"

    duration, size = save_audio(samples, sr, out, "wav")
    assert duration == pytest.approx(0.5, abs=0.01)
    assert size > 44
    assert out.is_file()

    with wave.open(str(out), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == sr
        assert wf.getnframes() == sr // 2


def test_encode_mp3_handles_missing_and_mocked_ffmpeg(monkeypatch, tmp_path: Path) -> None:
    wav_path = tmp_path / "in.wav"
    mp3_path = tmp_path / "out.mp3"
    write_wav(np.zeros(2400, dtype=np.float32), 24000, wav_path)

    # Missing ffmpeg
    monkeypatch.setattr("app.audio.is_ffmpeg_available", lambda: False)
    with pytest.raises(AudioEncodingError, match="ffmpeg"):
        encode_mp3_from_wav(wav_path, mp3_path)

    # Mocked successful ffmpeg call
    monkeypatch.setattr("app.audio.is_ffmpeg_available", lambda: True)

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"ID3fake-mp3-payload")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("app.audio.subprocess.run", fake_run)
    duration, size = save_audio(np.zeros(2400, dtype=np.float32), 24000, mp3_path, "mp3")
    assert duration == pytest.approx(0.1, abs=0.01)
    assert size == len(b"ID3fake-mp3-payload")
    assert mp3_path.read_bytes() == b"ID3fake-mp3-payload"

    # Mocked failed ffmpeg call
    def fake_fail(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="encoder error")

    monkeypatch.setattr("app.audio.subprocess.run", fake_fail)
    with pytest.raises(AudioEncodingError, match="encoder error"):
        encode_mp3_from_wav(wav_path, tmp_path / "fail.mp3")

    # Unsupported format
    with pytest.raises(AudioEncodingError, match="Unsupported"):
        save_audio(np.zeros(100, dtype=np.float32), 24000, tmp_path / "x.ogg", "ogg")  # type: ignore[arg-type]


def test_save_audio_from_wav_chunks_stitches_and_computes_peaks(tmp_path: Path) -> None:
    c1 = tmp_path / "000000.wav"
    c2 = tmp_path / "000001.wav"
    write_wav(np.sin(np.linspace(0, 20, 4800, dtype=np.float32)) * 0.4, 24000, c1)
    write_wav(np.sin(np.linspace(0, 20, 7200, dtype=np.float32)) * 0.7, 24000, c2)

    out_wav = tmp_path / "final.wav"
    dur, size, peaks = save_audio_from_wav_chunks([c1, c2], out_wav, "wav")
    assert dur == pytest.approx(0.5, abs=0.01)
    assert size > 44
    assert len(peaks) == 96
    assert out_wav.is_file()

    # Empty chunk list raises error
    with pytest.raises(AudioEncodingError):
        save_audio_from_wav_chunks([], tmp_path / "empty.wav", "wav")

    # Mismatched sample rates raise error
    c3 = tmp_path / "other_sr.wav"
    write_wav(np.zeros(1600, dtype=np.float32), 16000, c3)
    with pytest.raises(AudioEncodingError, match="Mismatched sample rates"):
        save_audio_from_wav_chunks([c1, c3], tmp_path / "bad.wav", "wav")
