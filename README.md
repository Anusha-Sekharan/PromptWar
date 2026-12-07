# MedPulse AI — Predictive Medicine Supply Intelligence Platform

MedPulse AI is a lightweight, zero-dependency, AI-powered medicine supply-chain intelligence platform that predicts medicine stockouts before they happen, detects expiring batches using First-Expired, First-Out (FEFO) simulation, recommends constraint-aware inter-facility stock redistributions, plans net-of-authorized-transfer procurement, and explains every decision with transparent causal reasoning.

---

## Problem Statement Mapping (Code & Tests)

| Challenge Requirement | Implementation & Complexity | Verification Tests |
| :--- | :--- | :--- |
| **1. Predictive Stockout Intelligence** | EWMA + OLS linear trend demand forecasting, two-sided 95% confidence windows ($z = 1.96$), severity classification; $O(B + R \cdot T + K \log K)$. | `src/medpulse/engine/forecasting.py` (`tests/test_forecasting.py`) |
| **2. Medicine Expiry Intelligence** | Lot-tracked FEFO dispensing simulation projecting unconsumed waste, value, and actions (`redistribute_priority`, `prioritize_fefo_dispensing`, `supplier_return_or_credit`, `quarantine_expired`); $O(B \log B)$. | `src/medpulse/engine/expiry.py` (`tests/test_expiry.py`) |
| **3. Smart Resource Redistribution** | Surplus-to-deficit matching enforcing Haversine radius, transit duration, cold-chain capability, arrival shelf life, inbound capacity, and donor safety buffers; $O(F^2 + M \cdot D \cdot B_m)$. | `src/medpulse/engine/redistribution.py` (`tests/test_redistribution.py`, `tests/test_pipeline_and_scenarios.py`) |
| **4. Intelligent Procurement Planning** | One-sided 95% cycle service-level safety stock ($z = 1.645$) + Reorder Point (ROP); only **approved/executed** transfers offset orders so unapproved transfers never mask shortages. | `src/medpulse/engine/procurement.py` (`tests/test_procurement.py`) |
| **5. AI Decision Intelligence** | Structured causal insights explaining *why* shortages/wastage occur, *which* facilities are impacted, and *quantified impact* (plus optional `GEMINI_API_KEY` briefing). | `src/medpulse/engine/decision_intel.py` (`tests/test_decision_intel.py`) |

---

## Measured Outcomes: Baseline vs. MedPulse AI Optimization

| Scenario | Unmitigated Procurement | Optimized Procurement (Transfers Approved) | Procurement Avoided | Expiring Units Rescued (Value Saved) | Urgent Shortages Mitigated |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`challenge_baseline`** (Facilities A/B/C, Meds X/Y/Z) | \$6,252.00 (5 orders) | **\$0.00** (0 orders) | **\$6,252.00 (100%)** | **42 units (\$656.00)** | **5 / 5** (incl. Facility A Med X 4.0d risk) |
| **`metro_network`** (6 Facilities, 6 Meds, Cold Chain) | \$23,524.90 (10 orders) | **\$3,528.00** (4 orders) | **\$19,996.90 (85.0%)** | **262 units (\$3,919.95)** | **9 / 10** (remote rural clinic routed to procurement) |

---

## Quick Start

Requires **Python 3.10+** (zero third-party runtime packages) or Docker.

### 1. Accessible Web Dashboard
```bash
PYTHONPATH=src python -m medpulse --port 8000
```
Open `http://127.0.0.1:8000` for:
- Verified Operator Sign-In (`POST /api/auth/session` with PBKDF2-SHA256 credentials and server-assigned least-privilege roles; ephemeral per-run dev credentials are printed to stdout when `MEDPULSE_ENV` is not `production` and `MEDPULSE_OPERATORS_JSON`/`FILE` is unset)
- Executive Decision Briefing, Network KPIs, and JSON Report Export
- What-If Simulator (Demand Surge, Lead-Time Delay, Max Transfer Distance, Safety Buffer)
- Supply Network Redistribution Map (SVG + WCAG 1.4.1 non-color legend)
- Separation-of-Duties Proposal Authorizations (`pending → approved → executed` / `rejected`) and Auditor Log View
- Custom Scenario JSON Validator & Analyzer

### 2. Production Configuration
In production (`MEDPULSE_ENV=production`), startup fails closed unless both are supplied:
- `MEDPULSE_API_SECRET`: `>= 32`-character high-entropy secret used to derive the HMAC-SHA256 session signing key.
- `MEDPULSE_OPERATORS_JSON` or `MEDPULSE_OPERATORS_FILE`: JSON array/object of `{"operator_id", "role", "password_hash"}` records hashed via `medpulse.api.auth.hash_operator_password`.

### 3. Non-Root Docker Container
```bash
docker build -t medpulse-ai .
docker run --rm -p 8000:8000 -e MEDPULSE_ENV=production -e MEDPULSE_API_SECRET=... -e MEDPULSE_OPERATORS_JSON=... medpulse-ai
```

### 4. Accessible Terminal CLI
```bash
PYTHONPATH=src python -m medpulse --cli --scenario challenge_baseline
PYTHONPATH=src python -m medpulse --cli --scenario metro_network
PYTHONPATH=src python -m medpulse --cli --scenario challenge_baseline --json
```

---

## HTTP API & Authorization Matrix

| Method & Path | Auth / Required Permission | Purpose & Validation |
| :--- | :--- | :--- |
| `GET /api/health` | Public | Liveness probe with OWASP security headers & `X-Request-Id` |
| `GET /api/scenarios` | Public | Lists built-in supply scenarios |
| `GET /api/analyze?scenario=<id>` | Public | Runs 5-engine pipeline and registers scenario-scoped proposals |
| `POST /api/analyze` | Public (`application/json`) | Runs simulation with bounded `config` overrides |
| `POST /api/analyze-custom` | Public (`application/json`) | Strict schema/bounds/duplicate validation on custom scenarios |
| `POST /api/auth/session` | Public (`application/json`) | Verifies `operator_id` + `password`; rejects client `role` (`403`); issues JTI-tracked HMAC token |
| `POST /api/auth/logout` | Bearer Token | Revokes token `jti` until expiry against replay |
| `POST /api/proposals/action` | Bearer (`proposal:approve` / `proposal:execute` / `proposal:reject`) | Enforces existence (`404`), FSM & duplicate-execution prevention (`409`), optional `X-Request-Nonce` replay guard |
| `POST /api/proposals/reset` | Bearer (`proposal:reset`, `supply_director` only) | Resets workflow statuses and appends timestamped + `request_id` audit record |
| `GET /api/proposals/audit` | Bearer (`audit:read`: `auditor` or `supply_director`) | Returns bounded persistent operator audit trail |

---

## Engineering Verification & Benchmarks

- **Security** (see [`SECURITY.md`](SECURITY.md)): Verified PBKDF2-SHA256 operator credentials, server-assigned least-privilege RBAC (`viewer`, `auditor`, `pharmacist`, `logistics_coordinator`, `compliance_officer`, `supply_director`), `MEDPULSE_API_SECRET` strength & production enforcement, JTI revocation + `X-Request-Nonce` replay protection, mutex-serialized FSM preventing duplicate execution, sliding-window rate limiter (`429`), `1 MiB` payload cap, CSRF `Origin` check, `Path.resolve()` confinement, CSP/XSS-safe DOM, and atomic persistent audit storage with UTC timestamps and `request_id`s.
- **Measured Multi-Scale Performance** (Windows Python 3.12.10, uninstrumented latency + `tracemalloc` peak memory):

| Network Scale | Batches | Matched Transfers | Total Pipeline Latency | Peak Traced Memory |
| :--- | :--- | :--- | :--- | :--- |
| 50 facilities × 20 medicines | 1,000 | 250 | **60.6 ms** | **1.44 MiB** |
| 100 facilities × 30 medicines (dense worst-case) | 3,000 | 750 | **306.7 ms** | **4.70 MiB** |
| 500 facilities × 5 medicines | 2,500 | 625 | **1056.0 ms** | **28.40 MiB** |

- **Accessibility (WCAG 2.1 AA)**: Automated HTML parser and luminance tests verify landmarks, skip link, 100% form-label association, table captions, keyboard `tablist` navigation (`ArrowLeft`/`ArrowRight`/`Home`/`End`), `aria-valuetext` sliders, `aria-live="polite"`, and `>= 4.5:1` contrast ratios in standard and high-contrast themes.
- **Testing & CI**: All **40/40** tests pass (`pytest --cov=src/medpulse --cov-report=term-missing --cov-fail-under=90` at **91.85%** coverage, including headless Chrome CDP browser E2E, HTTP API integration, security/RBAC/replay/concurrency tests, WCAG checks, and efficiency budgets), alongside `ruff check src tests`, `ruff format --check src tests`, `mypy --strict src`, and `bandit -r src -q`.
