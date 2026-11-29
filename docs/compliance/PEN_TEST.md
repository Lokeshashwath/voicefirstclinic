# External penetration test

**Status: not yet performed. Required before go-live (Phase 6 exit criterion).**

## Scope
- Web application and API on a staging stack identical to production (synthetic data only), including
  WebSocket translation, file uploads (signature, logo), PDF downloads, the partner API (`/oauth/token`), inbound
  webhooks and SMART App Launch.
- Multi-tenancy: attempts to read or change another organization's data (the in-house isolation suite is a
  starting point, not a substitute).
- Authentication: sessions, refresh rotation, CSRF, MFA and step-up bypass, password reset, invitation tokens.
- Infrastructure: the VPS (Nginx, TLS), exposed ports, Docker configuration.

Out of scope: denial-of-service tests against shared infrastructure, social engineering, third-party vendor
systems.

## Rules of engagement
Written authorization from the owner; testing window and source IPs agreed; staging only; no real patient data;
findings reported confidentially to the owner and engineering lead.

## Findings tracker
| Id | Title | Severity | Status | Fixed in | Accepted risk (owner sign-off) |
|---|---|---|---|---|---|
| | | | | | |

Exit criterion: every critical and high finding fixed and re-tested; medium and low fixed or accepted in writing.
