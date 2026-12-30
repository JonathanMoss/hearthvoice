"""Audio stitching, waveform peak generation, WAV writing, and MP3 encoding."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Literal

import numpy as np


class AudioEncodingError(RuntimeError):
    """Raised when audio assembly or encoding fails."""


def is_ffmpeg_available() -> bool:
    """Return True if the ffmpeg executable is available on PATH."""
    return shutil.which("ffmpeg") is not None


def stitch_audio_segments(
    segments: list[tuple[np.ndarray, int]],
    pauses_ms: list[int] | None = None,
    *,
    leading_pause_ms: int = 0,
) -> tuple[np.ndarray, int]:
    """Concatenate mono float32 audio segments with silence gaps and safe headroom."""
    if not segments:
        raise AudioEncodingError("Cannot stitch an empty list of audio segments.")

    if pauses_ms is not None and len(pauses_ms) != len(segments):
        raise ValueError("pauses_ms length must match segments length.")

    sample_rate = segments[0][1]
    if sample_rate <= 0:
        raise AudioEncodingError("Invalid sample rate.")

    pieces: list[np.ndarray] = []
    if leading_pause_ms > 0:
        lead_samples = int(round((leading_pause_ms / 1000.0) * sample_rate))
        if lead_samples > 0:
            pieces.append(np.zeros(lead_samples, dtype=np.float32))

    for idx, (samples, sr) in enumerate(segments):
        if sr != sample_rate:
            raise AudioEncodingError(
                f"Mismatched sample rates across segments: {sr} != {sample_rate}."
            )
        mono = np.asarray(samples, dtype=np.float32)
        if mono.ndim > 1:
            mono = mono.mean(axis=-1).astype(np.float32)
        pieces.append(mono)

        if pauses_ms is not None and pauses_ms[idx] > 0:
            silence_samples = int(round((pauses_ms[idx] / 1000.0) * sample_rate))
            if silence_samples > 0:
                pieces.append(np.zeros(silence_samples, dtype=np.float32))

    combined = np.concatenate(pieces) if len(pieces) > 1 else pieces[0].copy()

    # Prevent clipping while preserving natural dynamics.
    peak = float(np.max(np.abs(combined))) if combined.size > 0 else 0.0
    if peak > 0.95:
        combined = combined * (0.92 / peak)

    return np.clip(combined, -1.0, 1.0).astype(np.float32), sample_rate


def compute_waveform_peaks(samples: np.ndarray, num_bins: int = 96) -> list[float]:
    """Compute a normalized amplitude envelope for instant UI waveform rendering."""
    if num_bins <= 0:
        return []
    mono = np.asarray(samples, dtype=np.float32).reshape(-1)
    if mono.size == 0:
        return [0.05] * num_bins

    abs_samples = np.abs(mono)
    edges = np.linspace(0, abs_samples.size, num_bins + 1, dtype=int)
    raw_peaks: list[float] = []
    for i in range(num_bins):
        start, end = edges[i], edges[i + 1]
        if end <= start:
            raw_peaks.append(0.0)
        else:
            segment = abs_samples[start:end]
            # Blend RMS and peak for a balanced, visually appealing waveform.
            rms = float(np.sqrt(np.mean(segment * segment)))
            pk = float(np.max(segment))
            raw_peaks.append(0.6 * rms + 0.4 * pk)

    max_val = max(raw_peaks) if raw_peaks else 0.0
    if max_val <= 1e-6:
        return [0.05] * num_bins

    return [round(max(0.05, min(1.0, val / max_val)), 3) for val in raw_peaks]


def float32_to_pcm16(samples: np.ndarray) -> bytes:
    """Convert mono float32 audio in [-1.0, 1.0] to little-endian 16-bit PCM bytes."""
    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    int16 = (clipped * 32767.0).astype("<i2")
    return int16.tobytes()


def write_wav(samples: np.ndarray, sample_rate: int, output_path: Path) -> None:
    """Atomically write mono 16-bit PCM WAV audio to disk."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pcm_bytes = float32_to_pcm16(samples)

    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=".tmp_", suffix=".wav", dir=str(output_path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with wave.open(tmp_name, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm_bytes)
        tmp_path.replace(output_path)
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        raise AudioEncodingError(f"Failed to write WAV file: {exc}") from exc
    finally:
        # Close the raw file descriptor returned by mkstemp.
        try:
            import os

            os.close(tmp_fd)
        except OSError:
            pass


def encode_mp3_from_wav(wav_path: Path, mp3_path: Path, bitrate: str = "192k") -> None:
    """Encode a WAV file to MP3 using ffmpeg with atomic destination placement."""
    if not is_ffmpeg_available():
        raise AudioEncodingError(
            "MP3 encoding requires ffmpeg, which is not installed. Please choose WAV format."
        )

    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = mp3_path.with_name(f".tmp_{mp3_path.name}")
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(wav_path),
        "-codec:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        str(tmp_path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
        if result.returncode != 0:
            err = (result.stderr or "Unknown ffmpeg error").strip()
            raise AudioEncodingError(f"ffmpeg MP3 encoding failed: {err}")
        tmp_path.replace(mp3_path)
    except subprocess.TimeoutExpired as exc:
        tmp_path.unlink(missing_ok=True)
        raise AudioEncodingError("MP3 encoding timed out.") from exc
    except AudioEncodingError:
        tmp_path.unlink(missing_ok=True)
        raise
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        raise AudioEncodingError(f"Failed to execute ffmpeg: {exc}") from exc


def save_audio(
    samples: np.ndarray,
    sample_rate: int,
    output_path: Path,
    fmt: Literal["wav", "mp3"],
) -> tuple[float, int]:
    """Save audio in WAV or MP3 format and return (duration_seconds, file_size_bytes)."""
    duration_seconds = round(float(samples.size) / float(sample_rate), 2)

    if fmt == "wav":
        write_wav(samples, sample_rate, output_path)
        return duration_seconds, output_path.stat().st_size

    if fmt == "mp3":
        with tempfile.TemporaryDirectory(dir=str(output_path.parent)) as tmp_dir:
            tmp_wav = Path(tmp_dir) / "source.wav"
            write_wav(samples, sample_rate, tmp_wav)
            encode_mp3_from_wav(tmp_wav, output_path)
        return duration_seconds, output_path.stat().st_size

    raise AudioEncodingError(f"Unsupported audio format: {fmt}")


def save_audio_from_wav_chunks(
    chunk_wav_paths: list[Path],
    output_path: Path,
    fmt: Literal["wav", "mp3"],
    *,
    num_peaks: int = 96,
) -> tuple[float, int, list[float]]:
    """Stitch per-chunk WAV files with low memory usage and save final WAV/MP3.

    Returns (duration_seconds, file_size_bytes, waveform_peaks).
    """
    if not chunk_wav_paths:
        raise AudioEncodingError("Cannot stitch an empty list of WAV chunks.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    total_frames = 0
    sample_rate = 0
    # Downsample each chunk into ~256 amplitude samples for lightweight peak calculation.
    envelope_parts: list[np.ndarray] = []

    with tempfile.TemporaryDirectory(dir=str(output_path.parent)) as tmp_dir:
        stitched_wav = Path(tmp_dir) / "stitched.wav"
        with wave.open(str(stitched_wav), "wb") as out_wf:
            out_wf.setnchannels(1)
            out_wf.setsampwidth(2)

            for idx, chunk_path in enumerate(chunk_wav_paths):
                with wave.open(str(chunk_path), "rb") as in_wf:
                    sr = in_wf.getframerate()
                    if idx == 0:
                        sample_rate = sr
                        out_wf.setframerate(sample_rate)
                    elif sr != sample_rate:
                        raise AudioEncodingError(
                            f"Mismatched sample rates across chunks: {sr} != {sample_rate}."
                        )
                    frames = in_wf.readframes(in_wf.getnframes())
                    out_wf.writeframes(frames)
                    n_frames = len(frames) // 2
                    total_frames += n_frames

                    if n_frames > 0:
                        pcm = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32767.0
                        # Keep compact per-chunk envelope so peak computation stays O(1) RAM.
                        stride = max(1, n_frames // 64)
                        trimmed = pcm[: (n_frames // stride) * stride].reshape(-1, stride)
                        envelope_parts.append(np.max(np.abs(trimmed), axis=1))

        if sample_rate <= 0:
            raise AudioEncodingError("Invalid sample rate in stitched chunks.")

        duration_seconds = round(float(total_frames) / float(sample_rate), 2)
        envelope = (
            np.concatenate(envelope_parts)
            if envelope_parts
            else np.array([], dtype=np.float32)
        )
        peaks = compute_waveform_peaks(envelope, num_bins=num_peaks)

        if fmt == "wav":
            stitched_wav.replace(output_path)
            return duration_seconds, output_path.stat().st_size, peaks

        if fmt == "mp3":
            encode_mp3_from_wav(stitched_wav, output_path)
            return duration_seconds, output_path.stat().st_size, peaks

        raise AudioEncodingError(f"Unsupported audio format: {fmt}")
