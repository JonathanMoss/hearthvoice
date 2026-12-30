"""Unit tests for the TTL-managed EphemeralStore."""

from __future__ import annotations

import os
import time
from pathlib import Path

from app.ephemeral import EphemeralStore


def test_ephemeral_register_get_and_expiration(tmp_path: Path, monkeypatch) -> None:
    store = EphemeralStore(tmp_path / "eph", ttl_seconds=60)
    assert store.ttl_seconds == 60

    file_path = store.directory / "tok1.wav"
    file_path.write_bytes(b"RIFFdata")

    clip = store.register(
        token="tok1",
        filename="tok1.wav",
        fmt="wav",
        media_type="audio/wav",
        title="Agent Clip",
        voice_id="bm_lewis",
        voice_name="Lewis",
        duration_seconds=2.5,
        file_size_bytes=8,
    )
    assert clip.token == "tok1"
    found = store.get("tok1")
    assert found is not None
    assert found[0].title == "Agent Clip"
    assert found[1] == file_path.resolve()
    assert store.get("missing") is None

    # Advance monotonic clock past TTL and verify sweep removes file
    future = time.monotonic() + 120.0
    monkeypatch.setattr("app.ephemeral.time.monotonic", lambda: future)
    assert store.sweep_expired() == 1
    assert not file_path.exists()
    assert store.get("tok1") is None


def test_ephemeral_startup_cleans_stale_orphan_files(tmp_path: Path) -> None:
    eph_dir = tmp_path / "eph"
    eph_dir.mkdir()
    stale = eph_dir / "old.wav"
    fresh = eph_dir / "new.wav"
    stale.write_bytes(b"old")
    fresh.write_bytes(b"new")

    old_mtime = time.time() - 7200
    os.utime(stale, (old_mtime, old_mtime))

    stale_job_dir = eph_dir / "job_abandoned123"
    stale_job_dir.mkdir()
    (stale_job_dir / "000000.wav").write_bytes(b"RIFF")

    EphemeralStore(eph_dir, ttl_seconds=600)
    assert not stale.exists()
    assert not stale_job_dir.exists()
    assert fresh.exists()
