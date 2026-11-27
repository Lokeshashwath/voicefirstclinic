# ADR-0003: Independent provider interface per AI capability

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
Indic-language quality, latency and price vary a lot by vendor, language and capability. The best Kannada ASR, the best Hindi TTS and the best clinical LLM may come from three different vendors, and they change over time. Hardcoding a vendor creates lock-in and blocks quality improvements.

## Decision
Six separate interfaces (`ASRProvider`, `LanguageIdProvider`, `TranslationProvider`, `TTSProvider`, `LLMProvider`, `ClinicalExtractionProvider`), each with:
- its own provider selection via configuration, with **per-language, per-pair and per-task overrides** and per-org overrides (Phase 6)
- its own fallback chain (transient errors only)
- its own usage metering (`ai_usage_records`) with configurable cost tables
- a shared contract test suite that every adapter must pass

Vendor SDKs may be imported only in `app/ai/adapters/<vendor>/`. Provider choice is made by the evaluation harness (accuracy, medical-term error, numeric fidelity, latency, cost), not by assumption. Mock adapters exist for development, are always labelled `is_mock`, and are blocked in production.

## Alternatives considered
- **Single all-in-one vendor:** simpler, but locks in the vendor's weakest capability.
- **Third-party AI gateway or aggregator:** adds a dependency and a data processor, and still needs our safety layer.

## Consequences
- Swapping Kannada ASR, or the LLM, is a configuration change plus an eval report.
- More adapters to maintain. The contract suite keeps that manageable.
- The medical-terminology safety layer sits above the interfaces, so safety does not depend on which vendor is selected.
