# Processors and agreements (vendor DPA tracker)

No real patient data may be processed by a vendor until its row says **Signed** and the settings column is done.

| Vendor | Purpose | Data sent | Location (to confirm) | Agreement | Required settings | Status |
|---|---|---|---|---|---|---|
| Sarvam AI | Speech recognition, translation, speech synthesis, language ID | Consultation audio and text | To confirm with vendor | DPA requested? | Retention 0 days, model training off (ADR-0013) | Not signed |
| OpenAI | Clinical note drafting, prescription parsing, discharge drafting, history Q&A (when `AI_LLM_PROVIDER=openai`) | Transcripts and record excerpts (pseudonymous: no name, phone or address) | To confirm (ADR-0021) | API terms + DPA | Zero data retention to be confirmed; `store=false` sent on every request; no training on API data | Not signed |
| Anthropic | Clinical note drafting, prescription parsing, discharge drafting, history Q&A | Transcripts and record excerpts | To confirm (ADR-0015) | Commercial terms + DPA | Data retention configuration, no training on customer data (ADR-0015) | Not signed |
| VPS / hosting provider | Runs the platform | Everything (encrypted at rest by the app) | Decision pending (India region?) | DPA | Region pinning, disk encryption | Not chosen |
| Off-site backup storage | Encrypted backups | age-encrypted archives only | Different provider or region | DPA | Versioning, object lock if available | Not chosen |
| Email (SMTP) provider | Account emails (verification, invites, resets) | Staff email addresses, links | To confirm | DPA | No patient data in email (by design) | Not chosen |
| Billing provider (Razorpay, Stripe, …) | Subscriptions | Organization billing contacts | To confirm | DPA | No patient data | Decision pending (manual invoicing until then) |
| Error/log tooling (if added) | Operations | Must be PHI-free | To confirm | DPA | Scrubbing verified | Not used |

Customer side: each clinic or hospital signs a data processing agreement with the company (template to be
drafted by counsel) covering processing purposes, sub-processors (this table), security, breach notification,
return and deletion at termination, audits.
