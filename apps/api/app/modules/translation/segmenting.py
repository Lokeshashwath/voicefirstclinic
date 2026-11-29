"""Splitting a hands-free turn where the speaker may have changed (ADR-0018 addendum).

In a real conversation the doctor and the patient often answer each other within a third of a second, so one
voice-detected turn can hold both speakers. Speech recognition run over the whole turn picks one language for
all of it (and writes the other language phonetically in that script), so the speaker could not be told apart.

Here the turn is cut at its short pauses; each piece is recognised on its own, and neighbouring pieces in the
same language are joined again. A change of language is a change of speaker; pauses within one speaker's
speech simply rejoin. Pure functions over 16 kHz mono PCM16; no AI calls.
"""

from __future__ import annotations

import itertools
import math
from array import array
from dataclasses import dataclass

FRAME_MS = 20
MIN_PAUSE_MS = 250  # gaps between speakers are often 250-500 ms
MIN_PIECE_MS = 700  # shorter pieces ("ok", "sir") are too short to tell the language: joined to a neighbour
MAX_PIECES = 12  # bounds recognition calls per turn
MIN_SPEECH_RMS = 200.0  # int16 units: below this a frame is silence whatever the noise floor


@dataclass(frozen=True)
class Span:
    start: int  # byte offsets into the PCM
    end: int


def _frame_rms(pcm: bytes, sample_rate: int) -> list[float]:
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    size = sample_rate * FRAME_MS // 1000
    out = []
    for i in range(0, len(samples) - size + 1, size):
        frame = samples[i : i + size]
        out.append(math.sqrt(sum(s * s for s in frame) / size))
    return out


def speech_spans(pcm: bytes, sample_rate: int = 16000, min_pause_ms: int = MIN_PAUSE_MS) -> list[Span]:
    """The turn cut in the middle of every pause of at least ``min_pause_ms``; short pieces joined to a
    neighbour. One span covering everything when there is no usable pause."""
    whole = [Span(0, len(pcm))]
    rms = _frame_rms(pcm, sample_rate)
    if len(rms) < 2:
        return whole
    ordered = sorted(rms)
    floor = ordered[len(ordered) // 10]  # background: the quietest tenth
    loud = ordered[len(ordered) * 9 // 10]  # speech level
    # Pauses can be a small share of a busy conversation, so the floor may land in speech: cap the
    # threshold relative to the speech level.
    threshold = max(min(floor * 3.0, loud * 0.15), MIN_SPEECH_RMS)
    speech = [r >= threshold for r in rms]
    if not any(speech):
        return whole
    frame_bytes = sample_rate * FRAME_MS // 1000 * 2
    min_pause = max(1, min_pause_ms // FRAME_MS)
    first = speech.index(True)
    last = len(speech) - 1 - speech[::-1].index(True)
    cuts: list[int] = []
    i = first
    while i <= last:
        if speech[i]:
            i += 1
            continue
        j = i
        while j <= last and not speech[j]:
            j += 1
        if j - i >= min_pause:
            cuts.append(((i + j) // 2) * frame_bytes)
        i = j
    bounds = [0, *cuts, len(pcm)]
    spans = [Span(a, b) for a, b in itertools.pairwise(bounds) if b > a]
    spans = _join_short(spans, sample_rate)
    if len(spans) > MAX_PIECES:  # too many pauses: only cut at the longer ones
        return speech_spans(pcm, sample_rate, min_pause_ms * 2)
    return spans


def _join_short(spans: list[Span], sample_rate: int) -> list[Span]:
    min_bytes = sample_rate * 2 * MIN_PIECE_MS // 1000
    out = list(spans)
    changed = True
    while changed and len(out) > 1:
        changed = False
        for k, span in enumerate(out):
            if span.end - span.start >= min_bytes:
                continue
            if k + 1 < len(out):  # join forward: a short opener ("ok, ...") belongs to what follows
                out[k : k + 2] = [Span(span.start, out[k + 1].end)]
            else:
                out[k - 1 : k + 1] = [Span(out[k - 1].start, span.end)]
            changed = True
            break
    return out


@dataclass
class Piece:
    """A run of the turn in one language: one speaker's contribution."""

    span: Span
    text: str
    language: str | None
    language_confidence: float | None


def join_same_language(pieces: list[Piece]) -> list[Piece]:
    """Neighbouring pieces in the same language are one speaker continuing; empty pieces are dropped. A piece
    whose language is unknown stays on its own (it will be refused, never guessed into a neighbour)."""
    out: list[Piece] = []
    for piece in pieces:
        if not piece.text.strip():
            continue
        prev = out[-1] if out else None
        if prev is not None and piece.language is not None and prev.language == piece.language:
            confs = [c for c in (prev.language_confidence, piece.language_confidence) if c is not None]
            out[-1] = Piece(
                Span(prev.span.start, piece.span.end),
                f"{prev.text.strip()} {piece.text.strip()}",
                prev.language,
                min(confs) if confs else None,
            )
        else:
            out.append(piece)
    return out
