"""Shared HTTP client, configuration and error mapping for Sarvam AI (https://docs.sarvam.ai).

Plain httpx against the documented REST API (no vendor SDK). Vendor error bodies are never
propagated upward: only the vendor error code and request id are kept, for support tickets.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

import httpx
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.ai.interfaces.common import ProviderError

PROVIDER = "sarvam"

# Our language codes -> Sarvam BCP-47 codes. Extend as languages are added.
_TO_SARVAM = {
    "en": "en-IN",
    "hi": "hi-IN",
    "kn": "kn-IN",
    "ta": "ta-IN",
    "te": "te-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
    "bn": "bn-IN",
    "gu": "gu-IN",
    "pa": "pa-IN",
    "or": "od-IN",  # Sarvam uses "od" for Odia; ISO 639-1 is "or"
    # Speech-to-text and sarvam-translate:v1 only (no TTS, no text-lid, not mayura:v1)
    "as": "as-IN",
    "brx": "brx-IN",
    "doi": "doi-IN",
    "kok": "kok-IN",
    "ks": "ks-IN",
    "mai": "mai-IN",
    "mni": "mni-IN",
    "ne": "ne-IN",
    "sa": "sa-IN",
    "sat": "sat-IN",
    "sd": "sd-IN",
    "ur": "ur-IN",
}
SUPPORTED_LANGUAGES = sorted(_TO_SARVAM)  # speech-to-text (saaras) and sarvam-translate:v1
# The 11 languages Sarvam covers on every capability: text-lid, mayura:v1 and bulbul TTS.
FULL_LANGUAGES = sorted(["en", "hi", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te"])


def to_sarvam(lang: str) -> str:
    try:
        return _TO_SARVAM[lang]
    except KeyError as exc:
        raise ProviderError(
            "unsupported", f"Language '{lang}' is not configured for Sarvam", provider=PROVIDER
        ) from exc


def from_sarvam(code: str | None) -> str | None:
    if not code:
        return None
    lang = code.split("-")[0].lower()
    return "or" if lang == "od" else lang


class SarvamSettings(BaseSettings):
    """SARVAM_* environment variables. Defaults follow Sarvam's documented recommendations (2026-11)."""

    model_config = SettingsConfigDict(env_prefix="SARVAM_", env_file=(".env", "../../.env"), extra="ignore")

    api_key: str = ""
    base_url: str = "https://api.sarvam.ai"
    timeout_s: float = 30.0
    stt_model: str = "saaras:v4"
    # auto: English speech in "transcribe" mode (numbers as digits: 650), Indian languages in "codemix" mode
    # (English words and medicine names stay in English letters: "ನನಗೆ Penicillin allergy ಇದೆ", which the
    # medicine and dose checks can read). Measured with `python -m app.ai.eval speech` (2026-11-29): codemix
    # spells English numbers out ("six hundred and fifty"), transcribe writes Indic speech's English words in
    # Indic script. Or one fixed mode for everything: transcribe | codemix | verbatim | translit.
    stt_mode: str = "auto"
    # Live captions: the realtime speech-to-text WebSocket (beta; the account must be enabled by Sarvam).
    # fast | balanced (Sarvam's default). "simulated" sends no partial results, so it is not offered here.
    stt_stream_type: str = "balanced"
    stt_realtime_timeout_s: float = 90.0  # a turn is at most 60 s of audio; this bounds a stalled session
    mt_model: str = "mayura:v1"
    # formal | modern-colloquial | classic-colloquial | code-mixed (mayura:v1).
    # Formal is the safest clinical default.
    mt_mode: str = "formal"
    # Used when either language is outside mayura:v1's 11 (it covers all 22 Indic languages + English).
    mt_wide_model: str = "sarvam-translate:v1"
    tts_model: str = "bulbul:v4-flash"
    tts_codec: str = "mp3"
    tts_sample_rate: int = 24000
    tts_pace: float = Field(default=0.95, ge=0.5, le=2.0)
    tts_preprocessing: bool = True
    # Voice per language (bulbul:v4-flash persona IDs from Sarvam's voice catalogue, 2026-11).
    # Override with SARVAM_TTS_VOICES='{"kn":"..."}'. The catalogue has no Malayalam or Odia persona and
    # no Tamil conversation voice; Sarvam documents that any v4 persona speaks the language given by
    # language_code, and a live call confirmed ml/or return audio. Have native speakers review the sound.
    tts_voices: dict[str, str] = {
        "en": "simran_en_customer",
        "hi": "shubh_hi_customer",
        "bn": "arnab_bn_conversation",
        "gu": "bhavik_gu_conversation",
        "kn": "chaitra_kn_conversation",
        "ml": "kavitha_te_conversation",
        "mr": "nilesh_mr_conversation",
        "or": "kavitha_te_conversation",
        "pa": "anand_pa_conversation",
        "ta": "gokul_ta_narration",
        "te": "kavitha_te_conversation",
    }


@lru_cache
def get_sarvam_settings() -> SarvamSettings:
    return SarvamSettings()


def config_problems() -> list[str]:
    return [] if get_sarvam_settings().api_key else ["SARVAM_API_KEY is not set"]


# Tests replace this to inject httpx.MockTransport.
TransportFactory = Callable[[], httpx.AsyncBaseTransport | None]
transport_factory: TransportFactory = lambda: None  # noqa: E731


def _client() -> httpx.AsyncClient:
    s = get_sarvam_settings()
    return httpx.AsyncClient(
        base_url=s.base_url,
        timeout=httpx.Timeout(s.timeout_s, connect=5.0),
        headers={"api-subscription-key": s.api_key},
        transport=transport_factory(),
    )


def _error_from_response(resp: httpx.Response) -> ProviderError:
    try:
        err = resp.json().get("error", {})
    except ValueError:
        err = {}
    code = str(err.get("code") or "unknown")
    request_id = err.get("request_id")
    detail = f"Sarvam API error {resp.status_code} ({code})" + (
        f", request {request_id}" if request_id else ""
    )
    if resp.status_code in (401, 403) or code in ("invalid_api_key_error", "authentication_error"):
        return ProviderError("auth", detail, provider=PROVIDER)
    if code == "insufficient_quota_error":
        return ProviderError("auth", detail + ": quota exhausted", provider=PROVIDER)
    if resp.status_code == 429:
        retry = resp.headers.get("retry-after")
        return ProviderError(
            "rate_limited",
            detail,
            provider=PROVIDER,
            retry_after_s=float(retry) if retry and retry.isdigit() else None,
        )
    if resp.status_code in (400, 404, 413, 422):
        return ProviderError("invalid_input", detail, provider=PROVIDER)
    return ProviderError("transient", detail, provider=PROVIDER)


async def post(
    path: str,
    *,
    json: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    files: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not get_sarvam_settings().api_key:
        raise ProviderError("auth", "SARVAM_API_KEY is not set", provider=PROVIDER)
    try:
        async with _client() as client:
            resp = await client.post(path, json=json, data=data, files=files)
    except httpx.TimeoutException as exc:
        raise ProviderError("transient", "Sarvam API timed out", provider=PROVIDER) from exc
    except httpx.TransportError as exc:
        raise ProviderError("transient", "Could not reach Sarvam API", provider=PROVIDER) from exc
    if resp.status_code >= 400:
        raise _error_from_response(resp)
    try:
        body: dict[str, Any] = resp.json()
    except ValueError as exc:
        raise ProviderError(
            "transient", "Sarvam API returned a non-JSON response", provider=PROVIDER
        ) from exc
    return body
