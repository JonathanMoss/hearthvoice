"""Inline bracket markup parser for pauses, speed shifts, respellings, and IPA.

Supported inline directives:
- ``[pause 1.5s]`` or ``[pause 500ms]`` — explicit silence (50 ms to 10 s)
- ``[speed 0.8]Slow down here.[/speed]`` — inline speed override (0.5x to 2.0x)
- ``[Nginx|engine ex]`` — friendly phonetic respelling
- ``[Kokoro](/kəkˈɔːɹoʊ/)`` — exact IPA phoneme override
- ``\\[literal]`` — escaped opening bracket treated as normal text
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.chunker import clean_text_for_speech, split_into_chunks

MIN_PAUSE_MS = 50
MAX_PAUSE_MS = 10_000
MIN_SPEED = 0.5
MAX_SPEED = 2.0

_ESCAPED_LBRACKET_TOKEN = "\uE020"
_IPA_TOKEN_PREFIX = "\uE010"
_IPA_TOKEN_SUFFIX = "\uE011"

_PAUSE_RE = re.compile(
    r"\[pause\s+(\d+(?:\.\d+)?)\s*(ms|s)?\s*\]",
    re.IGNORECASE,
)
_SPEED_BLOCK_RE = re.compile(
    r"\[speed\s+(\d+(?:\.\d+)?)\s*x?\s*\](.*?)\[/speed\]",
    re.IGNORECASE | re.DOTALL,
)
_IPA_RE = re.compile(r"\[([^\[\]\n]+?)\]\(/([^/\n]+)/\)")
_RESPELL_RE = re.compile(r"\[([^\[\]\n|]+?)\|([^\[\]\n|]+?)\]")
_IPA_TOKEN_RE = re.compile(
    re.escape(_IPA_TOKEN_PREFIX) + r"(\d+)" + re.escape(_IPA_TOKEN_SUFFIX)
)


@dataclass(frozen=True)
class PhonemeSpan:
    """A contiguous piece of text or raw IPA phonemes within one spoken chunk."""

    text: str
    is_phonemes: bool = False


@dataclass(frozen=True)
class SynthesisChunk:
    """A synthesis-ready chunk with optional speed override, pauses, and IPA spans."""

    text: str
    pause_after_ms: int = 0
    speed: float | None = None
    spans: tuple[PhonemeSpan, ...] = ()
    leading_pause_ms: int = 0

    @property
    def has_phoneme_overrides(self) -> bool:
        return any(span.is_phonemes for span in self.spans)


def _parse_pause_ms(raw_value: str, unit: str | None) -> int:
    value = float(raw_value)
    if (unit or "s").lower() == "ms":
        ms = int(round(value))
    else:
        ms = int(round(value * 1000.0))
    return max(MIN_PAUSE_MS, min(MAX_PAUSE_MS, ms))


def _clamp_speed(raw_value: str) -> float:
    return round(max(MIN_SPEED, min(MAX_SPEED, float(raw_value))), 2)


def _protect_escapes(text: str) -> str:
    return text.replace(r"\[", _ESCAPED_LBRACKET_TOKEN)


def _restore_escapes(text: str) -> str:
    return text.replace(_ESCAPED_LBRACKET_TOKEN, "[")


def strip_markup_for_display(text: str) -> str:
    """Return clean human-readable display text with inline directives stripped."""
    if not text:
        return ""
    result = _protect_escapes(text)
    result = _SPEED_BLOCK_RE.sub(lambda m: m.group(2), result)
    result = _PAUSE_RE.sub(" ", result)
    result = _IPA_RE.sub(lambda m: m.group(1), result)
    result = _RESPELL_RE.sub(lambda m: m.group(1), result)
    result = _restore_escapes(result)
    return clean_text_for_speech(result)


def total_explicit_pause_seconds(text: str) -> float:
    """Sum all explicit [pause ...] durations in seconds."""
    if not text:
        return 0.0
    protected = _protect_escapes(text)
    total_ms = sum(
        _parse_pause_ms(match.group(1), match.group(2))
        for match in _PAUSE_RE.finditer(protected)
    )
    return round(total_ms / 1000.0, 2)


def _split_top_level_speed_blocks(text: str) -> list[tuple[str, float | None]]:
    """Split text into alternating (segment_text, speed_override) tuples."""
    segments: list[tuple[str, float | None]] = []
    pos = 0
    for match in _SPEED_BLOCK_RE.finditer(text):
        if match.start() > pos:
            segments.append((text[pos : match.start()], None))
        segments.append((match.group(2), _clamp_speed(match.group(1))))
        pos = match.end()
    if pos < len(text):
        segments.append((text[pos:], None))
    return segments


def _split_pauses(segment_text: str) -> list[tuple[str, int]]:
    """Split a segment into ('text', 0) and ('pause', pause_ms) items."""
    items: list[tuple[str, int]] = []
    pos = 0
    for match in _PAUSE_RE.finditer(segment_text):
        if match.start() > pos:
            items.append((segment_text[pos : match.start()], 0))
        items.append(("", _parse_pause_ms(match.group(1), match.group(2))))
        pos = match.end()
    if pos < len(segment_text):
        items.append((segment_text[pos:], 0))
    return items


def _expand_chunk_spans(
    chunk_text: str,
    ipa_table: list[tuple[str, str]],
) -> tuple[str, tuple[PhonemeSpan, ...]]:
    """Expand IPA placeholders inside one chunk into PhonemeSpans and readable fallback text."""
    if _IPA_TOKEN_PREFIX not in chunk_text:
        restored = _restore_escapes(chunk_text)
        return restored, (PhonemeSpan(text=restored, is_phonemes=False),)

    spans: list[PhonemeSpan] = []
    readable_parts: list[str] = []
    pos = 0

    for match in _IPA_TOKEN_RE.finditer(chunk_text):
        if match.start() > pos:
            plain = _restore_escapes(chunk_text[pos : match.start()])
            if plain:
                spans.append(PhonemeSpan(text=plain, is_phonemes=False))
                readable_parts.append(plain)

        idx = int(match.group(1))
        display_word, ipa_str = ipa_table[idx]
        spans.append(PhonemeSpan(text=ipa_str, is_phonemes=True))
        readable_parts.append(_restore_escapes(display_word))
        pos = match.end()

    if pos < len(chunk_text):
        tail = _restore_escapes(chunk_text[pos:])
        if tail:
            spans.append(PhonemeSpan(text=tail, is_phonemes=False))
            readable_parts.append(tail)

    return "".join(readable_parts), tuple(spans)


def parse_markup_to_chunks(
    text: str,
    *,
    max_chars: int = 320,
) -> list[SynthesisChunk]:
    """Parse inline HearthVoice bracket directives into synthesis-ready chunks."""
    if not text or not text.strip():
        return []

    protected = _protect_escapes(text)
    speed_segments = _split_top_level_speed_blocks(protected)

    result: list[SynthesisChunk] = []
    pending_leading_pause_ms = 0
    explicit_pause_on_last = False

    for seg_text, speed_override in speed_segments:
        for piece_text, pause_ms in _split_pauses(seg_text):
            if pause_ms > 0:
                if not result:
                    pending_leading_pause_ms = min(
                        MAX_PAUSE_MS, pending_leading_pause_ms + pause_ms
                    )
                else:
                    last = result[-1]
                    if explicit_pause_on_last:
                        new_pause = min(MAX_PAUSE_MS, last.pause_after_ms + pause_ms)
                    else:
                        new_pause = pause_ms
                    result[-1] = SynthesisChunk(
                        text=last.text,
                        pause_after_ms=new_pause,
                        speed=last.speed,
                        spans=last.spans,
                        leading_pause_ms=last.leading_pause_ms,
                    )
                    explicit_pause_on_last = True
                continue

            if not piece_text or not piece_text.strip():
                continue

            # Register IPA tags as opaque tokens so sentence chunking never splits them.
            ipa_table: list[tuple[str, str]] = []

            def _replace_ipa(match: re.Match[str]) -> str:
                display_word = match.group(1).strip()
                ipa_val = match.group(2).strip()
                if not ipa_val:
                    return display_word
                idx = len(ipa_table)
                ipa_table.append((display_word, ipa_val))
                return f"{_IPA_TOKEN_PREFIX}{idx}{_IPA_TOKEN_SUFFIX}"

            prepared = _IPA_RE.sub(_replace_ipa, piece_text)
            # Apply friendly respellings: [Nginx|engine ex] -> engine ex
            prepared = _RESPELL_RE.sub(lambda m: m.group(2).strip(), prepared)

            sub_chunks = split_into_chunks(prepared, max_chars=max_chars)
            for sub in sub_chunks:
                readable, spans = _expand_chunk_spans(sub.text, ipa_table)
                if not readable.strip() and not any(s.is_phonemes for s in spans):
                    continue
                leading = 0
                if not result and pending_leading_pause_ms > 0:
                    leading = pending_leading_pause_ms
                    pending_leading_pause_ms = 0
                result.append(
                    SynthesisChunk(
                        text=readable,
                        pause_after_ms=sub.pause_after_ms,
                        speed=speed_override,
                        spans=spans,
                        leading_pause_ms=leading,
                    )
                )
                explicit_pause_on_last = False

    return result
