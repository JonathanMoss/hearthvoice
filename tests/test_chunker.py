"""Unit tests for text normalization, Markdown cleanup, and chunk splitting."""

from __future__ import annotations

import pytest

from app.chunker import (
    PARAGRAPH_PAUSE_MS,
    SENTENCE_PAUSE_MS,
    clean_text_for_speech,
    count_words,
    estimate_duration_seconds,
    make_excerpt,
    split_into_chunks,
    strip_markdown,
    suggest_title,
)


def test_clean_text_normalizes_quotes_whitespace_and_newlines() -> None:
    raw = "\ufeff“Hello,\u00a0world!”\r\n\r\n\r\nIt’s   a\u200b test…  "
    cleaned = clean_text_for_speech(raw)
    assert cleaned == '"Hello, world!"\n\nIt\'s a test...'


def test_strip_markdown_removes_markup_cleanly() -> None:
    md = """
# Morning Notes

Here is **bold**, *italic*, ~~old~~, and `inline_code`.
Read [this guide](https://example.com) and see ![sunset](img.png).

```python
print("ignored code block")
```

> Quoted wisdom.

- First item
- Second item
"""
    plain = strip_markdown(md)
    assert "Morning Notes" in plain
    assert "bold" in plain and "**" not in plain
    assert "this guide" in plain and "https://example.com" not in plain
    assert "ignored code block" not in plain
    assert "Quoted wisdom." in plain
    assert "First item" in plain and "- First" not in plain


def test_split_into_chunks_preserves_abbreviations_and_decimals() -> None:
    text = "Dr. Smith arrived at 3.14 p.m. from the U.S.A. He brought tea. Everyone smiled."
    chunks = split_into_chunks(text, max_chars=200)
    assert len(chunks) == 1
    assert "Dr. Smith arrived at 3.14" in chunks[0].text
    assert chunks[0].pause_after_ms == 0


def test_split_into_chunks_assigns_paragraph_and_sentence_pauses() -> None:
    p1 = "First sentence is quite clear and calm. Second sentence adds a little more length here."
    p2 = "A brand new paragraph begins now."
    chunks = split_into_chunks(f"{p1}\n\n{p2}", max_chars=55)

    assert len(chunks) == 3
    assert chunks[0].pause_after_ms == SENTENCE_PAUSE_MS
    assert chunks[1].pause_after_ms == PARAGRAPH_PAUSE_MS
    assert chunks[2].pause_after_ms == 0


def test_split_into_chunks_handles_long_unpunctuated_sentence_and_huge_token() -> None:
    long_sentence = "word " * 40 + "supercalifragilisticexpialidocious" * 3
    chunks = split_into_chunks(long_sentence, max_chars=60)
    assert len(chunks) >= 4
    assert all(len(c.text) <= 60 for c in chunks)
    assert chunks[-1].pause_after_ms == 0


def test_split_into_chunks_edge_cases() -> None:
    assert split_into_chunks("   \n\n  ") == []
    with pytest.raises(ValueError):
        split_into_chunks("Hello", max_chars=10)


def test_word_count_duration_excerpt_and_title() -> None:
    assert count_words("Hello, family! It's 2026.") == 4
    assert estimate_duration_seconds("", speed=1.0) == 0.0

    long_text = " ".join(["reading"] * 155)
    assert estimate_duration_seconds(long_text, speed=1.0) == 60.0
    assert estimate_duration_seconds(long_text, speed=2.0) == 30.0

    assert make_excerpt("Short line", max_len=50) == "Short line"
    long_excerpt = make_excerpt("alpha beta gamma delta epsilon zeta eta", max_len=20)
    assert long_excerpt.endswith("…") and len(long_excerpt) <= 20

    assert suggest_title("Body text", source_filename="folder/bedtime_story-v2.pdf") == "bedtime story v2"
    assert suggest_title("First heading line\nSecond line") == "First heading line"
    assert suggest_title("   ") == "Untitled Reading"
