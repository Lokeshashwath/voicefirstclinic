# AI Provider Layer: Provider-Independent by Design

> **Principle:** Speech recognition, language detection, translation, text-to-speech, LLM
> processing and clinical extraction are **six separate capabilities**. Each has its own
> interface, its own provider choice, its own per-language routing, and its own fallback
> chain. Changing one never requires touching another or rebuilding the application.
> Choose each one on measured accuracy, latency and cost.

Decision record: [ADR-0003](docs/adr/0003-independent-ai-provider-layer.md).

---

## 1. Why each capability is independent

Indic-language quality varies a lot by vendor *and* by language. The best Kannada ASR
may not come from the vendor with the best Hindi TTS, and the best clinical LLM is
usually a third vendor again. Coupling them, for example "use Vendor X for everything",
locks in that vendor's weakest capability. So:

- `ASR_PROVIDER__kn` can differ from `ASR_PROVIDER__hi`.
- Translation can be one vendor for `kn→en` and another for `en→kn`.
- TTS voices are chosen per language and gender.
- LLM model choice is per **task** (scribe extraction, prescription parse, discharge draft, history Q&A).

## 2. Interfaces (Python, `apps/api/app/ai/interfaces/`)

All interfaces are async and return Pydantic result types that carry provenance metadata.

```python
class ProviderMeta(BaseModel):
    provider: str            # "google", "sarvam", "anthropic", "mock", ...
    model: str | None
    is_mock: bool            # True for development-only mocks; surfaced to UI
    latency_ms: int
    request_id: str | None   # vendor request id, for support tickets (never PHI)

class ASRProvider(Protocol):
    capabilities: ASRCapabilities        # languages, streaming, diarization, word_confidence, max_audio_s
    async def transcribe(self, audio: AudioInput, language: LanguageCode | None,
                         hints: ASRHints) -> ASRResult: ...
    async def stream(self, frames: AsyncIterator[bytes], language: LanguageCode | None,
                     hints: ASRHints) -> AsyncIterator[ASRPartial | ASRFinal]: ...   # optional

class LanguageIdProvider(Protocol):
    async def detect_audio(self, audio: AudioInput, candidates: list[LanguageCode]) -> LanguageIdResult: ...
    async def detect_text(self, text: str, candidates: list[LanguageCode]) -> LanguageIdResult: ...

class TranslationProvider(Protocol):
    capabilities: MTCapabilities         # language pairs, glossary support, domain models
    async def translate(self, text: str, source: LanguageCode, target: LanguageCode,
                        glossary: Glossary | None) -> TranslationResult: ...

class TTSProvider(Protocol):
    capabilities: TTSCapabilities        # languages, voices, formats, ssml
    async def synthesize(self, text: str, language: LanguageCode, voice: VoiceSpec,
                         format: AudioFormat) -> TTSResult: ...

class LLMProvider(Protocol):
    capabilities: LLMCapabilities        # structured_output, citations, max_context, streaming
    async def generate_structured(self, task: LLMTask, schema: type[BaseModel],
                                  inputs: LLMInputs) -> StructuredResult: ...
    async def answer_with_citations(self, task: LLMTask, question: str,
                                    documents: list[SourceDocument]) -> CitedAnswer: ...

class ClinicalExtractionProvider(Protocol):
    # Usually composed from an LLMProvider + rules, but replaceable by a dedicated
    # clinical NLP service (e.g. a medical NER API) without touching callers.
    async def extract_note(self, transcript: Transcript, context: PatientContext) -> ScribeDraft: ...
    async def parse_prescription(self, text: str, context: PatientContext) -> PrescriptionDraft: ...
    async def draft_discharge(self, inputs: DischargeInputs) -> DischargeDraft: ...
```

Rules:
- Application modules import **only** from `app.ai.interfaces` and call `ai.get(capability, ...)`.
- Vendor SDK imports are allowed only inside `app/ai/adapters/<vendor>/`. An `import-linter` contract enforces this.
- Adapters translate vendor errors into `ProviderError(kind=transient|rate_limited|invalid_input|auth|unsupported|refused)`. They never leak vendor payloads upward.

## 3. Configuration and routing

```dotenv
# One provider per capability, with optional per-language overrides (double underscore = override key)
AI_ASR_PROVIDER=google
AI_ASR_PROVIDER__kn=sarvam
AI_ASR_FALLBACK=azure,google

AI_LANGID_PROVIDER=google

AI_MT_PROVIDER=google
AI_MT_PROVIDER__kn-en=ai4bharat
AI_MT_PROVIDER__en-kn=ai4bharat
AI_MT_FALLBACK=google

AI_TTS_PROVIDER=azure
AI_TTS_VOICE__kn=kn-IN-<voice-name>
AI_TTS_VOICE__hi=hi-IN-<voice-name>

AI_LLM_PROVIDER=anthropic
AI_LLM_MODEL=claude-opus-5-5                 # default for every task
AI_LLM_MODEL__scribe_extract=                # optional per-task override, set after evaluation
AI_LLM_MODEL__history_qa=
AI_EXTRACTION_PROVIDER=llm                   # "llm" = composed from AI_LLM_*; or a dedicated clinical NLP adapter

AI_ALLOW_MOCK=true                           # MUST be false in production; startup check enforces it
```

Resolution order: **organization override** (DB `ai_provider_settings`, Phase 6) → **language/pair/task override** (env) → **capability default** (env) → **fallback chain** (on transient errors only).

- Fallback is **only** for `transient` / `rate_limited` errors. An `invalid_input` or `refused` error is not retried on another vendor silently; it is surfaced.
- A fallback that happened is recorded in `ai_usage_records.fallback_from` and in the response `meta`.
- `is_mock=true` anywhere in a response forces the UI's development-only banner.

## 4. Candidate providers to evaluate (verify before choosing)

Vendor capabilities, language coverage, pricing and data-residency terms change often.
**This table lists candidates to benchmark, not verified facts.** Confirm current Kannada
and Hindi support, medical-vocabulary handling, data-retention terms and Indian
data-residency options before signing anything.

| Capability | Candidates | Notes to check |
|---|---|---|
| ASR (kn, hi, en) | Sarvam AI, Google Cloud Speech-to-Text, Microsoft Azure AI Speech, AI4Bharat IndicConformer (self-host), Bhashini (Govt. of India), Whisper-family models (self-host) | Streaming support, word confidences, code-mixing (Kanglish/Hinglish), medical term accuracy, diarization |
| Language ID | ASR vendor's built-in LID, Google, Azure, AI4Bharat IndicLID (self-host) | Short-utterance accuracy, code-mixed speech |
| Translation | Google Cloud Translation, Azure Translator, Sarvam AI, AI4Bharat IndicTrans2 (self-host), Bhashini, LLM-based translation | Glossary/terminology support, numeric fidelity, en↔kn quality |
| TTS | Azure AI Speech, Google Cloud TTS, Sarvam AI, AI4Bharat Indic Parler-TTS (self-host) | Natural kn/hi voices, latency to first audio, pronunciation of drug names |
| LLM | Anthropic Claude (default adapter), other hosted LLMs, self-hosted open models (via vLLM) | Structured-output reliability, citation support, refusal behaviour, retention terms |
| Clinical extraction | LLM-composed (default), dedicated medical NER APIs | Precision on medications and dosages, provenance support |
| Drug interactions | **Licensed clinical knowledge source only** (e.g. a commercial drug database licensed for India, or CDSCO-aligned data); not an LLM | Licensing, update cadence, Indian brand coverage |

**Drug interaction checks never come from an LLM.** The `DrugKnowledgeProvider`
interface (Phase 4) wraps a validated, licensed source. With no source configured, the UI
says "Interaction check unavailable: no validated source configured". It never shows
"no interactions found".

## 4a. Implemented adapters

| Adapter | Capabilities | Status |
|---|---|---|
| `mock` | all six | Development only, labelled everywhere, refused in production |
| `sarvam` | ASR (`saaras:v4`, 23 languages), language ID (text, 11), MT (`mayura:v1` for the 11 voice languages, `sarvam-translate:v1` for any pair outside them), TTS (`bulbul:v4-flash`, 11) | Phase 2, widened in Phase 3. See [ADR-0013](docs/adr/0013-sarvam-ai-voice-and-translation.md) for configuration, limits and the data-handling actions required before real patient data |
| `openai` | LLM (`OPENAI_MODEL`, Responses API): structured output in strict JSON-schema mode, validated again; cited answers as quoted segments that the history service verifies against the records. `store=false`. | Added 2026-11-29 as an alternative to Claude for all LLM tasks. See [ADR-0021](docs/adr/0021-openai-llm-adapter.md). Not on the per-organization approved list until it passes the clinical evaluation |
| `anthropic` | LLM (`claude-opus-5-5`): structured output via `messages.parse`; cited answers via `document` blocks with citations (Phase 4 history Q&A) | Phase 3, used by the scribe; Phase 4 tasks `rx_parse`, `discharge_draft`, `history_summary`, `history_qa`. See [ADR-0015](docs/adr/0015-anthropic-claude-llm-for-scribe.md) and § 7.1 |

Live captions use Sarvam's realtime speech-to-text WebSocket (`/speech-to-text-realtime/ws`, beta; the account
must be enabled by Sarvam), one session per turn, `language_code=auto`. `SARVAM_STT_STREAM_TYPE` is `balanced`
(default) or `fast`. If the stream is refused or fails, the turn's buffered audio goes through the REST call
instead. See [ADR-0019](docs/adr/0019-live-captions-streaming-asr.md).

To route a capability to Sarvam: `AI_ASR_PROVIDER=sarvam` (and/or `AI_LANGID_PROVIDER`, `AI_MT_PROVIDER`,
`AI_TTS_PROVIDER`) plus `SARVAM_API_KEY`. Startup fails with a clear message if a routed adapter has no key.
To route the scribe to Claude: `AI_LLM_PROVIDER=anthropic` plus `ANTHROPIC_API_KEY`. The scribe calls
`Capability.LLM` directly (structured extraction); `AI_EXTRACTION_PROVIDER` is reserved for Phase 4.

Every translation call passes through `app/ai/safety/protect.py` first: known medicine names become numbered
placeholders and come back in their original spelling, because MT transliterates and sometimes changes them.

## 5. Development-only mock providers

`app/ai/adapters/mock/` implements every interface deterministically for tests and local dev:
- ASR returns scripted transcripts from synthetic fixtures (keyed by test audio hash), or echoes the `X-Mock-Transcript` header in tests.
- MT uses a tiny synthetic phrase table, and otherwise returns `[MOCK kn→en] <original text>`.
- TTS returns a short generated tone WAV.
- LLM returns schema-valid drafts built from fixture transcripts, with obvious `MOCK` markers.
- Every result has `meta.is_mock = true`.

The production guard in `core/config.py` fails startup when `APP_ENV=production`
and any capability resolves to `mock`, or `AI_ALLOW_MOCK=true`.

## 6. Medical-terminology safety layer (`app/ai/safety/`)

This runs around translation and extraction, whichever vendor is selected:

1. **Term protection:** before MT, detect drug names (catalogue + fuzzy match), numbers,
   units (mg, ml, mcg, IU), frequencies (BD, TDS, OD, SOS) and lab values. Replace them with
   placeholders, translate, then restore them. Protected terms are never sent through MT
   in a way that could alter them.
2. **Numeric and unit consistency:** every number and unit in the source must appear in
   the target. Any mismatch is a hard warning (`warning=numeric_mismatch`).
3. **Quality estimation:** back-translation similarity plus vendor confidence plus ASR word
   confidence give `confidence ∈ [0,1]` and a band of `high`, `medium` or `low`. Low
   confidence produces an "Uncertain translation, please confirm" UI state.
4. **Glossary:** organization-level `translation_glossary` (term, language, preferred
   rendering). Doctor corrections can be promoted into it, with approval.
5. **Never guess:** if ASR confidence on a token that looks like a drug or dose is below
   threshold, the system shows the token as `[unclear]` and asks for clarification.

## 7. LLM usage patterns

| Task | Pattern | Output contract |
|---|---|---|
| Scribe extraction | Structured output against a strict JSON schema | `ScribeDraft`: sections → items `{value, provenance, source_segment_ids[], confidence}`, `not_documented` flags |
| Section regeneration | Same schema, restricted to one section, with the doctor's edits as fixed context | Single section |
| Prescription parse | Structured output | `PrescriptionDraft`: items + `clarifications[]` (never filled guesses) |
| Discharge draft | Structured output from provided records + dictation only | `DischargeDraft`: every section has `sources[]`, or else `not_documented` |
| History Q&A | Retrieval over the patient's own records + answer **with citations** | `CitedAnswer`: text spans → `record_id` / `document_id` citations; "not found in records" when unsupported |
| History summary | Structured output with per-item `source_record_ids` | Timeline + summary |

Post-validation (in our code, not the model): any item whose `source_segment_ids` or
`source_record_ids` don't exist, or whose cited text isn't actually in the source, is
**dropped and logged** as a validation failure. It is never shown as a fact.

### 7.1 Anthropic Claude adapter notes (default LLM adapter)

These are implementation notes for `app/ai/adapters/anthropic/`. Use the official
`anthropic` Python SDK. Check the live API docs during Phase 3, because the API changes.

- **Model:** default `claude-opus-5-5` for all tasks, configurable per task via
  `AI_LLM_MODEL__<task>`. Any switch to a smaller model (e.g. `claude-sonnet-5-5` or
  `claude-haiku-5-5` for low-latency translation-adjacent tasks) is the product owner's
  decision, backed by numbers from the eval harness (§ 8).
- **Structured extraction:** use structured outputs (`output_config.format` with a JSON
  schema, or the SDK's `messages.parse()` with the Pydantic model). Alternatively use a tool with
  `strict: true` and `tool_choice: auto`. Forced `tool_choice` (`any`/`tool`) is rejected on
  current models. Assistant-message prefill is not supported. Validate the result against
  the schema again in our code.
- **Thinking and effort:** current models run adaptive thinking that cannot be
  disabled. Control depth and cost with `output_config.effort`, and set it explicitly per
  task (the default differs by model). Do not send `temperature`/`top_p`/`top_k`, as these are
  rejected on current models and API versions.
- **Citations for history Q&A:** pass patient records as `document` content blocks with
  `citations: {enabled: true}`. Citations are incompatible with structured-output format,
  so Q&A uses the citations path and summaries use the structured path.
- **Refusals:** always check `stop_reason` before reading content, and handle `"refusal"`
  as a `ProviderError(kind=refused)`. Never treat it as an empty result. The server-side
  fallback option (`fallbacks`) may be enabled. If enabled, record it in metadata.
- **Streaming:** use streaming for long discharge drafts (large `max_tokens`) to avoid HTTP timeouts.
- **Prompt caching:** keep the system prompt and schema byte-stable (no timestamps or
  per-request IDs in the prefix). Put the volatile transcript last. Verify with
  `usage.cache_read_input_tokens`.
- **Errors:** map SDK exception classes (rate limit, overloaded, 5xx, connection) to
  `transient`/`rate_limited`, and 400-class errors to `invalid_input`. Don't string-match messages.
- **Data handling:** before any real patient data flows, confirm the organization's API
  data-retention configuration and contractual terms, and assess cross-border transfer under
  DPDP. Do not use beta features that are not eligible for the retention terms you need. If
  you need inference location pinning, check which regions the `inference_geo` parameter
  supports at that time. Record the decision in an ADR.

## 8. Evaluation harness (`app/ai/eval/`)

Choose providers by measurement, not marketing.

- **Golden sets (synthetic only):** scripted doctor–patient dialogues in kn, hi, en and
  code-mixed speech, recorded by consenting staff or volunteers or generated with TTS. Each comes with reference
  transcripts, reference translations, and reference scribe and prescription outputs.
- **Metrics:**
  - ASR: WER/CER per language, **medical-term error rate** (drug names, doses), latency p50/p95.
  - MT: chrF++/COMET (where available), numeric-fidelity rate, protected-term preservation rate, human rating sample.
  - TTS: time to first audio, MOS-style rating by native speakers, drug-name pronunciation.
  - LLM extraction: field-level precision/recall, **hallucination rate** (items without a source),
    `not_documented` correctness, clarification recall on ambiguous prescriptions.
  - Cost per consultation-minute, per capability.
- **CLI:** `uv run python -m app.ai.eval run --capability asr --language kn --providers sarvam,google,azure`
  writes a Markdown + JSON report to `apps/api/eval-reports/` (git-ignored if it contains audio refs).
- **Gate:** a provider change in production config requires an eval report showing no
  regression on the safety metrics (medical-term error, numeric fidelity, hallucination rate).

## 9. Usage metering

Every provider call writes `ai_usage_records`: organization, user, capability, provider,
model, language/pair, units (audio seconds, characters, input/output tokens), latency,
estimated cost (from a configurable price table, **never hardcoded**), `is_mock`,
`fallback_from`, outcome. This feeds the dashboard's "AI usage statistics", the Reports
page, and Phase 6 subscription limits.

## 10. Adding a new language

Languages come in two tiers, defined once in `apps/api/app/core/languages.py` (mirrored in
`apps/web/src/lib/languages.ts`): **voice** languages have speech in, text language ID, translation and
spoken playback; **text-only** languages have speech in and translation, but no playback (turns return
`text_only: true`) and must be selected, not detected. Right-to-left languages are flagged for display.

1. Add the code to the registry (both files: name, native name, tier, direction), then to `SUPPORTED_LANGUAGES`.
2. Confirm each capability has a provider supporting it. The `/api/v1/ai/capabilities` endpoint lists coverage per capability.
3. Add the TTS voice mapping (`SARVAM_TTS_VOICES`, voice tier only). For any tier, add a Noto font for a new script
   (`app/pdf/fonts/`, `SCRIPT_FONTS`), its digits in `app/ai/safety/terms.py`, and a consent-notice draft
   (`app/modules/consent/notices.json`, `reviewed: false` until a native speaker signs it off).
4. Add golden-set samples and run the eval harness.
5. Beyond the registry, fonts and digits above, no code change is needed unless a new vendor adapter is.

## 11. Adding a new vendor adapter

1. Create `app/ai/adapters/<vendor>/` implementing one or more interfaces.
2. Declare `capabilities` (languages, streaming, confidences).
3. Map vendor errors to `ProviderError` kinds.
4. Add contract tests: the shared interface test suite in `tests/ai_validation/contracts/` runs against every adapter (recorded fixtures; live calls only with `RUN_LIVE_AI_TESTS=1`).
5. Register it in `registry.py`, document the env vars in `.env.example`, and run the eval harness.
