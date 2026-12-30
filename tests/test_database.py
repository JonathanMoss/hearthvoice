"""Unit tests for the SQLite clip repository."""

from __future__ import annotations

from app.database import ClipRecord, ClipRepository


def _make_record(
    clip_id: str,
    *,
    title: str = "Evening Story",
    text: str = "Once upon a time in the homelab.",
    voice_id: str = "af_heart",
    voice_name: str = "Heart",
    duration: float = 12.5,
    size: int = 4096,
    created_at: str = "2026-12-30T10:00:00Z",
) -> ClipRecord:
    return ClipRecord(
        id=clip_id,
        title=title,
        text=text,
        excerpt=text[:60],
        voice_id=voice_id,
        voice_name=voice_name,
        speed=1.0,
        format="wav",
        filename=f"{clip_id}.wav",
        file_size_bytes=size,
        duration_seconds=duration,
        word_count=len(text.split()),
        peaks=[0.2, 0.8, 0.5],
        source_filename="story.txt",
        created_at=created_at,
    )


def test_crud_search_filter_and_stats(repository: ClipRepository) -> None:
    assert repository.get_stats() == (0, 0.0, 0)

    r1 = _make_record(
        "c1",
        title="Bedtime Tale",
        text="A quiet lantern glowed by the hearth.",
        voice_id="af_heart",
        voice_name="Heart",
        duration=10.0,
        size=1000,
        created_at="2026-12-30T09:00:00Z",
    )
    r2 = _make_record(
        "c2",
        title="Science Digest",
        text="Quantum computers and stellar orbits.",
        voice_id="bm_george",
        voice_name="George",
        duration=25.5,
        size=2500,
        created_at="2026-12-30T10:00:00Z",
    )
    repository.create_clip(r1)
    repository.create_clip(r2)

    # Ordering: newest first
    items, total = repository.list_clips()
    assert total == 2
    assert [c.id for c in items] == ["c2", "c1"]

    # Search matches text and title
    found, count = repository.list_clips(query="lantern")
    assert count == 1 and found[0].id == "c1"

    # Voice filter
    filtered, count = repository.list_clips(voice_id="bm_george")
    assert count == 1 and filtered[0].id == "c2"

    # Pagination
    page, total = repository.list_clips(limit=1, offset=1)
    assert total == 2 and len(page) == 1 and page[0].id == "c1"

    # Rename
    updated = repository.update_clip_title("c1", "Updated Bedtime Tale")
    assert updated is not None and updated.title == "Updated Bedtime Tale"
    assert repository.update_clip_title("missing", "Nope") is None

    # Stats
    assert repository.get_stats() == (2, 35.5, 3500)

    # Delete
    deleted = repository.delete_clip("c1")
    assert deleted is not None and deleted.id == "c1"
    assert repository.get_clip("c1") is None
    assert repository.delete_clip("c1") is None
    assert repository.get_stats() == (1, 25.5, 2500)
