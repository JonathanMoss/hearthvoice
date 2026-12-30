"""Shared pytest fixtures for HearthVoice tests."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import ClipRepository
from app.main import create_app
from app.tts.mock import MockTTSProvider


def build_minimal_pdf(pages_text: list[str]) -> bytes:
    """Create a valid, minimal multi-page PDF containing selectable text."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    # Reserve IDs: 1 = Catalog, 2 = Pages, 3 = Font
    add_obj(b"")  # placeholder 1
    add_obj(b"")  # placeholder 2
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in pages_text:
        escaped = (
            text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        )
        lines = escaped.splitlines() or [""]
        commands = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
        for i, line in enumerate(lines):
            if i == 0:
                commands.append(f"({line}) Tj")
            else:
                commands.append(f"T* ({line}) Tj")
        commands.append("ET")
        stream_bytes = "\n".join(commands).encode("latin-1")
        content_id = add_obj(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode(
        "ascii"
    )

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(buf.tell())
        buf.write(f"{idx} 0 obj\n".encode("ascii"))
        buf.write(body)
        buf.write(b"\nendobj\n")

    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        buf.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return buf.getvalue()


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    cfg = Settings(
        data_dir=tmp_path / "data",
        tts_engine="mock",
        default_format="wav",
        auto_download_models=False,
        max_text_chars=5000,
        max_upload_bytes=1024 * 1024,
        chunk_max_chars=160,
    )
    cfg.ensure_directories()
    return cfg


@pytest.fixture()
def mock_provider() -> MockTTSProvider:
    return MockTTSProvider(sample_rate=24000, chunk_delay_s=0.0)


@pytest.fixture()
def repository(settings: Settings) -> ClipRepository:
    repo = ClipRepository(settings.db_path)
    yield repo
    repo.close()


@pytest.fixture()
def client(settings: Settings, mock_provider: MockTTSProvider) -> TestClient:
    app = create_app(settings=settings, provider=mock_provider, warmup_on_start=False)
    with TestClient(app) as test_client:
        yield test_client
