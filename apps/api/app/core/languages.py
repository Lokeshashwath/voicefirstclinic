"""The languages the platform supports end to end (speech in, translation, language ID and speech out).

These are the 11 languages Sarvam covers on every capability (2026-11). Codes are ISO 639-1 / BCP-47
primary subtags; adapters map them to vendor codes (Odia is ``or`` here, ``od-IN`` at Sarvam).
``SUPPORTED_LANGUAGES`` in the environment selects which of these a deployment enables.
"""

from __future__ import annotations

from typing import Literal, get_args

Language = Literal["en", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te"]
LANGUAGE_CODES: tuple[str, ...] = get_args(Language)

# code -> (English name, name in its own script)
LANGUAGE_NAMES: dict[str, tuple[str, str]] = {
    "en": ("English", "English"),
    "hi": ("Hindi", "हिन्दी"),
    "bn": ("Bengali", "বাংলা"),
    "gu": ("Gujarati", "ગુજરાતી"),
    "kn": ("Kannada", "ಕನ್ನಡ"),
    "ml": ("Malayalam", "മലയാളം"),
    "mr": ("Marathi", "मराठी"),
    "or": ("Odia", "ଓଡ଼ିଆ"),
    "pa": ("Punjabi", "ਪੰਜਾਬੀ"),
    "ta": ("Tamil", "தமிழ்"),
    "te": ("Telugu", "తెలుగు"),
}
assert set(LANGUAGE_NAMES) == set(LANGUAGE_CODES)
