# ADR-0013: Sarvam AI for speech, translation and voices (Phase 2)

- **Status:** Accepted for development. Production use with real patient data is **blocked** on the actions in § "Required before real patient data".
- **Date:** 2026-11-27
- **Deciders:** Product owner (chose Sarvam AI), engineering

## Context
Phase 2 needs speech recognition, language detection, translation and text-to-speech for Kannada,
Hindi and English. The product owner chose Sarvam AI, an Indian provider focused on Indic languages.
ADR-0003 requires each capability to sit behind its own interface, so Sarvam is one adapter per
capability and can later be replaced capability by capability.

## Decision
Route ASR, language ID, MT and TTS to Sarvam via `app/ai/adapters/sarvam/` (plain httpx against
the documented REST API, no SDK), configured by `SARVAM_*` environment variables:

| Capability | Sarvam endpoint / model (2026-11 docs) | Notes |
|---|---|---|
| ASR | `POST /speech-to-text`, `saaras:v4`, `mode=transcribe` | Auto-detects language (`language_code=unknown`) in the same call, so there's no separate LID call for audio. Medical key terms sent as `keyterms` (≤ 50). |
| Language ID (text) | `POST /text-lid` | Returns no confidence score. |
| MT | `POST /translate`, `mayura:v1`, `mode=formal`, `numerals_format=international` | Latin digits keep dose/number checks reliable. Formal mode is the clinical default (configurable). |
| TTS | `POST /text-to-speech`, `bulbul:v4-flash`, MP3 24 kHz | Voice per language configurable (`SARVAM_TTS_VOICES`). |

### What the adapter and pipeline compensate for
- **No translation confidence from the vendor.** Confidence comes from our vendor-independent checks (`app/ai/safety/`): back-translation chrF, numeric/dose fidelity (hard warning), medicine-name verification, and language-detection probability.
- **No word-level ASR confidence.** `[unclear]` token marking is unavailable with Sarvam. The doctor-facing safeguards are the medicine/dose list shown on every turn and the numeric check.
- **~30 s per STT request:** longer turns are split into 25 s chunks. 1000 characters per mayura request and 2500 per TTS request: text is split on sentence boundaries.
- Vendor errors are mapped to `ProviderError` kinds. Quota exhaustion is treated as non-retryable. Vendor messages never reach clients or logs, only the vendor error code and request id.

### Evaluation
`python -m app.ai.eval mt|asr --provider sarvam` measures numeric fidelity, medicine-name preservation,
back-translation agreement, round-trip (TTS→ASR) character error rate and latency on a synthetic clinical
set. With one vendor, the comparison is between Sarvam models and modes (e.g. `saaras:v4` vs `v3`,
`mayura:v1` vs `sarvam-translate:v1`, formal vs colloquial). A second vendor is added only if the safety
metrics fall short.

## Data handling: findings (public Sarvam pages, read 2026-11-27)
Sarvam's own pages conflict on several points, so these must be confirmed in writing with Sarvam:
- **Retention default:** "retained indefinitely" until an Owner sets a period (docs, data-retention page) vs "30 days after last access" (privacy policy). A **"No retention (0 days)"** option exists for Model APIs, set by the org Owner under workspace data policy.
- **Model training:** the privacy policy describes customer content as used for training **by default unless you opt out**. An Owner-only toggle turns it off. The trust center says data is never used to train models for other customers.
- **Location:** "India-only residency for Indian deployments" (Azure Central India per the trust center) vs possible US/EU transfers (privacy policy).
- **Health data:** the privacy policy says Sarvam does not knowingly collect health data. Clinical use must be covered by an enterprise agreement and a DPA (available on request under NDA).
- Certifications claimed: ISO 27001:2022, SOC 2 Type II. DPDP status is described inconsistently. No HIPAA/BAA.

## Required before real patient data
1. Workspace Owner sets Model API data retention to **No retention (0 days)**.
2. Owner turns **model training off** for the organisation.
3. Sign Sarvam's **DPA / enterprise agreement** covering health data, India-only processing, retention and breach notification. Record the signed terms here.
4. Native-speaker and clinical review of the Kannada and Hindi consent notices and of the eval set.
5. Run the eval harness with a real key and record the results in this ADR.

Until then: **synthetic data only**, as CLAUDE.md requires.

## Consequences
- One vendor for four capabilities is simpler to operate, but it's a concentration risk. The independent interfaces keep switching cheap.
- Back-translation doubles MT calls per turn. It can be switched off (`TRANSLATION_BACK_TRANSLATION=false`), in which case confidence is capped at "medium".

## Live evaluation (2026-11-28)
Synthetic clinical set (`app/ai/eval/golden_clinical.json`, en/kn/hi), run with the owner's key:
- **Translation (`mayura:v1`, 34 pairs):** medicine names kept exactly 3/16, because names are transliterated and
  sometimes changed ("Amoxicillin" became a different name in Hindi). Fixed with placeholder protection
  (`app/ai/safety/protect.py`): **16/16**. Numbers 83% exact; the misses are number words ("twice", "ಮೂರು").
  Back-translation confidence labels 18/34 as "low" although spot-checked translations are correct, so the
  bands need calibration against clinician judgement. Hindi output defaults to feminine verb forms when the
  source does not mark gender. Median latency 0.87 s.
- **Speech round trip (`bulbul:v4-flash` → `saaras:v4`, 17 clips):** character error rate en 7.5%, kn 21%,
  hi 34%, mostly script differences (medicine names in native script, "mg" spelled out). One real error: an
  invented trailing phrase on one Hindi clip. Numbers exact 88%. Median latency 0.44 s. Synthetic, clean audio:
  real clinic audio will do worse.
- **Coverage widened (Phase 3):** 23 languages. `sarvam-translate:v1` serves any pair outside mayura's 11;
  the 12 extra languages have no TTS and no text-lid, so they run text-only. text-lid returns no language for
  them (rather than a wrong one), which the app turns into "select the language manually".
