"""End-to-end FastAPI integration tests."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from tests.conftest import build_minimal_pdf


def _wait_for_job(client: TestClient, job_id: str, timeout_s: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in {"completed", "failed", "cancelled"}:
            return data
        time.sleep(0.02)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_s}s")


def test_index_health_stats_and_voices(client: TestClient) -> None:
    index = client.get("/")
    assert index.status_code == 200
    assert "HearthVoice" in index.text

    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["engine"]["engine"] == "mock"
    assert body["engine"]["state"] == "ready"

    stats = client.get("/api/stats")
    assert stats.status_code == 200
    assert stats.json()["total_clips"] == 0

    voices = client.get("/api/voices")
    assert voices.status_code == 200
    voice_list = voices.json()
    assert any(v["id"] == "af_heart" for v in voice_list)
    assert any(v["id"] == "bf_emma" for v in voice_list)


def test_voice_preview_generation_and_caching(
    client: TestClient, settings: Settings
) -> None:
    resp = client.get("/api/voices/af_heart/preview")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("audio/wav")
    assert resp.content[:4] == b"RIFF"
    assert (settings.previews_dir / "af_heart.wav").is_file()

    # Second call serves cached file cleanly
    resp2 = client.get("/api/voices/af_heart/preview")
    assert resp2.status_code == 200
    assert resp2.content == resp.content

    missing = client.get("/api/voices/not_a_voice/preview")
    assert missing.status_code == 404


def test_document_extract_endpoint(client: TestClient) -> None:
    # Markdown upload
    md_resp = client.post(
        "/api/extract",
        files={"file": ("notes.md", b"# Dinner Plan\n\nPasta with **basil**.", "text/markdown")},
    )
    assert md_resp.status_code == 200
    md_data = md_resp.json()
    assert md_data["file_type"] == "markdown"
    assert md_data["suggested_title"] == "Dinner Plan" or md_data["suggested_title"] == "notes"
    assert "Pasta with basil." in md_data["text"]
    assert md_data["word_count"] >= 4

    # PDF upload
    pdf_bytes = build_minimal_pdf(["Hello from a PDF document."])
    pdf_resp = client.post(
        "/api/extract",
        files={"file": ("chapter_one.pdf", pdf_bytes, "application/pdf")},
    )
    assert pdf_resp.status_code == 200
    assert "Hello from a PDF document." in pdf_resp.json()["text"]

    # Unsupported extension
    bad_resp = client.post(
        "/api/extract",
        files={"file": ("virus.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_resp.status_code == 400


def test_full_synthesis_history_playback_rename_and_delete(
    client: TestClient, settings: Settings
) -> None:
    create = client.post(
        "/api/synthesize",
        json={
            "text": "Good evening family. Dinner will be ready in ten minutes.",
            "voice_id": "bf_emma",
            "speed": 1.05,
            "format": "wav",
            "title": "Dinner Announcement",
        },
    )
    assert create.status_code == 202
    job_id = create.json()["id"]

    finished = _wait_for_job(client, job_id)
    assert finished["status"] == "completed"
    assert finished["ready_chunks"] >= 1
    assert len(finished["chunk_durations"]) == finished["ready_chunks"]
    clip_id = finished["clip_id"]
    assert clip_id is not None

    # Progressive playback chunk endpoint serves ready WAV chunks during grace period
    chunk0 = client.get(f"/api/jobs/{job_id}/chunks/0")
    assert chunk0.status_code == 200
    assert chunk0.headers["content-type"].startswith("audio/wav")
    assert chunk0.content[:4] == b"RIFF"
    assert client.get(f"/api/jobs/{job_id}/chunks/999").status_code == 404

    # SSE endpoint replays terminal snapshot cleanly
    sse = client.get(f"/api/jobs/{job_id}/events")
    assert sse.status_code == 200
    assert "event: progress" in sse.text
    assert '"status":"completed"' in sse.text

    # List & search history
    listing = client.get("/api/history", params={"q": "Dinner"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == clip_id

    # Clip detail
    detail = client.get(f"/api/history/{clip_id}")
    assert detail.status_code == 200
    assert "ten minutes" in detail.json()["text"]

    # Stream audio inline + Range header + attachment download
    inline = client.get(f"/api/history/{clip_id}/audio")
    assert inline.status_code == 200
    assert inline.content[:4] == b"RIFF"
    assert "inline;" in inline.headers["content-disposition"]

    ranged = client.get(f"/api/history/{clip_id}/audio", headers={"Range": "bytes=0-43"})
    assert ranged.status_code == 206
    assert len(ranged.content) == 44

    dl = client.get(f"/api/history/{clip_id}/audio", params={"download": "true"})
    assert dl.status_code == 200
    assert "attachment;" in dl.headers["content-disposition"]
    assert "Dinner_Announcement.wav" in dl.headers["content-disposition"]

    # Rename clip
    renamed = client.patch(
        f"/api/history/{clip_id}",
        json={"title": "Friday Dinner Call"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Friday Dinner Call"

    # Stats updated
    stats = client.get("/api/stats").json()
    assert stats["total_clips"] == 1
    assert stats["total_size_bytes"] > 0

    # Delete clip & verify file removed from disk
    audio_file = Path(settings.audio_dir) / f"{clip_id}.wav"
    assert audio_file.is_file()
    deleted = client.delete(f"/api/history/{clip_id}")
    assert deleted.status_code == 204
    assert not audio_file.exists()
    assert client.get(f"/api/history/{clip_id}").status_code == 404


def test_api_validation_and_not_found_paths(client: TestClient) -> None:
    # Blank text
    assert (
        client.post("/api/synthesize", json={"text": "   ", "format": "wav"}).status_code
        == 422
    )
    # Speed out of bounds
    assert (
        client.post(
            "/api/synthesize", json={"text": "Hi", "speed": 3.5, "format": "wav"}
        ).status_code
        == 422
    )
    # Unknown voice
    assert (
        client.post(
            "/api/synthesize",
            json={"text": "Hi", "voice_id": "ghost", "format": "wav"},
        ).status_code
        == 400
    )
    # Missing jobs and clips
    assert client.get("/api/jobs/unknown").status_code == 404
    assert client.delete("/api/jobs/unknown").status_code == 404
    assert client.get("/api/jobs/unknown/events").status_code == 404
    assert client.get("/api/history/unknown").status_code == 404
    assert client.get("/api/history/unknown/audio").status_code == 404
    assert client.patch("/api/history/unknown", json={"title": "X"}).status_code == 404
    assert client.delete("/api/history/unknown").status_code == 404
