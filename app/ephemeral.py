"""TTL-managed ephemeral audio storage for headless API and MCP synthesis."""

from __future__ import annotations

import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EphemeralClip:
    """Metadata for a temporary, non-library audio clip."""

    token: str
    filename: str
    format: str
    media_type: str
    title: str
    voice_id: str
    voice_name: str
    duration_seconds: float
    file_size_bytes: int
    created_at_monotonic: float
    expires_at_monotonic: float


class EphemeralStore:
    """Manages short-lived audio files on disk without cluttering the family library."""

    def __init__(self, directory: Path, *, ttl_seconds: int = 3600) -> None:
        self._dir = directory
        self._ttl_seconds = max(60, ttl_seconds)
        self._lock = threading.RLock()
        self._items: dict[str, EphemeralClip] = {}
        self._dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_stale_files_on_disk()

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    @property
    def directory(self) -> Path:
        return self._dir

    def _cleanup_stale_files_on_disk(self) -> None:
        """Remove orphan ephemeral files and stale job chunk directories on startup."""
        cutoff = time.time() - self._ttl_seconds
        for path in self._dir.iterdir():
            try:
                if path.is_dir() and path.name.startswith("job_"):
                    shutil.rmtree(path, ignore_errors=True)
                elif path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
            except OSError:
                continue

    def sweep_expired(self) -> int:
        """Delete expired clips from memory and disk, returning count removed."""
        now = time.monotonic()
        removed = 0
        with self._lock:
            expired_tokens = [
                token
                for token, clip in self._items.items()
                if clip.expires_at_monotonic <= now
            ]
            for token in expired_tokens:
                clip = self._items.pop(token, None)
                if clip is not None:
                    (self._dir / clip.filename).unlink(missing_ok=True)
                    removed += 1
        return removed

    def register(
        self,
        *,
        token: str,
        filename: str,
        fmt: str,
        media_type: str,
        title: str,
        voice_id: str,
        voice_name: str,
        duration_seconds: float,
        file_size_bytes: int,
    ) -> EphemeralClip:
        """Record a newly created ephemeral clip and prune expired ones."""
        self.sweep_expired()
        now = time.monotonic()
        clip = EphemeralClip(
            token=token,
            filename=filename,
            format=fmt,
            media_type=media_type,
            title=title,
            voice_id=voice_id,
            voice_name=voice_name,
            duration_seconds=duration_seconds,
            file_size_bytes=file_size_bytes,
            created_at_monotonic=now,
            expires_at_monotonic=now + self._ttl_seconds,
        )
        with self._lock:
            self._items[token] = clip
        return clip

    def get(self, token: str) -> tuple[EphemeralClip, Path] | None:
        """Return (clip, file_path) if valid and unexpired, otherwise None."""
        now = time.monotonic()
        with self._lock:
            clip = self._items.get(token)
            if clip is None:
                return None
            path = (self._dir / Path(clip.filename).name).resolve()
            if clip.expires_at_monotonic <= now or not path.is_file():
                self._items.pop(token, None)
                path.unlink(missing_ok=True)
                return None
            if self._dir.resolve() not in path.parents:
                return None
            return clip, path
