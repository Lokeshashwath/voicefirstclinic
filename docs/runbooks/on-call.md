# On-call

- **Rota:** at least two trained engineers, weekly rotation, handover every Monday 10:00 IST with open alerts,
  incidents and planned changes. The rota and phone numbers live in the operations tool, not in Git.
- **Response targets:** page (SEV1/2) acknowledged within 15 minutes, 24×7; tickets (SEV3) next working day.
- **Escalation:** on-call engineer → engineering lead → owner. A suspected data breach goes straight to the owner.
- **Access:** on-call engineers have SSH to the VPS (named keys, removed on leaving), Prometheus/Grafana, the
  off-site backup bucket (read), and the platform console (super admin with two-factor authentication).
- **Clinic contact:** an organization's administrator is the contact for its users; clinicians are never asked
  for patient details over phone or chat during an incident.
- **Before going on call:** read the runbooks, run a restore drill once, and confirm alerts reach you
  (Alertmanager test alert).
