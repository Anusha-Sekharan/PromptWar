# MedChain AI — Predictive Medicine Supply Intelligence Platform

MedChain AI is a lightweight, zero-dependency, AI-powered medicine supply-chain intelligence platform that predicts medicine stockouts before they happen, detects expiring batches using First-Expired, First-Out (FEFO) simulation, recommends constraint-aware inter-facility stock redistributions, plans net-of-authorized-transfer procurement, and explains every decision with transparent causal reasoning.

---

## Problem Statement Mapping (Code & Tests)

| Challenge Requirement | Implementation & Complexity | Verification Tests |
| :--- | :--- | :--- |
| **1. Predictive Stockout Intelligence** | EWMA + OLS linear trend demand forecasting, two-sided 95% confidence windows ($z = 1.96$), severity classification; $O(B + R \cdot T + K \log K)$. | `src/medchain/engine/forecasting.py` (`tests/test_forecasting.py`) |
| **2. Medicine Expiry Intelligence** | Lot-tracked FEFO dispensing simulation projecting unconsumed waste, value, and actions (`redistribute_priority`, `prioritize_fefo_dispensing`, `supplier_return_or_credit`, `quarantine_expired`); $O(B \log B)$. | `src/medchain/engine/expiry.py` (`tests/test_expiry.py`) |
| **3. Smart Resource Redistribution** | Surplus-to-deficit matching enforcing Haversine radius, transit duration, cold-chain capability, arrival shelf life, inbound capacity, and donor safety buffers; $O(F^2 + M \cdot D \cdot B_m)$. | `src/medchain/engine/redistribution.py` (`tests/test_redistribution.py`, `tests/test_pipeline_and_scenarios.py`) |
| **4. Intelligent Procurement Planning** | One-sided 95% cycle service-level safety stock ($z = 1.645$) + Reorder Point (ROP); only **approved/executed** transfers offset orders so unapproved transfers never mask shortages. | `src/medchain/engine/procurement.py` (`tests/test_procurement.py`) |
| **5. AI Decision Intelligence** | Structured causal insights explaining *why* shortages/wastage occur, *which* facilities are impacted, and *quantified impact* (plus optional `GEMINI_API_KEY` briefing). | `src/medchain/engine/decision_intel.py` (`tests/test_decision_intel.py`) |

---

## Measured Outcomes: Baseline vs. MedChain AI Optimization

| Scenario | Unmitigated Procurement | Optimized Procurement (Transfers Approved) | Procurement Avoided | Expiring Units Rescued (Value Saved) | Urgent Shortages Mitigated |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`challenge_baseline`** (Facilities A/B/C, Meds X/Y/Z) | \$6,252.00 (5 orders) | **\$0.00** (0 orders) | **\$6,252.00 (100%)** | **42 units (\$656.00)** | **5 / 5** (incl. Facility A Med X 4.0d risk) |
| **`metro_network`** (6 Facilities, 6 Meds, Cold Chain) | \$23,524.90 (10 orders) | **\$3,528.00** (4 orders) | **\$19,996.90 (85.0%)** | **262 units (\$3,919.95)** | **9 / 10** (remote rural clinic routed to procurement) |

---

## Quick Start

Requires **Python 3.10+** (zero third-party runtime packages) or Docker.

### 1. Accessible Web Dashboard
```bash
PYTHONPATH=src python -m medchain --port 8000
```
Open `http://127.0.0.1:8000` for:
- Operator Role Selector (`Pharmacist`, `Supply Director`, `Viewer`) backed by HMAC-SHA256 bearer tokens
- Executive Decision Briefing, Network KPIs, and JSON Report Export
- What-If Simulator (Demand Surge, Lead-Time Delay, Max Transfer Distance, Safety Buffer)
- Supply Network Redistribution Map (SVG + WCAG 1.4.1 non-color legend)
- Lifecycle-enforced Transfer Authorizations (`pending → approved → executed` / `rejected`)
- Custom Scenario JSON Validator & Analyzer

### 2. Non-Root Docker Container
```bash
docker build -t medchain-ai .
docker run --rm -p 8000:8000 medchain-ai
```

### 3. Accessible Terminal CLI
```bash
PYTHONPATH=src python -m medchain --cli --scenario challenge_baseline
PYTHONPATH=src python -m medchain --cli --scenario metro_network
PYTHONPATH=src python -m medchain --cli --scenario challenge_baseline --json
```

---

## HTTP API Reference

| Method & Path | Auth / Role | Purpose & Validation |
| :--- | :--- | :--- |
| `GET /api/health` | Public | Liveness probe with OWASP security headers |
| `GET /api/scenarios` | Public | Lists built-in supply scenarios |
| `GET /api/analyze?scenario=<id>` | Public | Runs 5-engine pipeline and registers scenario-scoped proposals |
| `POST /api/analyze` | Public (`application/json`) | Runs simulation with bounded `config` overrides |
| `POST /api/analyze-custom` | Public (`application/json`) | Strict schema/bounds/duplicate validation on custom scenarios |
| `POST /api/auth/session` | Public (`application/json`) | Issues signed HMAC-SHA256 bearer session token |
| `POST /api/proposals/action` | Bearer (`pharmacist` / `supply_director`) | Enforces existence (`404`) and FSM transitions (`409`) |
| `POST /api/proposals/reset` | Bearer (`pharmacist` / `supply_director`) | Resets workflow statuses and appends audit record |
| `GET /api/proposals/audit` | Bearer (`viewer`+) | Returns bounded persistent operator audit trail |

---

## Engineering Verification & Benchmarks

- **Security** (see [`SECURITY.md`](SECURITY.md)): HMAC-SHA256 bearer auth + RBAC (`401`/`403`), proposal FSM (`404`/`409`), sliding-window rate limiter (`429`), `1 MiB` payload cap, `Content-Type: application/json` check (`415`), `10s` socket timeout, CSRF `Origin` validation, `Path.resolve()` path confinement, CSP/XSS-safe DOM (`textContent` only), and atomic persistent audit storage.
- **Measured Multi-Scale Performance** (Windows Python 3.13.1, uninstrumented latency + `tracemalloc` peak memory):

| Network Scale | Batches | Matched Transfers | Total Pipeline Latency | Peak Traced Memory |
| :--- | :--- | :--- | :--- | :--- |
| 50 facilities × 20 medicines | 1,000 | 250 | **65.7 ms** | **1.44 MiB** |
| 100 facilities × 30 medicines (dense worst-case) | 3,000 | 750 | **266.2 ms** | **4.55 MiB** |
| 500 facilities × 5 medicines | 2,500 | 625 | **866.3 ms** | **28.39 MiB** |

- **Accessibility (WCAG 2.1 AA)**: Automated HTML parser and luminance tests verify landmarks, skip link, 100% form-label association, table captions, keyboard `tablist` navigation (`ArrowLeft`/`ArrowRight`/`Home`/`End`), `aria-valuetext` sliders, `aria-live="polite"`, and `>= 4.5:1` contrast ratios in standard and high-contrast themes.
- **Testing & CI**: All **31/31** tests pass out of the box (`PYTHONPATH=src python -m unittest discover -s tests -v`), and `.github/workflows/ci.yml` enforces `ruff check`, `ruff format --check`, `mypy --strict src`, `bandit -r src`, and `pytest --cov=src/medchain --cov-fail-under=90`.
