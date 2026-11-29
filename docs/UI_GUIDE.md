# UI Guide

A premium, calm, professional clinical interface. Doctors should finish a consultation
with minimal typing, and recording state should never be in doubt.

## 1. Design principles

- **Clean white and blue.** White surfaces, a single confident blue for primary actions, and neutral greys for structure. Colour carries meaning (status), not decoration.
- **Clinical hierarchy.** Patient identity and allergies are always visible on clinical screens.
- **Minimal distraction.** No gradients, glows, emoji or animated flourishes. Motion is limited to state changes (≤ 150 ms).
- **Voice first.** Large, labelled hit targets (≥ 44 px) for Start, Pause, Stop and the speaker turn buttons. Keyboard shortcuts for everything in the consultation workspace.
- **Honest AI.** Provenance chips, confidence bands and warnings are visible without hovering. Mock mode shows a persistent banner.
- **Accessible.** WCAG 2.2 AA: contrast, focus rings, labels, `aria-live` for transcript updates (polite) and recording state (assertive on change).
- **Responsive.** Desktop (≥ 1280 px) and tablet (≥ 768 px, landscape-first for the workspace).

## 2. Tokens (Tailwind theme / shadcn CSS variables)

As built (2026-11-29, after the ClinicalVoice reference). Values live in `apps/web/src/app/globals.css`.

| Token | Value | Use |
|---|---|---|
| `--primary` | blue `#2563eb` | primary actions, active nav, the doctor's microphone |
| `--primary-foreground` | white | |
| `--background` | slate-50 `#f8fafc` | the page |
| `--card` | white `#ffffff` | cards, sidebar, top bar |
| `--border` | slate-200 `#e2e8f0` | hairlines on cards and inputs |
| `--foreground` | slate-900 `#0f172a` | text |
| `--muted-foreground` | `#5b6b80` | secondary text (≥ 4.9:1 on every tint) |
| `--doctor` / `--doctor-soft` / `--doctor-ink` | `#2563eb` / `#eef4ff` / `#174cc4` | doctor card and turns; ink for text on the tint |
| `--patient` / `--patient-soft` / `--patient-ink` | `#0d9488` / `#e9f7f4` / `#0f766e` | patient card and turns; ink for text on the tint |
| `--recording` | red `#c81e1e` | recording indicator only |
| `--warning` / `--warning-ink` | amber / `#92400e` | uncertain translation, clarification, Mock AI chip |
| `--destructive` | red `#c81e1e` | allergy alerts, low confidence, errors |
| `--success` | green | approved, synced |
| Font | Inter (UI) + Noto Sans Kannada / Noto Sans Devanagari (content) | |
| Radius | 12 px (cards), 10–11 px (icon tiles), 8 px (inputs, nav items) | |
| Shadow | `shadow-card`: two very soft layers | cards |

Small text on a tint uses the matching `-ink` shade, never the base colour (teal on pale teal is only 3.4:1).
Conversation layout: doctor on the left (←), patient on the right (→), in that order everywhere.
| Spacing | 4 px base scale | |

Provenance chips: Patient-reported (slate outline), Doctor-observed (blue outline),
Doctor-confirmed (blue filled), AI suggestion (amber dashed outline + "AI" label).
Confidence: High (green dot), Medium (amber dot), Low (red dot + "Please confirm").

## 3. Navigation

Left sidebar (collapsible on tablet):
1. Dashboard `/`
2. Patients `/patients`
3. Consultations `/consultations`
4. Live Translator `/translator`
5. Medical Scribe `/scribe`
6. Prescriptions `/prescriptions`
7. Discharge Summaries `/discharge`
8. Medical Documents `/documents`
9. EHR Integrations `/integrations` (hidden in standalone mode)
10. Reports `/reports`
11. Settings `/settings`

Items scheduled for a later phase show "Coming soon" and are disabled. No mock screens.
Top bar: organization name, global patient search (`/` shortcut), UI language, user menu.

## 4. Key screens

### Dashboard
Widget row: Total patients · Today's consultations · Completed · Pending approvals (clickable → queue) · Prescriptions generated · Discharge summaries generated · AI usage (minutes / requests this month, plus mock indicator).
Below: "Awaiting your approval" list, recent consultations.

### Consultation workspace (full screen, `/consultations/[id]`)
```
┌─────────────────────────────────────────────────────────────────────────────────────┐
│ ◀ Exit   Patient: R. Kumar · M · 54y · MRN 000123   ⚠ Allergies: Penicillin   ● REC 04:12│
├───────────────┬───────────────────────────────────────────┬─────────────────────────┤
│ PATIENT       │  Doctor: [English ▾]   Patient: [Kannada ▾]│ MEDICAL SCRIBE          │
│ History       │  [▶ Start] [❚❚ Pause] [■ Stop]  Mic: [▾]   │ Chief complaints  ✎ ↻   │
│ • Diagnoses   │ ┌─────────────────────────────────────────┐│  • Fever 3 days [Pt]    │
│ • Medications │ │ LIVE TRANSLATION                        ││ HPI ...                 │
│ • Allergies   │ │ Patient (kn): ನನಗೆ ಮೂರು ದಿನದಿಂದ ಜ್ವರ   ││ Vitals  Not documented  │
│ • Last visits │ │   → "I've had fever for three days" ●High││ ─────────────────────── │
│ Ask history ▸ │ │ Doctor (en): Any cough?                 ││ PRESCRIPTION            │
│               │ │   → ಕೆಮ್ಮು ಇದೆಯಾ?  ●Med  ▶ replay ✎     ││ [🎙 Dictate]            │
│               │ └─────────────────────────────────────────┘│ ─────────────────────── │
│               │ [ Doctor speaking (D) ] [ Patient speaking (P) ]│ SUMMARY / Approve    │
└───────────────┴───────────────────────────────────────────┴─────────────────────────┘
```
- The recording state is always top-right: red dot, "REC" and a timer. Paused shows amber "PAUSED".
- Clicking a note item highlights its source segments in the transcript.
- Approve buttons are disabled with an explicit reason (e.g. "2 clarifications open").

### Live Translator (`/translator`, standalone)
Setup (languages, mic, speaker test, consent) → conversation view (as in the workspace centre
column, full width) → session history. No patient required.

### Patient profile
Header (identity, allergies pinned) + tabs: Overview, Consultations, Documents, Allergies,
Conditions, Medications, Timeline, History (summary + ask), Access history (admins).

## 5. Component guidelines
- Use shadcn/ui primitives. Extend them in `components/ui`. Domain components go in `features/*`.
- Every async view has loading skeleton, empty state (with the next action), and error state (with retry and request ID).
- Destructive or irreversible actions (approve, sign, cancel, delete) use a confirm dialog that summarizes consequences.
- Forms: inline validation, no placeholder-only labels, and patient-safety fields (dose, frequency) use structured inputs, not free text.
