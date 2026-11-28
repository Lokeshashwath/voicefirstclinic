# ADR-0015: Anthropic Claude as the LLM for the medical scribe

- **Status:** Accepted for development. Production use with real patient data is **blocked** on the actions in § "Required before real patient data".
- **Date:** 2026-11-28
- **Deciders:** Engineering (adapter); product owner (vendor and data terms, still to confirm)

## Context
Phase 3 drafts a structured 13-section clinical note from a consultation transcript. The model must return
schema-valid JSON reliably, cite the transcript segments behind every item, refuse rather than guess, and
sit behind the independent `LLM` interface (ADR-0003) so it can be swapped per task without touching the
scribe. AI_PROVIDERS.md § 7.1 names Claude as the default LLM adapter.

## Decision
- Adapter `app/ai/adapters/anthropic/` using the official `anthropic` Python SDK (1.x). The scribe calls
  `Capability.LLM` only; `AI_LLM_PROVIDER=anthropic` routes to it, `mock` stays the development default.
- Model `claude-opus-5-5` for all tasks; per-task override with `AI_LLM_MODEL__<task>`. A smaller model is a
  product-owner decision backed by eval numbers.
- Structured output through `messages.parse(output_format=<Pydantic model>)`. Our own validator then runs on
  the result anyway (`app/modules/scribe/validator.py`): items without a valid source segment are dropped,
  numbers must appear in the cited segments, patient statements cannot be labelled as doctor findings, and
  assessment, diagnosis and plan items are kept only if the doctor said them (otherwise they become
  unverified suggestions).
- No `temperature` and no forced tool choice (current models reject them). Depth is set with
  `output_config.effort`: `high` for `scribe_extract` and `scribe_section`, `medium` otherwise.
- Untrusted data (the transcript) goes only in a delimited user-message block, never in the instructions.
- `stop_reason == "refusal"` raises `ProviderError("refused")`; `max_tokens` raises `invalid_input`. Neither is
  ever treated as an empty note. SDK exception classes map to `transient`, `rate_limited`, `auth` and
  `invalid_input` without string matching.
- Not enabled yet: server-side fallbacks (the parse helper's support for them is not documented), citations
  (they arrive with the Phase 4 history Q&A, which uses the citations path instead of structured output),
  and prompt caching (the system prompt and schema are already byte-stable, so this is a small follow-up).

## Alternatives considered
- **Sarvam's LLM:** keeps all clinical data with one Indian vendor (Phase 2 already sends audio and text to
  Sarvam). Not evaluated yet for structured extraction and citation discipline; can be added as a second
  adapter and compared on the eval set without changing the scribe.
- **Self-hosted open model (vLLM):** maximum data control, but more operations work and weaker
  structured-output reliability today.

## Required before real patient data
These are to **confirm with Anthropic and record here**; none of them is assumed:
1. The organization's API data-retention configuration and contractual terms (including whether zero data
   retention applies to the features used, and that no beta feature outside those terms is used).
2. Where inference runs, and whether that is acceptable for Indian health data under the DPDP Act
   (cross-border transfer assessment). If location pinning is needed, check what the API offers at that time.
3. A signed data processing agreement.
4. A live run on synthetic consultations, reviewed by a clinician (the Phase 3 exit criterion).

## Consequences
- The note draft only exists if the LLM returns schema-valid output; the validator is the safety boundary,
  not the prompt. Validator metrics are reported per note in `ai_meta`.
- Clinical data reaches a second vendor (Sarvam for voice, Anthropic for the note) unless a single-vendor
  option is chosen later.
- Requires `ANTHROPIC_API_KEY`; until then the scribe runs on the labelled development mock.

## Update (Phase 4, 2026-11-28)
The same adapter now serves `rx_parse` (prescription dictation), `discharge_draft` and `history_summary`
(structured output) and `history_qa`, which uses Claude's document citations: each patient record is a plain-text
`document` block with `citations: {enabled: true}` (structured output cannot be combined with citations). The
service verifies every cited quote against the record and drops anything unverifiable. The data-handling actions
above apply to all of these tasks.
