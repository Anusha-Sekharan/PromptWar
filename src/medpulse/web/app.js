/**
 * MedPulse AI accessible client orchestrator.
 */

import {
  authenticateOperator,
  fetchAuditLog,
  logoutOperator,
  postAnalysis,
  postProposalAction,
  postResetProposals,
} from "./api.js";
import {
  renderAuditLog,
  renderExpiry,
  renderInsights,
  renderKpis,
  renderNetworkMap,
  renderProcurement,
  renderStockouts,
  renderTransfers,
} from "./render.js";

const state = {
  report: null,
  isCustom: false,
  customPayload: null,
  stockoutFilter: "all",
  sessionToken: "",
  operatorId: "",
  role: "",
  permissions: new Set(),
};

const els = {
  scenarioSelect: document.getElementById("scenario-select"),
  authForm: document.getElementById("auth-form"),
  operatorIdInput: document.getElementById("operator-id-input"),
  operatorPasswordInput: document.getElementById("operator-password-input"),
  sessionBar: document.getElementById("session-bar"),
  sessionBadge: document.getElementById("session-badge"),
  logoutBtn: document.getElementById("logout-btn"),
  authPermissionNote: document.getElementById("auth-permission-note"),
  scenarioDesc: document.getElementById("scenario-desc"),
  exportReportBtn: document.getElementById("export-report-btn"),
  contrastToggle: document.getElementById("contrast-toggle"),
  statusLive: document.getElementById("status-live"),
  errorBanner: document.getElementById("error-banner"),
  briefing: document.getElementById("executive-briefing"),
  kpiGrid: document.getElementById("kpi-grid"),
  demandMult: document.getElementById("demand-mult"),
  demandMultVal: document.getElementById("demand-mult-val"),
  leadMult: document.getElementById("lead-mult"),
  leadMultVal: document.getElementById("lead-mult-val"),
  maxDist: document.getElementById("max-dist"),
  maxDistVal: document.getElementById("max-dist-val"),
  safetyDays: document.getElementById("safety-days"),
  safetyDaysVal: document.getElementById("safety-days-val"),
  resetSimBtn: document.getElementById("reset-sim-btn"),
  stockoutFilter: document.getElementById("stockout-filter"),
  stockoutsTbody: document.getElementById("stockouts-tbody"),
  transfersTbody: document.getElementById("transfers-tbody"),
  expiryTbody: document.getElementById("expiry-tbody"),
  procurementTbody: document.getElementById("procurement-tbody"),
  insightsList: document.getElementById("insights-list"),
  networkMap: document.getElementById("network-map"),
  networkMapSummary: document.getElementById("network-map-summary"),
  resetProposalsBtn: document.getElementById("reset-proposals-btn"),
  auditSection: document.getElementById("audit-section"),
  refreshAuditBtn: document.getElementById("refresh-audit-btn"),
  auditTbody: document.getElementById("audit-tbody"),
  loadTemplateBtn: document.getElementById("load-template-btn"),
  runCustomBtn: document.getElementById("run-custom-btn"),
  customJsonInput: document.getElementById("custom-json-input"),
};

function announce(message) {
  els.statusLive.textContent = message;
}

function showError(message) {
  if (!message) {
    els.errorBanner.classList.add("hidden");
    els.errorBanner.textContent = "";
    return;
  }
  els.errorBanner.textContent = message;
  els.errorBanner.classList.remove("hidden");
}

function clearSessionState() {
  state.sessionToken = "";
  state.operatorId = "";
  state.role = "";
  state.permissions = new Set();
  updateAuthUi();
}

function updateAuthUi() {
  const signedIn = Boolean(state.sessionToken);
  els.authForm.classList.toggle("hidden", signedIn);
  els.sessionBar.classList.toggle("hidden", !signedIn);
  if (signedIn) {
    const permsList = Array.from(state.permissions).join(", ") || "read-only";
    els.sessionBadge.textContent = `${state.operatorId} (${state.role})`;
    els.authPermissionNote.textContent =
      `Authenticated as ${state.operatorId} [${state.role}]. Granted permissions: ${permsList}.`;
  } else {
    els.sessionBadge.textContent = "";
    els.authPermissionNote.textContent =
      "Sign in with a verified operator account to approve, execute, reject, reset, or audit proposals.";
  }

  els.resetProposalsBtn.disabled = !state.permissions.has("proposal:reset");
  const canAudit = state.permissions.has("audit:read");
  els.auditSection.classList.toggle("hidden", !canAudit);
  if (!canAudit) {
    els.auditTbody.replaceChildren();
  }
  if (state.report) {
    renderTransfers(els.transfersTbody, state.report, handleProposalAction, state.permissions);
  }
}

async function refreshAuditLog() {
  if (!state.sessionToken || !state.permissions.has("audit:read")) return;
  try {
    const data = await fetchAuditLog(state.sessionToken);
    renderAuditLog(els.auditTbody, data.audit_log || []);
  } catch (err) {
    if (err.statusCode === 401) clearSessionState();
    showError(err.message);
  }
}

function getConfigPayload() {
  return {
    demand_multiplier: Number(els.demandMult.value),
    lead_time_multiplier: Number(els.leadMult.value),
    max_transfer_distance_km: Number(els.maxDist.value),
    safety_stock_days: Number(els.safetyDays.value),
  };
}

function updateSliderLabels() {
  const demandText = `${Number(els.demandMult.value).toFixed(2)}x`;
  const leadText = `${Number(els.leadMult.value).toFixed(2)}x`;
  const distText = `${els.maxDist.value} km`;
  const safetyText = `${els.safetyDays.value} days`;

  els.demandMultVal.textContent = demandText;
  els.leadMultVal.textContent = leadText;
  els.maxDistVal.textContent = distText;
  els.safetyDaysVal.textContent = safetyText;

  els.demandMult.setAttribute("aria-valuetext", `${demandText} normal demand`);
  els.leadMult.setAttribute("aria-valuetext", `${leadText} normal supplier lead time`);
  els.maxDist.setAttribute("aria-valuetext", `${distText} maximum transfer distance`);
  els.safetyDays.setAttribute("aria-valuetext", `${safetyText} safety stock buffer`);
}

async function runAnalysis() {
  showError("");
  try {
    const endpoint = state.isCustom ? "/api/analyze-custom" : "/api/analyze";
    const body = state.isCustom
      ? { scenario: state.customPayload, config: getConfigPayload() }
      : { scenario_id: els.scenarioSelect.value, config: getConfigPayload() };
    const data = await postAnalysis(endpoint, body);
    state.report = data;
    renderAll(data);
    announce(`Updated analysis for ${data.scenario.name}.`);
  } catch (err) {
    showError(err.message || "Unable to analyze supply scenario.");
  }
}

async function handleProposalAction(proposalId, status) {
  showError("");
  if (!state.sessionToken) {
    showError("Authentication required. Please sign in with an authorized operator account.");
    return;
  }
  try {
    await postProposalAction(
      state.sessionToken,
      state.report.scenario_key,
      proposalId,
      status,
    );
    announce(`Proposal ${proposalId} marked as ${status}.`);
    await runAnalysis();
    if (state.permissions.has("audit:read")) await refreshAuditLog();
  } catch (err) {
    if (err.statusCode === 401) clearSessionState();
    showError(err.message);
  }
}

function renderAll(report) {
  els.scenarioDesc.textContent = report.scenario.description;
  els.briefing.textContent = report.executive_briefing;
  renderKpis(els.kpiGrid, report.summary);
  renderNetworkMap(els.networkMap, els.networkMapSummary, report);
  renderInsights(els.insightsList, report);
  renderStockouts(els.stockoutsTbody, report, state.stockoutFilter);
  renderTransfers(els.transfersTbody, report, handleProposalAction, state.permissions);
  renderExpiry(els.expiryTbody, report);
  renderProcurement(els.procurementTbody, report);
}

function initTabs() {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));

  function activateTab(tab) {
    for (const t of tabs) {
      const selected = t === tab;
      t.setAttribute("aria-selected", String(selected));
      t.tabIndex = selected ? 0 : -1;
    }
    for (const p of panels) {
      p.classList.toggle("hidden", p.id !== tab.getAttribute("aria-controls"));
    }
  }

  tabs.forEach((tab, idx) => {
    tab.addEventListener("click", () => activateTab(tab));
    tab.addEventListener("keydown", (event) => {
      if (event.key === "ArrowRight") {
        const next = tabs[(idx + 1) % tabs.length];
        next.focus();
        activateTab(next);
      } else if (event.key === "ArrowLeft") {
        const prev = tabs[(idx - 1 + tabs.length) % tabs.length];
        prev.focus();
        activateTab(prev);
      } else if (event.key === "Home") {
        event.preventDefault();
        tabs[0].focus();
        activateTab(tabs[0]);
      } else if (event.key === "End") {
        event.preventDefault();
        const last = tabs[tabs.length - 1];
        last.focus();
        activateTab(last);
      }
    });
  });
}

function initThemeToggle() {
  const saved = window.localStorage.getItem("medpulse-theme");
  if (saved === "high-contrast") {
    document.documentElement.setAttribute("data-theme", "high-contrast");
    els.contrastToggle.setAttribute("aria-pressed", "true");
  }
  els.contrastToggle.addEventListener("click", () => {
    const active = document.documentElement.getAttribute("data-theme") === "high-contrast";
    if (active) {
      document.documentElement.removeAttribute("data-theme");
      els.contrastToggle.setAttribute("aria-pressed", "false");
      window.localStorage.setItem("medpulse-theme", "standard");
      announce("Switched to standard contrast theme.");
    } else {
      document.documentElement.setAttribute("data-theme", "high-contrast");
      els.contrastToggle.setAttribute("aria-pressed", "true");
      window.localStorage.setItem("medpulse-theme", "high-contrast");
      announce("Switched to high contrast dark theme.");
    }
  });
}

function initEvents() {
  els.scenarioSelect.addEventListener("change", () => {
    state.isCustom = false;
    runAnalysis();
  });

  els.authForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    showError("");
    const operatorId = els.operatorIdInput.value.trim();
    const password = els.operatorPasswordInput.value;
    try {
      const session = await authenticateOperator(operatorId, password);
      els.operatorPasswordInput.value = "";
      state.sessionToken = session.token;
      state.operatorId = session.operator_id;
      state.role = session.role;
      state.permissions = new Set(session.permissions || []);
      updateAuthUi();
      announce(`Signed in as ${session.operator_id} with role ${session.role}.`);
      if (state.permissions.has("audit:read")) await refreshAuditLog();
    } catch (err) {
      els.operatorPasswordInput.value = "";
      showError(err.message || "Operator sign-in failed.");
    }
  });

  els.logoutBtn.addEventListener("click", async () => {
    showError("");
    const token = state.sessionToken;
    clearSessionState();
    if (token) {
      try {
        await logoutOperator(token);
      } catch {
        // Local session state is cleared regardless of server token expiry.
      }
    }
    announce("Signed out of operator session.");
  });

  els.refreshAuditBtn.addEventListener("click", refreshAuditLog);

  for (const slider of [els.demandMult, els.leadMult, els.maxDist, els.safetyDays]) {
    slider.addEventListener("input", updateSliderLabels);
    slider.addEventListener("change", runAnalysis);
  }
  els.resetSimBtn.addEventListener("click", () => {
    els.demandMult.value = "1.0";
    els.leadMult.value = "1.0";
    els.maxDist.value = "250";
    els.safetyDays.value = "7";
    updateSliderLabels();
    runAnalysis();
  });
  els.stockoutFilter.addEventListener("change", () => {
    state.stockoutFilter = els.stockoutFilter.value;
    if (state.report) renderStockouts(els.stockoutsTbody, state.report, state.stockoutFilter);
  });
  els.exportReportBtn.addEventListener("click", () => {
    if (!state.report) return;
    const blob = new Blob([JSON.stringify(state.report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `medpulse-report-${state.report.scenario.scenario_id}.json`;
    link.click();
    URL.revokeObjectURL(url);
    announce("Exported supply intelligence report as JSON.");
  });
  els.resetProposalsBtn.addEventListener("click", async () => {
    showError("");
    if (!state.sessionToken) {
      showError("Authentication required to reset proposal authorizations.");
      return;
    }
    try {
      await postResetProposals(state.sessionToken);
      announce("All transfer proposal authorizations reset to pending.");
      await runAnalysis();
      if (state.permissions.has("audit:read")) await refreshAuditLog();
    } catch (err) {
      if (err.statusCode === 401) clearSessionState();
      showError(err.message);
    }
  });
  els.loadTemplateBtn.addEventListener("click", () => {
    if (state.report?.scenario) {
      els.customJsonInput.value = JSON.stringify(state.report.scenario, null, 2);
      announce("Loaded current scenario JSON template into editor.");
    }
  });
  els.runCustomBtn.addEventListener("click", () => {
    try {
      state.customPayload = JSON.parse(els.customJsonInput.value);
      state.isCustom = true;
      runAnalysis();
    } catch {
      showError("Invalid JSON syntax in custom scenario editor.");
    }
  });
}

async function boot() {
  initTabs();
  initThemeToggle();
  initEvents();
  updateSliderLabels();
  updateAuthUi();
  await runAnalysis();
}

boot();
