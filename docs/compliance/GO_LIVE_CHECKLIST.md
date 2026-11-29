# Go-live checklist (v1.0.0)

Production deployment happens only after every item is done **and** the owner gives explicit written approval.

## Clinical and product
- [ ] Phases 2–5 accepted with real providers (live bilingual translation demo; clinician review of scribe,
      prescriptions, discharge and history on synthetic cases) and tagged.
- [ ] Medicine catalogue source licensed and loaded (ADR-0014); sound-alike list reviewed by a pharmacist.
- [ ] Consent wording reviewed by native speakers and counsel.
- [ ] Kannada and Hindi screen text reviewed by native speakers (`apps/web/src/i18n/messages`, `_meta.reviewed`).
- [ ] Hands-free mode checked in a real clinic room and its speaker labelling reviewed by a clinician (ADR-0018).
- [ ] Live captions (Sarvam realtime speech-to-text, beta) checked in a real clinic room; Sarvam's data terms for the realtime API confirmed with the processor agreement (ADR-0019).

## Legal and compliance
- [ ] Regulatory assessment completed with advisers (REGULATORY_ASSESSMENT.md), outcomes recorded.
- [ ] Vendor agreements signed and settings applied (PROCESSORS.md).
- [ ] Customer DPA and terms of service drafted by counsel.
- [ ] DPIA reviewed (DPIA.md).

## Security
- [ ] External penetration test done; critical/high findings fixed (PEN_TEST.md).
- [ ] CI green including dependency, secret and container image scans.
- [ ] Production `.env` reviewed (no mocks, strong secrets, ClamAV, SMTP, metrics token).
- [ ] Platform super admin created with MFA; break-glass procedure documented.

## Operations
- [ ] VPS provider and region chosen (data residency decision); hardening done.
- [ ] Backups running; first restore drill passed and logged (restore-drills.md).
- [ ] Monitoring and alert routing tested end to end (monitoring.md).
- [ ] On-call rota staffed (on-call.md).
- [ ] Load test re-run on the production-sized staging stack (docs/load-test).
- [ ] GitHub `production` environment has required reviewers; `PRODUCTION_DEPLOY_ENABLED` set only when approved.

## Commercial
- [ ] Plan prices entered by platform staff; billing provider decided (manual invoicing meanwhile).
- [ ] Product name and domain decided.

**Approval:** owner name, date, release tag: ____________________
