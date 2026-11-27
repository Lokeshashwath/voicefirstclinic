"""Translation confidence from vendor-independent signals.

Sarvam (and many MT vendors) return no confidence score, so confidence is estimated from:
- back-translation similarity (chrF, character n-gram F-score) between the source and the
  source re-derived from the translation,
- the fidelity warnings from ``terms.check_translation``,
- language-detection confidence when the language was auto-detected.

Bands are deliberately conservative. A high-severity warning always gives ``low``.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from app.ai.safety.terms import Warning

Band = Literal["high", "medium", "low"]

HIGH_THRESHOLD = 0.75
MEDIUM_THRESHOLD = 0.5
LOW_LANGUAGE_CONFIDENCE = 0.6


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text)).strip()


def chrf(hypothesis: str, reference: str, max_n: int = 6, beta: float = 2.0) -> float:
    """Character n-gram F-score in [0, 1] (Popović 2015), whitespace-insensitive."""
    hyp, ref = _normalize(hypothesis).replace(" ", ""), _normalize(reference).replace(" ", "")
    if not hyp or not ref:
        return 1.0 if hyp == ref else 0.0
    precisions, recalls = [], []
    for n in range(1, max_n + 1):
        h = Counter(hyp[i : i + n] for i in range(len(hyp) - n + 1))
        r = Counter(ref[i : i + n] for i in range(len(ref) - n + 1))
        if not h or not r:
            continue
        overlap = sum((h & r).values())
        precisions.append(overlap / sum(h.values()))
        recalls.append(overlap / sum(r.values()))
    if not precisions:
        return 0.0
    precision, recall = sum(precisions) / len(precisions), sum(recalls) / len(recalls)
    if precision == 0 and recall == 0:
        return 0.0
    b2 = beta * beta
    return (1 + b2) * precision * recall / (b2 * precision + recall)


@dataclass(frozen=True)
class Confidence:
    score: float | None
    band: Band
    warnings: list[Warning]


def assess(
    *,
    source: str,
    back_translation: str | None,
    term_warnings: list[Warning],
    language_confidence: float | None = None,
) -> Confidence:
    warnings = list(term_warnings)
    score: float | None = None
    if back_translation is not None:
        score = round(chrf(back_translation, source), 3)
        if score < MEDIUM_THRESHOLD:
            warnings.append(
                Warning(
                    "back_translation_divergent",
                    "medium",
                    "The translation may not carry the original meaning. Please confirm with the patient.",
                    f"similarity {score:.2f}",
                )
            )
    if language_confidence is not None and language_confidence < LOW_LANGUAGE_CONFIDENCE:
        warnings.append(
            Warning(
                "low_language_confidence",
                "medium",
                "The spoken language was detected with low confidence. Check the selected language.",
                f"language confidence {language_confidence:.2f}",
            )
        )

    if any(w.severity == "high" for w in warnings):
        band: Band = "low"
    elif score is None:
        band = "medium"  # never claim "high" without a quality signal
    elif score >= HIGH_THRESHOLD:
        band = "high"
    elif score >= MEDIUM_THRESHOLD:
        band = "medium"
    else:
        band = "low"
    if band == "high" and any(w.severity == "medium" for w in warnings):
        band = "medium"
    return Confidence(score=score, band=band, warnings=warnings)
