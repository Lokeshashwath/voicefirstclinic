# ADR-0011: Short-lived JWT access tokens + rotating refresh cookies with server-side sessions

- **Status:** Accepted
- **Date:** 2026-11-27

## Context
Clinical apps on shared devices need secure sessions, revocation, and protection from XSS token theft.

## Decision
- Access token: JWT (EdDSA), 15-minute expiry, held in memory by the SPA and sent as a Bearer header.
- Refresh token: opaque, hashed in `auth_sessions`, set as an `HttpOnly; Secure; SameSite=Strict` cookie scoped to `/api/v1/auth`. It rotates on every use, and reuse revokes the token family.
- CSRF double-submit on cookie-authenticated endpoints.
- WebSocket auth via one-time, 60-second tickets.
- MFA (TOTP) and step-up re-auth for approvals in Phase 6.

## Alternatives considered
- **Pure server sessions with cookies everywhere:** viable, but bearer tokens simplify partner API access later.
- **Third-party IdP (Keycloak, Auth0):** possible later for enterprise SSO via OIDC. Not needed for the MVP.

## Consequences
- A revoked session loses access within the 15-minute access-token lifetime. A revoked refresh token stops working immediately.
