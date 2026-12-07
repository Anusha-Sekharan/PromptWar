# Security Policy & Threat Model

## Defenses Implemented

1. **Authentication & Role-Based Access Control (RBAC)**
   - State-changing endpoints (`/api/proposals/action`, `/api/proposals/reset`) and audit logs (`/api/proposals/audit`) require an HMAC-SHA256 signed bearer token issued via `/api/auth/session` and verified using constant-time `hmac.compare_digest`.
   - Operators with `viewer` role receive `403 Forbidden` on mutation endpoints.
2. **Proposal Lifecycle Integrity**
   - Proposals are scoped by `scenario_key` (`<scenario_id>:<sha256_prefix>`), validated against registered proposals (`404` on unknown IDs), and constrained by a strict finite-state machine (`pending -> approved|rejected`, `approved -> executed|rejected`, terminal states immutable -> `409 Conflict`).
   - All mutations are recorded in a bounded (`5000`-entry), atomically persisted audit trail.
3. **Input & Content Validation**
   - Hard `1 MiB` request payload cap, `Content-Type: application/json` enforcement on `POST`, finite numeric bounds, ISO-8601 date parsing, and duplicate `facility_id`/`medicine_id`/`batch_id`/consumption-pair rejection.
4. **Transport, CSRF & Browser Hardening**
   - Same-origin `Origin` vs `Host` enforcement on `POST` requests.
   - Sliding-window per-client rate limiting (`429 Too Many Requests`) and `10.0s` socket timeout to mitigate slow-connection exhaustion.
   - Static asset path confinement via `Path.resolve().is_relative_to(...)`.
   - OWASP headers on all responses: `Content-Security-Policy` (`default-src 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Referrer-Policy: no-referrer`.
   - Zero `innerHTML` / `insertAdjacentHTML` / `eval` sinks in frontend ES modules.
5. **Secrets & Dependencies**
   - Zero third-party runtime dependencies; optional `GEMINI_API_KEY` and `MEDCHAIN_API_SECRET` read strictly from environment variables and never logged.
