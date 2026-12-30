"""Thread-safe SQLite repository for generated speech clips."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class ClipRecord:
    """Database record for a persisted audio clip."""

    id: str
    title: str
    text: str
    excerpt: str
    voice_id: str
    voice_name: str
    speed: float
    format: str
    filename: str
    file_size_bytes: int
    duration_seconds: float
    word_count: int
    peaks: list[float]
    source_filename: str | None
    created_at: str


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS clips (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    voice_id TEXT NOT NULL,
    voice_name TEXT NOT NULL,
    speed REAL NOT NULL,
    format TEXT NOT NULL,
    filename TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL,
    duration_seconds REAL NOT NULL,
    word_count INTEGER NOT NULL,
    peaks_json TEXT NOT NULL,
    source_filename TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_clips_created_at ON clips (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_clips_voice_id ON clips (voice_id);
"""


class ClipRepository:
    """SQLite persistence layer for HearthVoice clips."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ClipRecord:
        try:
            peaks = json.loads(row["peaks_json"])
            if not isinstance(peaks, list):
                peaks = []
        except (TypeError, ValueError):
            peaks = []
        return ClipRecord(
            id=row["id"],
            title=row["title"],
            text=row["text"],
            excerpt=row["excerpt"],
            voice_id=row["voice_id"],
            voice_name=row["voice_name"],
            speed=float(row["speed"]),
            format=row["format"],
            filename=row["filename"],
            file_size_bytes=int(row["file_size_bytes"]),
            duration_seconds=float(row["duration_seconds"]),
            word_count=int(row["word_count"]),
            peaks=[float(p) for p in peaks],
            source_filename=row["source_filename"],
            created_at=row["created_at"],
        )

    def create_clip(self, record: ClipRecord) -> ClipRecord:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO clips (
                    id, title, text, excerpt, voice_id, voice_name, speed,
                    format, filename, file_size_bytes, duration_seconds,
                    word_count, peaks_json, source_filename, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.title,
                    record.text,
                    record.excerpt,
                    record.voice_id,
                    record.voice_name,
                    record.speed,
                    record.format,
                    record.filename,
                    record.file_size_bytes,
                    record.duration_seconds,
                    record.word_count,
                    json.dumps(record.peaks),
                    record.source_filename,
                    record.created_at,
                ),
            )
            self._conn.commit()
        return record

    def get_clip(self, clip_id: str) -> ClipRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM clips WHERE id = ?", (clip_id,)
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_clips(
        self,
        *,
        query: str | None = None,
        voice_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ClipRecord], int]:
        where_clauses: list[str] = []
        params: list[object] = []

        if query and query.strip():
            like = f"%{query.strip()}%"
            where_clauses.append(
                "(title LIKE ? OR text LIKE ? OR voice_name LIKE ? OR COALESCE(source_filename, '') LIKE ?)"
            )
            params.extend([like, like, like, like])

        if voice_id and voice_id.strip():
            where_clauses.append("voice_id = ?")
            params.append(voice_id.strip())

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        with self._lock:
            total_row = self._conn.execute(
                f"SELECT COUNT(*) AS cnt FROM clips {where_sql}", params
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            rows = self._conn.execute(
                f"""
                SELECT * FROM clips
                {where_sql}
                ORDER BY created_at DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        return [self._row_to_record(r) for r in rows], total

    def update_clip_title(self, clip_id: str, title: str) -> ClipRecord | None:
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE clips SET title = ? WHERE id = ?", (title, clip_id)
            )
            self._conn.commit()
            if cursor.rowcount == 0:
                return None
        return self.get_clip(clip_id)

    def delete_clip(self, clip_id: str) -> ClipRecord | None:
        with self._lock:
            existing = self.get_clip(clip_id)
            if existing is None:
                return None
            self._conn.execute("DELETE FROM clips WHERE id = ?", (clip_id,))
            self._conn.commit()
            return existing

    def get_stats(self) -> tuple[int, float, int]:
        """Return (total_clips, total_duration_seconds, total_size_bytes)."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_clips,
                    COALESCE(SUM(duration_seconds), 0.0) AS total_duration,
                    COALESCE(SUM(file_size_bytes), 0) AS total_size
                FROM clips
                """
            ).fetchone()
        if row is None:
            return 0, 0.0, 0
        return (
            int(row["total_clips"]),
            round(float(row["total_duration"]), 2),
            int(row["total_size"]),
        )
