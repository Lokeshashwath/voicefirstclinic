# ADR-0018: Hands-free translation infers the speaker from the language

- **Status:** Accepted (engineering); clinician review requested
- **Date:** 2026-11-29
- **Deciders:** Engineering (Phase 2 follow-up); owner and a clinician to review

## Context
Push-to-talk turns ("Doctor speaking" / "Patient speaking") attribute every utterance reliably, but the doctor
needs a free hand to press a button. Hands-free mode needs two things: finding where speech starts and stops,
and knowing who spoke. Speaker role matters clinically. The scribe sets provenance from it
(`patient_reported` vs `doctor_observed`), so a wrong role puts a statement in the wrong voice in the record.

## Decision
- **Turn detection in the browser:** an energy detector on the existing 40 ms recorder frames (`src/lib/audio/vad.ts`)
  with an adaptive noise floor, a 320 ms pre-roll, an 800 ms silence hangover and a 55 s cap. It is held while
  the app is playing a translation, so the app never records its own voice. No model download, and no server
  dependency.
- **Speaker from language, on the server:** a turn sent with `speaker_role: "auto"` is attributed after language
  detection. The doctor's language means doctor, the patient's language means patient. Hands-free is offered and accepted
  when the patient's language is set and differs from the doctor's, or is on **Auto-detect** (the default). With a set
  language, a turn in a third language is refused. With Auto-detect, any clearly detected language other than the
  doctor's is the patient (who may switch language mid-conversation). A turn with language confidence below 0.6 is
  **refused** (an error, nothing stored) rather than guessed.
- **Visible provenance:** transcripts store `speaker_attribution` (`selected` | `language`); the conversation
  shows "speaker from language" on inferred turns, so the doctor can check them before approving a note.

## Alternatives considered
- **Server-side VAD (webrtcvad / silero):** adds a native or model dependency and streams silence to the server.
  Browser detection only sends speech, and keeps the WebSocket protocol unchanged apart from `auto`.
- **Diarization by voice:** not offered by the configured provider for our languages. It also needs enrolment, and it
  fails between speakers of similar voice.
- **Alternate speakers turn by turn:** a single missed or doubled turn shifts every later attribution.

## Consequences
- Same-language consultations, the usual scribe case, keep push-to-talk: hands-free is hidden there.
- With Auto-detect, a patient who answers in the doctor's language is attributed to the doctor. The "speaker from
  language" label and the speaker buttons are the safeguard; the doctor reviews before approving any note.
- Bilingual speakers who switch language mid-conversation are attributed by the language they used. That is
  why inferred turns are labelled.
- The thresholds were tuned on synthetic audio only. They need a check in a real clinic room (noise, distance),
  and the clinician review asked for above should confirm the labelling is clear enough.

## Addendum (2026-11-29): one detected turn can hold both speakers
A first real test showed that doctor and patient answer each other within 250 to 500 ms, shorter than the
browser detector's 800 ms hangover, so one "turn" held four exchanges. Recognising it as a whole picked one
language (Kannada) for all of it and wrote the doctor's English phonetically in Kannada script, so every line was
attributed to the patient. Sarvam's realtime stream behaves the same way (one utterance, one language).

Decision: a hands-free voice turn is cut at its pauses of 250 ms or more (`segmenting.py`; pieces under 700 ms are
joined to a neighbour), each piece is recognised on its own with language detection, and neighbouring pieces in the
same language are joined again. Each language run becomes its own turn, attributed by the rules above; a piece
whose language is unclear is still refused. Live captions are unchanged (display only). Speaker-button turns are not
split. A synthetic five-line Kannada/English exchange with 350 ms gaps came out as five turns, all correctly
attributed, each language at confidence 1.0.

Limits: a patient who answers in the doctor's language is still attributed to the doctor, and the doctor speaking
the patient's language is attributed to the patient. The "speaker from language" label and the buttons remain the
safeguard. Recognition requests per hands-free turn grow with the number of pieces (audio billed once per piece).
