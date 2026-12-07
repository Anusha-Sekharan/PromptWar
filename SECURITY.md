# Security Policy & Threat Model

## Defenses Implemented

1. **Verified Operator Authentication & Secret Provisioning**
   - `POST /api/auth/session` verifies `operator_id` and `password` against a trusted server-side `OperatorRegistry` using salted PBKDF2-HMAC-SHA256 (`>= 100,000` iterations, default `210,000`) and constant-time `hmac.compare_digest` (with dummy hash verification for unknown IDs to prevent timing side channels).
   - Client-supplied `role` fields in `/api/auth/session` are rejected with `403 Forbidden`; operator roles are assigned exclusively from trusted server-side `OperatorRecord` entries.
   - `MEDPULSE_API_SECRET` is validated for minimum length (`>= 32` characters), character diversity (`>= 8` unique characters), and weak/placeholder patterns before deriving an HMAC-SHA256 signing key via domain-separated HMAC.
   - In production (`MEDPULSE_ENV=production`), missing or weak `MEDPULSE_API_SECRET` and missing `MEDPULSE_OPERATORS_JSON` / `MEDPULSE_OPERATORS_FILE` fail closed at startup; no default or demo credentials exist in production or in source code.

2. **Least-Privilege Authorization & Separation of Duties**
   - Permissions are separated per operation: `proposal:approve`, `proposal:execute`, `proposal:reject`, `proposal:reset`, and `audit:read`.
   - Least-privilege role mapping:
     - `viewer`: read-only analysis access; no mutations and no audit-log access.
     - `pharmacist`: `proposal:approve` only.
     - `logistics_coordinator`: `proposal:execute` only.
     - `compliance_officer`: `proposal:reject` only.
     - `auditor`: `audit:read` only (`GET /api/proposals/audit`).
     - `supply_director`: administrative override holding all five permissions including `proposal:reset`.

3. **Token Lifecycle, Expiry & Replay Protection**
   - Session tokens carry `sub`, `role`, `iat`, `exp` (bounded TTL, default `3600s`, max `86400s`), and a unique 128-bit `jti`.
   - `POST /api/auth/logout` revokes the token's `jti` in a thread-safe bounded `TokenReplayGuard`, rejecting subsequent reuse with `401 Unauthorized`.
   - State-changing endpoints (`/api/proposals/action`, `/api/proposals/reset`) validate optional `X-Request-Nonce` headers per operator/operation scope within a `300s` replay window and reject replayed nonces with `409 Conflict`.

4. **Concurrency-Safe Proposal Lifecycle & Audit Trail**
   - Proposals are scoped by `scenario_key` (`<scenario_id>:<sha256_prefix>`), checked for existence (`404 Not Found`), and guarded by a mutex-protected finite-state machine (`pending -> approved|rejected`, `approved -> executed|rejected`, terminal states immutable -> `409 Conflict`).
   - Concurrent execution attempts serialize on `NetworkStateStore._lock`, guaranteeing at most one `approved -> executed` transition and blocking duplicate execution with `409 Conflict`.
   - Every transition and reset appends a UTC `timestamp`, `request_id` (`X-Request-Id` or generated), `operator_id`, and `role` to a bounded (`5000`-entry), atomically persisted (`tempfile` + `os.replace`) audit log.

5. **Input Validation, Browser Hardening & Dependencies**
   - `1 MiB` request payload cap, `Content-Type: application/json` enforcement on `POST`, finite numeric bounds, ISO-8601 date validation, duplicate ID rejection, same-origin `Origin` vs `Host` CSRF validation, sliding-window rate limiting (`429`), `10.0s` socket timeout, `Path.resolve().is_relative_to(...)` path confinement, OWASP headers (`CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Referrer-Policy: no-referrer`), and zero HTML sinks (`innerHTML` / `insertAdjacentHTML` / `eval`) in frontend JS modules.
   - Zero third-party runtime dependencies; optional `GEMINI_API_KEY` read strictly from environment variables.
