"""Unit tests for inline bracket markup parsing (pauses, speed, respelling, IPA)."""

from __future__ import annotations

from app.markup import (
    MAX_PAUSE_MS,
    MIN_PAUSE_MS,
    parse_markup_to_chunks,
    strip_markup_for_display,
    total_explicit_pause_seconds,
)


def test_parse_pauses_seconds_millis_leading_and_clamping() -> None:
    chunks = parse_markup_to_chunks(
        "[pause 400ms] Hello there. [pause 1.5s] General Kenobi. [pause 99s]"
    )
    assert len(chunks) == 2
    assert chunks[0].text == "Hello there."
    assert chunks[0].leading_pause_ms == 400
    assert chunks[0].pause_after_ms == 1500
    assert chunks[1].text == "General Kenobi."
    assert chunks[1].pause_after_ms == MAX_PAUSE_MS

    tiny = parse_markup_to_chunks("Hi [pause 5ms] bye")
    assert tiny[0].pause_after_ms == MIN_PAUSE_MS

    # Consecutive pauses accumulate up to MAX_PAUSE_MS
    stacked = parse_markup_to_chunks("One [pause 1s] [pause 500ms] Two")
    assert stacked[0].pause_after_ms == 1500


def test_parse_only_pauses_returns_empty() -> None:
    assert parse_markup_to_chunks("[pause 1s]   [pause 500ms]") == []


def test_parse_speed_blocks_and_clamping() -> None:
    text = (
        "Normal intro. "
        "[speed 0.75]Slow dramatic line.[/speed] "
        "[speed 5.0]Clamped fast line.[/speed] "
        "Back to default."
    )
    chunks = parse_markup_to_chunks(text)
    assert [c.text for c in chunks] == [
        "Normal intro.",
        "Slow dramatic line.",
        "Clamped fast line.",
        "Back to default.",
    ]
    assert [c.speed for c in chunks] == [None, 0.75, 2.0, None]


def test_parse_friendly_respelling() -> None:
    chunks = parse_markup_to_chunks(
        "Running [Nginx|engine ex] for [Saoirse|Seer-sha] at home."
    )
    assert len(chunks) == 1
    assert chunks[0].text == "Running engine ex for Seer-sha at home."
    assert chunks[0].has_phoneme_overrides is False


def test_parse_exact_ipa_spans_and_punctuation() -> None:
    chunks = parse_markup_to_chunks(
        "Hello [Kokoro](/kəkˈɔːɹoʊ/), welcome to [homelab](/ˈhoʊmlæb/)!"
    )
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.has_phoneme_overrides is True
    assert chunk.text == "Hello Kokoro, welcome to homelab!"
    assert [(s.text, s.is_phonemes) for s in chunk.spans] == [
        ("Hello ", False),
        ("kəkˈɔːɹoʊ", True),
        (", welcome to ", False),
        ("ˈhoʊmlæb", True),
        ("!", False),
    ]


def test_escaped_brackets_remain_literal() -> None:
    raw = r"Keep \[pause 2s] and \[Nginx|engine ex] literal."
    chunks = parse_markup_to_chunks(raw)
    assert len(chunks) == 1
    assert chunks[0].text == "Keep [pause 2s] and [Nginx|engine ex] literal."
    assert chunks[0].pause_after_ms == 0
    assert total_explicit_pause_seconds(raw) == 0.0
    assert strip_markup_for_display(raw) == "Keep [pause 2s] and [Nginx|engine ex] literal."


def test_strip_markup_for_display_and_pause_total() -> None:
    raw = (
        "Welcome to [Kokoro](/kəkˈɔːɹoʊ/) on [Nginx|engine ex]. [pause 1.5s]\n"
        "[speed 0.8]Take a breath.[/speed] [pause 500ms]"
    )
    assert strip_markup_for_display(raw) == "Welcome to Kokoro on Nginx.\nTake a breath."
    assert total_explicit_pause_seconds(raw) == 2.0
