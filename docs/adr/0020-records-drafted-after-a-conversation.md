# ADR-0020: A conversation from the patient's page drafts the note and the prescription

- **Status:** Accepted (engineering); clinician review requested
- **Date:** 2026-11-29
- **Deciders:** Engineering; owner and a clinician to review

## Context
The owner asked for a "Start conversation" button on every patient page, with the conversation saved in the
patient's record. When the conversation ends, the AI should document the patient's symptoms and the medicines
prescribed, and the doctor checks and approves before anything is saved as final.

The pieces already existed: a consultation owns a translation session (Phase 3), stopping it drafts a clinical
note from the transcript (scribe, with provenance and source segments), and a prescription can be drafted from
a dictation with clarifications for anything ambiguous (Phase 4). What was missing was one entry point and the
prescription draft from the conversation itself.

## Decision
- **The patient page's button is "Start conversation" and creates a consultation.** It is the record's own
  conversation: transcripts, consent and drafts are linked to the patient and the encounter. The patient's
  language is detected per turn by default (the expected language comes from the record), so the live
  translator's rules apply (ADR-0018, ADR-0019). A separate translator-only conversation per patient was
  built first and removed again: two lists for the same thing would confuse.
- **"Finish & draft records" drafts two documents in background jobs:**
  - the clinical note (unchanged scribe pipeline): symptoms and history as `patient_reported` items with their
    source segments, `not_documented` where nothing was said, doctor-only sections left to the doctor;
  - a prescription draft (`prescription.from_consultation`, new) from the **doctor's turns only**. What the
    patient says about medicines they already take is history, not an order.
- **Only order-like sentences are parsed.** A doctor's sentence is passed to the prescription parser only when
  it names a known medicine or a strength/dose, or gives a frequency. Questions and advice ("How many days?",
  "Drink water") never become items. The parser's rules then apply unchanged: ungrounded fields are dropped and
  every ambiguity becomes a clarification.
- **No empty drafts.** If the doctor named no medicine, no prescription is created.
- **Nothing is final until the doctor approves.** Both documents are `draft`. The prescription needs every item
  verified and every clarification answered before approval (step-up where the clinic requires MFA), exactly as
  for a dictated prescription. The job runs as `actor_type=ai_job`, which has no approval permission.

## Consequences
- With the development mocks (no `ANTHROPIC_API_KEY`), both drafts are mock output and are labelled so. The
  prescription mock is the deterministic dictation parser, so its items are taken from the doctor's words; the
  note mock copies patient statements verbatim. Real drafting needs the Claude key.
- A medicine the doctor orders only vaguely ("continue the same tablets") is not drafted; the doctor adds it.
- Needs a clinician's review of the order-sentence filter on real consultations.
