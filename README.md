# MedChain AI — Predictive Medicine Supply Intelligence Platform

MedChain AI is a lightweight, zero-dependency, AI-powered medicine supply-chain intelligence platform that predicts medicine stockouts before they happen, detects expiring batches using First-Expired, First-Out (FEFO) simulation, recommends constraint-aware inter-facility stock redistributions, plans net-of-authorized-transfer procurement, and explains every decision with transparent causal reasoning.

---

## Problem Statement Alignment

| Core Challenge Requirement | MedChain AI Implementation | Module |
| :--- | :--- | :--- |
| **1. Predictive Stockout Intelligence** | EWMA + OLS linear trend demand forecasting, two-sided 95% confidence windows ($z = 1.96$), and severity classification (`critical`, `high`, `moderate`, `healthy`). | `src/medchain/engine/forecasting.py` |
| **2. Medicine Expiry Intelligence** | Lot-tracked FEFO dispensing simulation projecting exact unconsumed units, wastage value, and actions (`redistribute_priority`, `prioritize_fefo_dispensing`, `supplier_return_or_credit`, `quarantine_expired`). | `src/medchain/engine/expiry.py` |
| **3. Smart Resource Redistribution** | Surplus-to-deficit matching enforcing Haversine radius limits, road transit duration, cold-chain facility capability, minimum usable shelf life at arrival, inbound capacity, and donor safety buffers. | `src/medchain/engine/redistribution.py` |
| **4. Intelligent Procurement Planning** | One-sided 95% service-level statistical safety stock ($z = 1.645$) + policy buffer Reorder Points (ROP) and order-up-to quantities; only **approved/executed** transfers offset immediate purchase orders so unapproved transfers never mask clinical shortages. | `src/medchain/engine/procurement.py` |
| **5. AI Decision Intelligence** | Structured causal insights explaining *why* a shortage/wastage occurs, *which* facilities are impacted, and *quantified impact* of actions (with optional `GEMINI_API_KEY` executive briefing). | `src/medchain/engine/decision_intel.py` |

---

## Built-In Scenarios

1. **`challenge_baseline` (Facilities A, B, C — Medicines X, Y, Z)**:
   - Reproduces the reference scenario where **Facility A** holds 5 units of Medicine X (~4.0 days until stockout), **Facility B** holds 100 units (including 40 units expiring in 18 days), and **Facility C** holds 20 units, alongside balanced Medicine Y and Medicine Z distributions.
   - MedChain AI generates **5 transfer proposals** moving **123 units**, rescuing **42 units from expiry (\$656.00 saved)**; approving those transfers waives the contingent external purchase orders.
2. **`metro_network` (6 Regional Facilities, 6 Essential Medicines)**:
   - Models cold-chain constraints (`Insulin Glargine`, `Oxytocin`), rising outbreak demand trends, an expired batch quarantine alert, and distance-constrained remote clinics routed to direct supplier procurement.

---

## Quick Start

Requires **Python 3.10+** (zero third-party runtime packages needed) or Docker.

### 1. Launch the Accessible Web Dashboard
```bash
PYTHONPATH=src python -m medchain --port 8000
```
Open `http://127.0.0.1:8000` in your browser to interact with:
- Operator Role Selector (`Pharmacist`, `Supply Director`, `Viewer [Read-Only]`) backed by HMAC-SHA256 bearer sessions
- Executive Decision Briefing & Network KPIs + JSON Report Export
- What-If Simulator (Demand Surge, Lead-Time Delay, Max Transfer Radius, Safety Buffer)
- Interactive Supply Network Redistribution Map (SVG + WCAG 1.4.1 non-color legend)
- Lifecycle-enforced Transfer Proposal Authorization (`pending → approved → executed` / `rejected`)
- Custom Scenario JSON Validator & Analyzer

### 2. Run via Docker (Non-Root Container)
```bash
docker build -t medchain-ai .
docker run --rm -p 8000:8000 medchain-ai
```

### 3. Run Accessible CLI Reports
```bash
PYTHONPATH=src python -m medchain --cli --scenario challenge_baseline
PYTHONPATH=src python -m medchain --cli --scenario metro_network
PYTHONPATH=src python -m medchain --cli --scenario challenge_baseline --json
```

---

## Architecture

```text
src/medchain/
├── config.py                  # Validated SupplyChainConfig thresholds
├── domain/                    # Immutable, slots-optimized typed domain models & enums
├── engine/
│   ├── forecasting.py         # EWMA + OLS trend stockout predictor
│   ├── expiry.py              # FEFO batch expiry & wastage simulator
│   ├── redistribution.py      # Constraint-aware Haversine & cold-chain matcher
│   ├── procurement.py         # Net-of-authorized-transfer ROP & order sizing
│   ├── decision_intel.py      # Causal insight generator & optional Gemini briefing
│   └── pipeline.py            # Unified 5-engine orchestrator
├── data/scenarios.py          # Challenge Baseline & Metro Regional Network datasets
├── api/
│   ├── auth.py                # HMAC-SHA256 bearer auth, RBAC, and CSRF origin check
│   ├── security.py            # Schema/bounds validation, duplicate checks, CSP headers
│   └── server.py              # Pure router, bounded persistent store, audit log, HTTP server
└── web/                       # Modular ES6 WCAG 2.1 AA dashboard (api.js, render.js, app.js)
```

---

## Engineering & Verification Metrics

- **Code Quality**: Modular single-responsibility packages, strict `from __future__ import annotations` typing, `@dataclass(frozen=True, slots=True)`, `<= 100`-char lines enforced across all Python source/test files, and `ruff` CI checks in `.github/workflows/ci.yml`.
- **Security**:
  - HMAC-SHA256 signed bearer tokens (`/api/auth/session`) with RBAC (`401` unauthenticated, `403` viewer/CSRF cross-origin)
  - Proposal lifecycle FSM (`404` unknown proposal ID, `409` invalid transitions such as `pending → executed` or `rejected → executed`)
  - Bounded (`5000`-entry) atomic file-persisted state & audit log (`/api/proposals/audit`)
  - Strict `1 MiB` payload cap, duplicate `batch_id`/consumption detection, `Path.resolve()` path confinement, OWASP headers (`CSP`, `X-Frame-Options: DENY`, `Cross-Origin-Resource-Policy: same-origin`), and safe DOM rendering (`textContent` only).
- **Efficiency (Measured on Windows Python 3.13.1)**:
  - **1,000-batch network (50 facilities × 20 medicines)**: **50.8 ms**
  - **Worst-case dense 3,000-batch network (100 facilities × 30 medicines, 750 transfers)**: **249.2 ms**, **4.59 MiB** peak traced memory.
- **Accessibility**: Automated HTML parser & WCAG 2.1 AA luminance tests verify semantic landmarks, skip link, 100% form-label association, table captions, ARIA `tablist` keyboard navigation (`ArrowLeft`/`ArrowRight`/`Home`/`End`), `aria-valuetext` sliders, `aria-live="polite"`, and `>= 4.5:1` contrast ratios in both standard and high-contrast themes.
- **Testing**: All **28/28** unit, lifecycle, RBAC, concurrency, WCAG, and benchmark tests pass:
  ```bash
  PYTHONPATH=src python -m unittest discover -s tests -v
  ```
