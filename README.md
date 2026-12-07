# MedChain AI — Predictive Medicine Supply Intelligence Platform

MedChain AI is a lightweight, zero-dependency, AI-powered medicine supply-chain intelligence platform that predicts medicine stockouts before they happen, detects expiring batches using First-Expired, First-Out (FEFO) simulation, recommends constraint-aware inter-facility stock redistributions, plans net-of-transfer procurement, and explains every decision with transparent causal reasoning.

---

## Problem Statement Alignment

| Core Challenge Requirement | MedChain AI Implementation | Module |
| :--- | :--- | :--- |
| **1. Predictive Stockout Intelligence** | EWMA + OLS linear trend demand forecasting, 95% confidence stockout windows, and severity classification (`critical`, `high`, `moderate`, `healthy`). | `src/medchain/engine/forecasting.py` |
| **2. Medicine Expiry Intelligence** | Lot-tracked FEFO dispensing simulation projecting exact unconsumed units, wastage value, and actions (`redistribute_priority`, `prioritize_fefo_dispensing`, `supplier_return_or_credit`, `quarantine_expired`). | `src/medchain/engine/expiry.py` |
| **3. Smart Resource Redistribution** | Surplus-to-deficit matching enforcing Haversine radius limits, road transit duration, cold-chain facility capability, minimum usable shelf life at arrival, inbound capacity, and donor safety buffers. | `src/medchain/engine/redistribution.py` |
| **4. Intelligent Procurement Planning** | Statistical safety stock ($z = 1.645$) + policy buffer Reorder Points (ROP) and order-up-to quantities computed **net of planned inbound/outbound transfers** to eliminate double-ordering. | `src/medchain/engine/procurement.py` |
| **5. AI Decision Intelligence** | Structured causal insights explaining *why* a shortage/wastage occurs, *which* facilities are impacted, and *quantified impact* of actions (with optional `GEMINI_API_KEY` executive briefing). | `src/medchain/engine/decision_intel.py` |

---

## Built-In Scenarios

1. **`challenge_baseline` (Facilities A, B, C — Medicines X, Y, Z)**:
   - Reproduces the reference scenario where **Facility A** holds 5 units of Medicine X (~4.0 days until stockout), **Facility B** holds 100 units (including 40 units expiring in 18 days), and **Facility C** holds 20 units, alongside balanced Medicine Y and Medicine Z distributions.
   - MedChain AI generates **5 transfer proposals** moving **123 units**, rescuing **42 units from expiry ($656.00 saved)**, and eliminating unnecessary external procurement.
2. **`metro_network` (6 Regional Facilities, 6 Essential Medicines)**:
   - Models cold-chain constraints (`Insulin Glargine`, `Oxytocin`), rising outbreak demand trends, an expired batch quarantine alert, and distance-constrained remote clinics routed to direct supplier procurement.

---

## Quick Start

Requires **Python 3.10+** (zero third-party runtime packages needed).

### 1. Launch the Accessible Web Dashboard
```bash
PYTHONPATH=src python -m medchain --port 8000
```
Open `http://127.0.0.1:8000` in your browser to interact with:
- Executive Decision Briefing & Network KPIs
- What-If Simulator (Demand Surge, Lead-Time Delay, Max Transfer Radius, Safety Buffer)
- Interactive Supply Network Redistribution Map (SVG + accessible summaries)
- Transfer Proposal Authorization (`Approve` / `Execute` / `Reject`)
- Custom Scenario JSON Validator & Analyzer

### 2. Run Accessible CLI Reports
```bash
PYTHONPATH=src python -m medchain --cli --scenario challenge_baseline
PYTHONPATH=src python -m medchain --cli --scenario metro_network
PYTHONPATH=src python -m medchain --cli --scenario challenge_baseline --json
```

### 3. Optional Gemini Executive Briefing
Copy `.env.example` to `.env` and set `GEMINI_API_KEY` if you want LLM-phrased executive summaries. When unset or offline, MedChain AI uses its deterministic causal synthesis engine with zero external calls.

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
│   ├── procurement.py         # Net-of-transfer ROP & order sizing
│   ├── decision_intel.py      # Causal insight generator & optional Gemini briefing
│   └── pipeline.py            # Unified 5-engine orchestrator
├── data/scenarios.py          # Challenge Baseline & Metro Regional Network datasets
├── api/
│   ├── security.py            # Schema/bounds validation, path confinement, CSP headers
│   └── server.py              # Pure request dispatcher + ThreadingHTTPServer
└── web/                       # WCAG 2.1 AA semantic HTML5/CSS/ES6 dashboard
```

---

## Engineering Standards

- **Code Quality**: Modular single-responsibility packages, strict `from __future__ import annotations` type hints, `@dataclass(frozen=True, slots=True)`, centralized configuration, and `ruff` rules in `pyproject.toml`.
- **Security**: Zero third-party dependency attack surface; strict `1 MiB` request limit; finite numeric/ISO-date bounds validation; `Path.resolve()` static path traversal confinement; `Content-Security-Policy` (`default-src 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`; safe DOM rendering via `textContent` (no `innerHTML`).
- **Efficiency**: Precomputed Haversine distance matrix, $O(N \log N)$ FEFO sorting, and `slots=True` models; processes a 50-facility, 1,000-batch network in well under 250 ms.
- **Accessibility**: WCAG 2.1 AA semantic landmarks, skip-to-content link, full keyboard-navigable ARIA `tablist` (`ArrowLeft`/`ArrowRight`), `aria-live="polite"` status updates, high-contrast dark theme toggle, `prefers-reduced-motion` support, and a full CLI mode (`--cli`).

---

## Testing & Verification

Run the full unit, scenario, security, and efficiency test suite:
```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
All 20 tests pass out of the box with standard library Python.
