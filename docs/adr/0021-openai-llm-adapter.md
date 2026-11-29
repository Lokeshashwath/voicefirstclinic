# ADR-0021: OpenAI as a provider for the LLM capability

- **Status:** Accepted (engineering); clinical evaluation and data-processing terms pending
- **Date:** 2026-11-29
- **Deciders:** Owner (has an OpenAI API key), engineering

## Context
Note drafting, prescription parsing, discharge drafting and history summaries/Q&A ran on development mocks
because no Anthropic key was available. The owner has an OpenAI API key. The provider layer (ADR-0005) allows any
vendor per capability, behind `app/ai/interfaces/`.

## Decision
- New adapter `app/ai/adapters/openai/` for `Capability.LLM`, selected with `AI_LLM_PROVIDER=openai`. Only this
  package imports the `openai` SDK.
- **Structured output:** the Responses API with the target Pydantic schema in strict JSON-schema mode (all
  current schemas qualify; a schema that cannot be strict is sent non-strict). The reply is checked for a refusal
  or a cut-off first, then validated with Pydantic; a reply that fails is an error, never a partial draft. All
  downstream safety (grounding, source segments, `not_documented`, clarifications, doctor approval) is unchanged.
- **Cited answers:** OpenAI has no document-citation feature. The model returns segments with exact quotes and
  document ids; unknown ids are dropped in the adapter, and the history service keeps only quotes it finds in the
  cited record (the same check as for Claude).
- **Data handling:** clinical data stays in the user message, delimited, never in the instructions;
  `store=false` on every request; the data sent is pseudonymous (no name, phone or address, as before).
- **Models:** `OPENAI_MODEL`, with `OPENAI_MODEL__<TASK>` per task; reasoning effort per task for reasoning models.
- OpenAI is **not** added to the per-organization approved list (`AI_OVERRIDE_APPROVED`) until it passes the
  clinical evaluation (`python -m app.ai.eval`).

## Consequences
- Real drafting works with the owner's key; the "development only" banner disappears once no capability is mock.
- Before real patient data: confirm zero data retention and no training with OpenAI, sign a DPA, record the
  processor (docs/compliance/PROCESSORS.md), and run the clinical evaluation on the chosen model.
