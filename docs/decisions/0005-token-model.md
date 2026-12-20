# 0005 · Short access tokens in memory, rotating refresh token in an HttpOnly cookie

**Status:** accepted

## Context
A browser SPA needs sessions that survive a reload without exposing long-lived credentials to JavaScript.

## Decision
* Access token: HS256 JWT, 15 minutes, held in memory only; sent as a Bearer header and as the first WebSocket message (never in URLs).
* Refresh token: random opaque value stored only as a SHA-256 hash, 7 days, HttpOnly SameSite=Lax cookie scoped to the auth path, rotated on every use. Using a rotated token revokes the whole token family.
* CSRF: refresh and logout require a double-submit `X-CSRF-Token` header.
* Passwords: Argon2id; at least 10 characters with mixed case and a digit.

## Consequences
* XSS cannot read the refresh token; a stolen access token expires within 15 minutes.
* Reloads call `/auth/refresh` once; the security tests cover forged, expired and replayed tokens and the cookie flags.
