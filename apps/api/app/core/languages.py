"""Languages the platform supports, in two tiers.

Voice languages (11) work end to end: speech in, text language ID, translation and speech out.
Text-only languages (12) have speech in and translation but no spoken playback and no text language ID
(Sarvam, 2026-11): the translation is shown as text and the language must be chosen, not detected.

Codes are ISO 639-1 where one exists, else ISO 639-3 (brx, doi, kok, mai, mni, sat). Adapters map them
to vendor codes (Odia is ``or`` here, ``od-IN`` at Sarvam). ``SUPPORTED_LANGUAGES`` in the environment
selects which of these a deployment enables.
"""

from __future__ import annotations

from typing import Literal, get_args

Language = Literal[
    # voice
    "en", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te",
    # text only
    "as", "brx", "doi", "kok", "ks", "mai", "mni", "ne", "sa", "sat", "sd", "ur",
]  # fmt: skip
LANGUAGE_CODES: tuple[str, ...] = get_args(Language)

VOICE_LANGUAGES: frozenset[str] = frozenset(
    {"en", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te"}
)
TEXT_ONLY_LANGUAGES: frozenset[str] = frozenset(LANGUAGE_CODES) - VOICE_LANGUAGES
# Written right to left (Perso-Arabic script, as the translator produces them).
RTL_LANGUAGES: frozenset[str] = frozenset({"ks", "ur"})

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
    "as": ("Assamese", "অসমীয়া"),
    "brx": ("Bodo", "बड़ो"),
    "doi": ("Dogri", "डोगरी"),
    "kok": ("Konkani", "कोंकणी"),
    "ks": ("Kashmiri", "کٲشُر"),
    "mai": ("Maithili", "मैथिली"),
    "mni": ("Manipuri", "ꯃꯤꯇꯩꯂꯣꯟ"),
    "ne": ("Nepali", "नेपाली"),
    "sa": ("Sanskrit", "संस्कृतम्"),
    "sat": ("Santali", "ᱥᱟᱱᱛᱟᱲᱤ"),
    "sd": ("Sindhi", "सिन्धी"),
    "ur": ("Urdu", "اردو"),
}
assert set(LANGUAGE_NAMES) == set(LANGUAGE_CODES)


def has_voice(code: str) -> bool:
    return code in VOICE_LANGUAGES


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, (code, code))[0]
