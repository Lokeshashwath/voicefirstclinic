# ADR-0022: Faster live turns, measured speech accuracy, and clean text from natural speech

- **Status:** Accepted (engineering); real-voice evaluation pending
- **Date:** 2026-11-29
- **Deciders:** Owner ("do it whichever is better"), engineering

## Context
After a person stopped speaking, the listener waited about 3.3 s and then got everything at once: the transcript,
the translation, the confidence and the voice. The pipeline ran recognition → translation → back-translation →
speech synthesis one after another and sent results only at the end. Recognition accuracy had never been
measured. Natural speech (fillers, stumbles, code-mixing) reached the screen and the notes as heard.

## Decision

### A. Speed: send each result as soon as it exists
- `process_turn` takes an `emit` callback. The gateway sends `transcript.final` once the transcript is saved and
  `translation.final` (with `checking: true`) once the translation exists. The checks done in code (numbers,
  medicine names) are already applied at that point.
- The back-translation meaning check and speech synthesis then run **at the same time**: the check on its own
  database session, the voice on the main one. The check's result follows as `translation.update`. Until then the
  UI shows "Checking meaning…" and never claims a confidence.
- Hands-free turns that hold several speakers recognise their pieces in parallel.
- The browser's end-of-speech wait is about 520 ms (was 800 ms); the server already splits turns at 250 ms pauses.
- **Measured on real Sarvam (synthetic sentences, median from sending a turn):** before, everything at 3.30 s.
  After: transcript 0.02 s, translation 0.92–1.00 s, confidence 1.93–2.12 s, voice 2.13–2.30 s.

### B. Accuracy: measure first
- `python -m app.ai.eval speech --provider sarvam` runs `app/ai/eval/golden_speech.json`: 24 synthetic lines in
  English, Kannada, Hindi and code-mixed Kanglish/Hinglish, with medicines and numbers. Each line is spoken by the
  provider voice and recognised quiet and with synthetic room noise at 12 dB. It reports word/character error
  rate, language detection, numbers, medicine names, and English words kept in English letters. Scoring counts
  "two" = "2", "milligram" = "mg", nukta variants, and either script for an English word as the same.
- Baseline (2026-11-29): word error rate 1.3 % quiet / 4.0 % noisy; language 100 %; medicines 7/8; **English words
  in English letters 0/18**. Salbutamol was misheard ("Salbutol", "Salbutal") and Dolo misheard in noise.

### C. Accuracy: improvements, re-measured
- **Recognition mode by language** (`SARVAM_STT_MODE=auto`): Indian languages use Sarvam's `codemix` mode, so
  English words and medicine names stay in English letters (16/18, was 0/18). For example, "ನನಗೆ Penicillin
  allergy ಇದೆ" means the medicine and dose checks can read it. English uses `transcribe`, because `codemix` spells
  English numbers out ("six hundred and fifty"). When the language is unknown, `codemix` detects it, and a piece
  found to be English is recognised again in `transcribe`. Converting number words to digits was rejected:
  "650, one tablet" could become 651.
- **Per-conversation key terms** (`translation/keyterms.py`, up to 50, cached for 2 minutes):
  1. the patient's active medicines and allergies (names only);
  2. the clinic's approved glossary terms;
  3. the clinic's 15 most-prescribed medicines over 180 days;
  4. common outpatient medicines by commonness (`COMMON_MEDICINES`).

  Before this, the list was the first 50 medicines alphabetically, so Salbutamol and Pantoprazole were never
  hinted.
- **Medicine sound-alike flag** (`medicine_sound_alikes`): a word close to a known medicine without being one
  ("Salbutal") is shown as "did the speaker mean Salbutamol? Please confirm". The rule needs the same first letter,
  at least 5 letters and a similarity of at least 0.8. Across every test and document in the repository it flagged
  only true variant spellings. The transcript is never changed. Hints alone did not fix Salbutamol, so this flag is
  the safety net.
- **Microphone level hint:** "Too quiet" or "Too loud" on the speaker card, based on the last 2 s. Noise
  suppression, echo cancellation and automatic gain were already on.
- **Not done:** locking the patient's language. Detection was 100 % on the test set, and hands-free mode attributes
  speakers by language.

### D. Clean, ready text from natural speech (`translation/tidy.py`)
- After each turn, in the background (the conversation never waits), an LLM proposes a clean line (prompt
  `transcript_tidy/v1`). Only lines that contain a filler or a repeated word are sent; clean lines cost nothing.
- Code checks the proposal, and the line stays as heard unless every rule holds:
  - only words were removed (none changed, added, moved or translated);
  - each removed word is a listed filler or a repeat of a word that stays;
  - numbers, medicine names and negations are unchanged;
  - at most half the words are removed.

  Punctuation and capital letters may change.
- Stored in `transcripts.clean_text` and `clean_meta` (status, reason, provider, model, is_mock, prompt version),
  and audited as `translation.transcript_tidy`. `transcripts.text` is never changed. The UI shows the clean line
  labelled "cleaned · show as heard". The doctor's correction wins over both.
- The note and the prescription drafted after a conversation read: the doctor's correction, else the clean line,
  else the line as heard. The translation stays that of the heard line, because it was produced first.
- **On the real LLM (OpenAI, 10 synthetic disfluent lines):** 9 were cleaned. The model kept reduplications that
  carry meaning ("ರಾತ್ರಿ ರಾತ್ರಿ", "रोज़ रोज़"). One was kept as heard because "So" is not a listed filler. Each took
  about 1.5–2 s, in the background.

## Consequences
- Each turn makes one more LLM call when it has fillers or repeats (cost), and English pieces of unknown language
  make a second recognition call.
- All accuracy numbers come from synthetic voices and synthetic noise. They are an upper bound and a before/after
  yardstick, not a quality claim. Real-voice recordings of made-up sentences are the next step. Native speakers
  should review the Kannada and Hindi test lines and filler lists.
- Settings: `SARVAM_STT_MODE` (auto | transcribe | codemix | …), `TRANSCRIPT_TIDY` (true | false).
