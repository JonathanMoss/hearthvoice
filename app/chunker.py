"""Smart text normalization, Markdown cleanup, and sentence-aware chunking."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Common abbreviations that should not trigger sentence splits.
_ABBREVIATIONS = (
    "Mr",
    "Mrs",
    "Ms",
    "Dr",
    "Prof",
    "Sr",
    "Jr",
    "St",
    "Rev",
    "Gen",
    "Col",
    "Lt",
    "Sgt",
    "Capt",
    "vs",
    "etc",
    "Fig",
    "No",
    "Vol",
    "Inc",
    "Ltd",
    "Corp",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "Aug",
    "Sept",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_ABBREV_PATTERN = re.compile(
    r"\b(" + "|".join(_ABBREVIATIONS) + r")\.(?=\s)",
    re.IGNORECASE,
)
_INITIALISM_PATTERN = re.compile(r"\b([A-Za-z])\.([A-Za-z])\.")
_DECIMAL_PATTERN = re.compile(r"(\d)\.(\d)")
_ELLIPSIS_PATTERN = re.compile(r"\.{3,}")

_SENTENCE_BOUNDARY = re.compile(r'(?<=[.!?])(?:["\'\)\]]+)?\s+(?=[A-Z0-9"\'\(\[])')
_SOFT_BREAK_PATTERN = re.compile(r"(?<=[;:,—–])\s+")

_PLACEHOLDER_DOT = "\uE000"
_PLACEHOLDER_ELLIPSIS = "\uE001"

PARAGRAPH_PAUSE_MS = 380
SENTENCE_PAUSE_MS = 140


@dataclass(frozen=True)
class TextChunk:
    """A single synthesis-ready text chunk with trailing pause metadata."""

    text: str
    pause_after_ms: int = 0


def clean_text_for_speech(text: str) -> str:
    """Normalize whitespace, invisible characters, and typographic punctuation."""
    if not text:
        return ""

    # Normalize line endings and remove zero-width / BOM characters.
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", cleaned)

    # Normalize smart quotes and unusual spaces for consistent phonemization.
    replacements = {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
        "\u2026": "...",
    }
    for src, dst in replacements.items():
        cleaned = cleaned.replace(src, dst)

    # Collapse runs of horizontal whitespace on each line.
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.split("\n")]

    # Collapse 3+ consecutive newlines into a single paragraph break.
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def strip_markdown(text: str) -> str:
    """Convert Markdown markup into clean, natural-sounding prose."""
    if not text:
        return ""

    result = text.replace("\r\n", "\n").replace("\r", "\n")

    # Remove fenced code blocks (keep brief spoken marker only if non-empty, or omit).
    result = re.sub(r"```[^\n]*\n.*?\n```", "", result, flags=re.DOTALL)
    # Remove inline code backticks while preserving the identifier.
    result = re.sub(r"`([^`]+)`", r"\1", result)
    # Remove images ![alt](url) -> keep alt text if meaningful.
    result = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", result)
    # Convert links [text](url) -> text.
    result = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", result)
    # Remove bare reference link definitions [id]: https://...
    result = re.sub(r"^\s*\[[^\]]+\]:\s*\S+.*$", "", result, flags=re.MULTILINE)
    # Remove HTML tags.
    result = re.sub(r"<[^>]+>", "", result)
    # Remove ATX heading prefixes (# Heading) and ensure paragraph separation.
    result = re.sub(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*$", r"\n\1\n", result, flags=re.MULTILINE)
    # Remove horizontal rules.
    result = re.sub(r"^\s*([-*_])\s*\1\s*\1[\s\-*_]*$", "", result, flags=re.MULTILINE)
    # Strip blockquote markers.
    result = re.sub(r"^\s*>\s?", "", result, flags=re.MULTILINE)
    # Strip list markers (- item, * item, 1. item).
    result = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", result, flags=re.MULTILINE)
    # Strip emphasis / strikethrough markers (**bold**, *italic*, __bold__, ~~strike~~).
    result = re.sub(r"(\*\*|__)(.*?)\1", r"\2", result)
    result = re.sub(r"~~(.*?)~~", r"\1", result)
    result = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", result)
    result = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", result)

    return clean_text_for_speech(result)


def _protect_periods(text: str) -> str:
    protected = _ELLIPSIS_PATTERN.sub(_PLACEHOLDER_ELLIPSIS, text)
    protected = _DECIMAL_PATTERN.sub(rf"\1{_PLACEHOLDER_DOT}\2", protected)
    # Apply twice for chains like U.S.A. or e.g.
    for _ in range(2):
        protected = _INITIALISM_PATTERN.sub(
            rf"\1{_PLACEHOLDER_DOT}\2{_PLACEHOLDER_DOT}", protected
        )
    protected = _ABBREV_PATTERN.sub(rf"\1{_PLACEHOLDER_DOT}", protected)
    return protected


def _restore_periods(text: str) -> str:
    return text.replace(_PLACEHOLDER_DOT, ".").replace(_PLACEHOLDER_ELLIPSIS, "...")


def _split_sentences(paragraph: str) -> list[str]:
    """Split a paragraph into sentences while protecting abbreviations and decimals."""
    single_line = re.sub(r"\s*\n\s*", " ", paragraph).strip()
    if not single_line:
        return []
    protected = _protect_periods(single_line)
    raw_sentences = _SENTENCE_BOUNDARY.split(protected)
    return [
        _restore_periods(sentence).strip()
        for sentence in raw_sentences
        if sentence.strip()
    ]


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    """Split an oversized sentence on clause punctuation or word boundaries."""
    if len(sentence) <= max_chars:
        return [sentence]

    clauses = [c.strip() for c in _SOFT_BREAK_PATTERN.split(sentence) if c.strip()]
    packed: list[str] = []
    current = ""

    for clause in clauses:
        if len(clause) > max_chars:
            if current:
                packed.append(current)
                current = ""
            packed.extend(_hard_wrap_words(clause, max_chars))
            continue

        candidate = f"{current} {clause}".strip() if current else clause
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                packed.append(current)
            current = clause

    if current:
        packed.append(current)
    return packed


def _hard_wrap_words(text: str, max_chars: int) -> list[str]:
    """Wrap text at word boundaries (or character boundaries for single huge tokens)."""
    words = text.split()
    pieces: list[str] = []
    current = ""

    for word in words:
        if len(word) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            for start in range(0, len(word), max_chars):
                pieces.append(word[start : start + max_chars])
            continue

        candidate = f"{current} {word}".strip() if current else word
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = word

    if current:
        pieces.append(current)
    return pieces


def split_into_chunks(text: str, max_chars: int = 320) -> list[TextChunk]:
    """Split arbitrary text into synthesis-friendly chunks with natural pauses."""
    if max_chars < 40:
        raise ValueError("max_chars must be at least 40.")

    cleaned = clean_text_for_speech(text)
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    chunks: list[TextChunk] = []

    for p_idx, paragraph in enumerate(paragraphs):
        sentences = _split_sentences(paragraph)
        expanded: list[str] = []
        for sentence in sentences:
            expanded.extend(_split_long_sentence(sentence, max_chars))

        para_chunks: list[str] = []
        current = ""
        for piece in expanded:
            candidate = f"{current} {piece}".strip() if current else piece
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    para_chunks.append(current)
                current = piece
        if current:
            para_chunks.append(current)

        is_last_paragraph = p_idx == len(paragraphs) - 1
        for c_idx, chunk_text in enumerate(para_chunks):
            is_last_in_para = c_idx == len(para_chunks) - 1
            if is_last_paragraph and is_last_in_para:
                pause = 0
            elif is_last_in_para:
                pause = PARAGRAPH_PAUSE_MS
            else:
                pause = SENTENCE_PAUSE_MS
            chunks.append(TextChunk(text=chunk_text, pause_after_ms=pause))

    return chunks


def count_words(text: str) -> int:
    """Count spoken words in text."""
    return len(re.findall(r"\b[\w']+\b", text))


def estimate_duration_seconds(text: str, speed: float = 1.0) -> float:
    """Estimate spoken audio duration in seconds (~155 WPM baseline)."""
    words = count_words(text)
    if words == 0:
        return 0.0
    effective_speed = max(0.5, min(2.0, speed))
    base_seconds = (words / 155.0) * 60.0
    return round(max(0.8, base_seconds / effective_speed), 1)


def make_excerpt(text: str, max_len: int = 160) -> str:
    """Create a compact single-line preview excerpt."""
    compact = " ".join(text.split())
    if len(compact) <= max_len:
        return compact
    trimmed = compact[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{trimmed}…" if trimmed else f"{compact[: max_len - 1]}…"


def suggest_title(
    text: str,
    source_filename: str | None = None,
    max_len: int = 64,
) -> str:
    """Derive a clean, human-readable clip title from filename or text."""
    if source_filename:
        stem = source_filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        if "." in stem:
            stem = stem.rsplit(".", 1)[0]
        cleaned_stem = re.sub(r"[_\-]+", " ", stem).strip()
        cleaned_stem = " ".join(cleaned_stem.split())
        if cleaned_stem:
            return cleaned_stem[:max_len].strip()

    first_line = ""
    for line in text.splitlines():
        candidate = line.strip()
        if candidate:
            first_line = candidate
            break

    compact = " ".join(first_line.split())
    if not compact:
        return "Untitled Reading"
    if len(compact) <= max_len:
        return compact
    trimmed = compact[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{trimmed}…" if trimmed else f"{compact[: max_len - 1]}…"
