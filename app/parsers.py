"""Document parsing utilities for .txt, .md, and .pdf uploads."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.chunker import clean_text_for_speech, strip_markdown, suggest_title

SUPPORTED_EXTENSIONS = {".txt", ".md", ".markdown", ".pdf"}


class DocumentParseError(ValueError):
    """Raised when an uploaded file cannot be safely parsed into text."""


@dataclass(frozen=True)
class ExtractedDocument:
    """Result of extracting readable speech text from an uploaded file."""

    text: str
    suggested_title: str
    source_filename: str
    file_type: str


def sanitize_filename(filename: str | None) -> str:
    """Strip directory components and unsafe characters from an uploaded filename."""
    if not filename:
        return "upload.txt"
    base = Path(filename.replace("\\", "/")).name
    base = re.sub(r"[\x00-\x1f<>:\"|?*]", "", base).strip()
    return base or "upload.txt"


def _decode_text_bytes(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentParseError("Unable to decode text file encoding.")


def _clean_pdf_page(page_text: str) -> str:
    # Rejoin words hyphenated across PDF line breaks (e.g. "impor-\ntant" -> "important").
    cleaned = re.sub(r"([A-Za-z])-\s*\n\s*([A-Za-z])", r"\1\2", page_text)
    # Collapse single line breaks inside paragraphs while preserving double line breaks.
    cleaned = re.sub(r"(?<!\n)\n(?!\n)", " ", cleaned)
    return clean_text_for_speech(cleaned)


def _extract_pdf_text(raw: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(raw))
    except (PdfReadError, ValueError, OSError) as exc:
        raise DocumentParseError("This PDF file appears corrupted or invalid.") from exc

    if reader.is_encrypted:
        raise DocumentParseError(
            "This PDF is password-protected. Please unlock it before uploading."
        )

    pages: list[str] = []
    for page in reader.pages:
        try:
            extracted = page.extract_text() or ""
        except Exception as exc:  # pragma: no cover - defensive against pypdf quirks
            raise DocumentParseError("Failed to read text from a page in this PDF.") from exc
        cleaned = _clean_pdf_page(extracted)
        if cleaned:
            pages.append(cleaned)

    text = "\n\n".join(pages).strip()
    if not text:
        raise DocumentParseError(
            "No selectable text was found in this PDF (it may contain scanned images)."
        )
    return text


def extract_document(
    filename: str | None,
    raw_bytes: bytes,
    *,
    max_upload_bytes: int = 10 * 1024 * 1024,
    max_text_chars: int = 200_000,
) -> ExtractedDocument:
    """Validate and extract readable text from .txt, .md, or .pdf bytes."""
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()

    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise DocumentParseError(
            f"Unsupported file type '{ext or 'unknown'}'. Supported formats: {supported}."
        )

    if not raw_bytes:
        raise DocumentParseError("The uploaded file is empty.")

    if len(raw_bytes) > max_upload_bytes:
        max_mb = max_upload_bytes / (1024 * 1024)
        raise DocumentParseError(
            f"File exceeds the maximum allowed size of {max_mb:.0f} MB."
        )

    if ext == ".pdf":
        text = _extract_pdf_text(raw_bytes)
        file_type = "pdf"
    elif ext in {".md", ".markdown"}:
        decoded = _decode_text_bytes(raw_bytes)
        text = strip_markdown(decoded)
        file_type = "markdown"
    else:
        decoded = _decode_text_bytes(raw_bytes)
        text = clean_text_for_speech(decoded)
        file_type = "text"

    if not text.strip():
        raise DocumentParseError("No readable text was found in the uploaded file.")

    if len(text) > max_text_chars:
        raise DocumentParseError(
            f"Extracted text is {len(text):,} characters, which exceeds the "
            f"{max_text_chars:,}-character limit."
        )

    return ExtractedDocument(
        text=text,
        suggested_title=suggest_title(text, source_filename=safe_name),
        source_filename=safe_name,
        file_type=file_type,
    )
