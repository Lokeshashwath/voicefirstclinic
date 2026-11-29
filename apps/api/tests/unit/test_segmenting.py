"""Splitting a hands-free turn at pauses, and joining same-language pieces (synthetic PCM, no AI)."""

from __future__ import annotations

import itertools
import math
from array import array

from app.modules.translation.segmenting import Piece, Span, join_same_language, speech_spans

RATE = 16000


def tone(ms: int, freq: float = 220.0, amp: int = 6000) -> bytes:
    n = RATE * ms // 1000
    return array("h", (int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n))).tobytes()


def silence(ms: int, noise: int = 40) -> bytes:
    n = RATE * ms // 1000
    return array("h", ((noise if i % 2 else -noise) for i in range(n))).tobytes()


def seconds(span: Span) -> float:
    return (span.end - span.start) / (2 * RATE)


def test_speakers_answering_within_a_third_of_a_second_are_cut_apart() -> None:
    pcm = silence(200) + tone(1500) + silence(350) + tone(1800) + silence(300) + tone(1200) + silence(200)
    spans = speech_spans(pcm)
    assert len(spans) == 3
    assert spans[0].start == 0 and spans[-1].end == len(pcm)  # nothing is lost
    assert all(a.end == b.start for a, b in itertools.pairwise(spans))


def test_short_gaps_within_a_sentence_are_not_cuts() -> None:
    pcm = tone(900) + silence(120) + tone(900) + silence(150) + tone(900)
    assert speech_spans(pcm) == [Span(0, len(pcm))]


def test_a_short_word_is_joined_to_what_follows() -> None:
    pcm = tone(300) + silence(400) + tone(1500)  # "ok," then a sentence
    assert len(speech_spans(pcm)) == 1


def test_silence_or_tiny_audio_is_one_span() -> None:
    assert speech_spans(silence(1000)) == [Span(0, RATE * 2)]
    assert speech_spans(b"\x00\x00" * 10) == [Span(0, 20)]


def test_same_language_neighbours_join_and_a_change_of_language_splits() -> None:
    pieces = [
        Piece(Span(0, 10), "ನನಗೆ ಗಂಟಲು ನೋವು ಇದೆ.", "kn", 1.0),
        Piece(Span(10, 20), "ಶೀತ ಇಲ್ಲ.", "kn", 0.9),
        Piece(Span(20, 30), "How long have you been feeling this?", "en", 1.0),
        Piece(Span(30, 35), "  ", "en", 1.0),  # nothing recognised: dropped
        Piece(Span(35, 40), "ನಾಲ್ಕು ದಿನ.", "kn", 0.95),
    ]
    out = join_same_language(pieces)
    assert [(p.language, p.text) for p in out] == [
        ("kn", "ನನಗೆ ಗಂಟಲು ನೋವು ಇದೆ. ಶೀತ ಇಲ್ಲ."),
        ("en", "How long have you been feeling this?"),
        ("kn", "ನಾಲ್ಕು ದಿನ."),
    ]
    assert out[0].span == Span(0, 20) and out[0].language_confidence == 0.9  # the weaker confidence is kept


def test_unknown_language_is_never_merged_into_a_neighbour() -> None:
    pieces = [Piece(Span(0, 10), "ಹೌದು", "kn", 1.0), Piece(Span(10, 20), "hmm", None, None)]
    assert len(join_same_language(pieces)) == 2
