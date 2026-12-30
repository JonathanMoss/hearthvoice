"""Unit tests for .txt, .md, and .pdf document parsing."""

from __future__ import annotations

import io

import pytest
from pypdf import PdfWriter

from app.parsers import DocumentParseError, extract_document, sanitize_filename
from tests.conftest import build_minimal_pdf


def test_sanitize_filename_strips_paths_and_unsafe_chars() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename(r"C:\Users\fam\my:story?.txt") == "mystory.txt"
    assert sanitize_filename(None) == "upload.txt"


def test_extract_txt_and_markdown() -> None:
    txt = extract_document("recipe.txt", "Mix flour and warm water.\n\nBake gently.".encode("utf-8"))
    assert txt.file_type == "text"
    assert txt.suggested_title == "recipe"
    assert "Bake gently." in txt.text

    md = extract_document(
        "notes.md",
        b"# Family Trip\n\nVisit [the lake](https://lake.example) at **noon**.",
    )
    assert md.file_type == "markdown"
    assert "Family Trip" in md.text
    assert "https://lake.example" not in md.text
    assert "**" not in md.text


def test_extract_latin1_text_fallback() -> None:
    raw = "Café crème at grandma’s".encode("cp1252")
    doc = extract_document("menu.txt", raw)
    assert "Café" in doc.text


def test_extract_valid_pdf_with_hyphen_rejoin() -> None:
    pdf_bytes = build_minimal_pdf(
        [
            "Chapter One\nAn impor-\ntant beginning.",
            "Chapter Two continues the tale.",
        ]
    )
    doc = extract_document("storybook.pdf", pdf_bytes)
    assert doc.file_type == "pdf"
    assert doc.suggested_title == "storybook"
    assert "important beginning." in doc.text
    assert "Chapter Two continues the tale." in doc.text


def test_extract_rejects_bad_inputs() -> None:
    with pytest.raises(DocumentParseError, match="Unsupported file type"):
        extract_document("archive.zip", b"PK\x03\x04")

    with pytest.raises(DocumentParseError, match="empty"):
        extract_document("empty.txt", b"")

    with pytest.raises(DocumentParseError, match="maximum allowed size"):
        extract_document("big.txt", b"a" * 200, max_upload_bytes=100)

    with pytest.raises(DocumentParseError, match="exceeds"):
        extract_document("long.txt", b"word " * 100, max_text_chars=50)

    with pytest.raises(DocumentParseError, match="No readable text"):
        extract_document("blank.txt", b"   \n\t  ")

    with pytest.raises(DocumentParseError, match="corrupted"):
        extract_document("broken.pdf", b"not actually a pdf")


def test_extract_rejects_encrypted_and_blank_pdf() -> None:
    # Encrypted PDF
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret")
    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    with pytest.raises(DocumentParseError, match="password-protected"):
        extract_document("locked.pdf", enc_buf.getvalue())

    # Blank / image-only PDF with no selectable text
    blank_writer = PdfWriter()
    blank_writer.add_blank_page(width=200, height=200)
    blank_buf = io.BytesIO()
    blank_writer.write(blank_buf)
    with pytest.raises(DocumentParseError, match="No selectable text"):
        extract_document("scan.pdf", blank_buf.getvalue())
