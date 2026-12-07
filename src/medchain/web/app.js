/**
 * MedChain AI accessible client controller.
 * Uses safe DOM creation (`textContent`, never `innerHTML`) for XSS prevention.
 */

const state = {
  report: null,
  isCustom: false,
  customPayload: null,
  stockoutFilter: "all",
};

const els = {
  scenarioSelect: document.getElementById("scenario-select"),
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
  loadTemplateBtn: document.getElementById("load-template-btn"),
  runCustomBtn: document.getElementById("run-custom-btn"),
  customJsonInput: document.getElementById("custom-json-input"),
};

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== "") node.textContent = text;
  return node;
}

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  return node;
}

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

    const resp = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || "Analysis request failed.");
    }
    state.report = data;
    renderReport(data);
    announce(`Updated analysis for ${data.scenario.name}.`);
  } catch (err) {
    showError(err.message || "Unable to analyze supply scenario.");
  }
}

function renderReport(report) {
  els.scenarioDesc.textContent = report.scenario.description;
  els.briefing.textContent = report.executive_briefing;
  renderKpis(report.summary);
  renderNetworkMap(report);
  renderInsights(report);
  renderStockouts(report);
  renderTransfers(report);
  renderExpiry(report);
  renderProcurement(report);
}

function renderKpis(summary) {
  els.kpiGrid.replaceChildren();
  const cards = [
    ["Critical Stockout Alerts", String(summary.critical_stockout_count)],
    ["Shortages Mitigated", String(summary.shortages_mitigated_by_transfer)],
    ["Transfer Proposals", `${summary.transfer_proposal_count} (${summary.total_transfer_units} units)`],
    ["Expiry Units Rescued", String(summary.total_units_saved_from_expiry)],
    ["Waste Value Saved", `$${Number(summary.total_value_saved_usd).toFixed(2)}`],
    ["Procurement Spend", `$${Number(summary.total_procurement_cost_usd).toFixed(2)}`],
  ];

  for (const [label, value] of cards) {
    const card = el("div", "kpi-card");
    card.append(el("span", "kpi-label", label), el("strong", "kpi-value", value));
    els.kpiGrid.append(card);
  }
}

function buildLookupMaps(report) {
  const facMap = new Map(report.scenario.facilities.map((f) => [f.facility_id, f]));
  const medMap = new Map(report.scenario.medicines.map((m) => [m.medicine_id, m]));
  return { facMap, medMap };
}

function renderNetworkMap(report) {
  const svg = els.networkMap;
  svg.replaceChildren();
  const facilities = report.scenario.facilities;
  if (!facilities.length) return;

  const activeTransfers = report.transfer_proposals.filter((t) => t.status !== "rejected");
  const summaryText = `${facilities.length} facilities plotted; ${activeTransfers.length} active transfer corridors.`;
  svg.setAttribute("aria-label", `Supply network map: ${summaryText}`);

  const titleNode = svgEl("title");
  titleNode.textContent = `Supply Network Map for ${report.scenario.name}`;
  const descNode = svgEl("desc");
  descNode.textContent = summaryText;
  svg.append(titleNode, descNode);

  const lats = facilities.map((f) => f.latitude);
  const lons = facilities.map((f) => f.longitude);
  const minLat = Math.min(...lats);
  const maxLat = Math.max(...lats);
  const minLon = Math.min(...lons);
  const maxLon = Math.max(...lons);
  const padX = 70;
  const padY = 45;
  const width = 640 - padX * 2;
  const height = 320 - padY * 2;

  const coords = new Map();
  for (const fac of facilities) {
    const nx = maxLon === minLon ? 0.5 : (fac.longitude - minLon) / (maxLon - minLon);
    const ny = maxLat === minLat ? 0.5 : 1 - (fac.latitude - minLat) / (maxLat - minLat);
    coords.set(fac.facility_id, {
      x: padX + nx * width,
      y: padY + ny * height,
    });
  }

  // Determine worst severity per facility for node coloring.
  const worstSeverity = new Map();
  const rank = { critical: 0, high: 1, moderate: 2, low: 3, healthy: 4 };
  for (const pred of report.stockout_predictions) {
    const cur = worstSeverity.get(pred.facility_id);
    if (!cur || rank[pred.severity] < rank[cur]) {
      worstSeverity.set(pred.facility_id, pred.severity);
    }
  }

  for (const trf of activeTransfers) {
    const src = coords.get(trf.source_facility_id);
    const dst = coords.get(trf.target_facility_id);
    if (!src || !dst) continue;
    const line = svgEl("line", {
      x1: src.x,
      y1: src.y,
      x2: dst.x,
      y2: dst.y,
      stroke: "#0b5cab",
      "stroke-width": "2.5",
      "stroke-dasharray": "6 4",
    });
    const midX = (src.x + dst.x) / 2;
    const midY = (src.y + dst.y) / 2 - 6;
    const label = svgEl("text", {
      x: midX,
      y: midY,
      "text-anchor": "middle",
      "font-size": "11",
      "font-weight": "700",
      fill: "currentColor",
    });
    label.textContent = `${trf.quantity}u ${trf.medicine_id}`;
    svg.append(line, label);
  }

  const colorBySev = {
    critical: "#dc2626",
    high: "#ea580c",
    moderate: "#d97706",
    low: "#16a34a",
    healthy: "#15803d",
  };

  for (const fac of facilities) {
    const pt = coords.get(fac.facility_id);
    const sev = worstSeverity.get(fac.facility_id) || "healthy";
    const circle = svgEl("circle", {
      cx: pt.x,
      cy: pt.y,
      r: "14",
      fill: colorBySev[sev] || "#15803d",
      stroke: "#ffffff",
      "stroke-width": "2.5",
    });
    const text = svgEl("text", {
      x: pt.x,
      y: pt.y + 28,
      "text-anchor": "middle",
      "font-size": "11",
      "font-weight": "700",
      fill: "currentColor",
    });
    text.textContent = fac.facility_id;
    svg.append(circle, text);
  }

  els.networkMapSummary.textContent = `${facilities.length} facilities plotted; ${activeTransfers.length} active transfer corridors.`;
}

function renderInsights(report) {
  els.insightsList.replaceChildren();
  if (!report.decision_insights.length) {
    els.insightsList.append(el("p", "panel-note", "All facilities are operating within healthy thresholds."));
    return;
  }

  for (const ins of report.decision_insights) {
    const card = el("article", `insight-card severity-${ins.severity}`);
    card.append(
      el("h3", "", ins.title),
      el("p", "", `Why: ${ins.why_it_occurs}`),
      el("p", "", `Action: ${ins.recommended_action}`),
      el("p", "", `Impact: ${ins.quantified_impact}`),
    );
    els.insightsList.append(card);
  }
}

function renderStockouts(report) {
  const { facMap, medMap } = buildLookupMaps(report);
  els.stockoutsTbody.replaceChildren();

  const filter = state.stockoutFilter;
  const rows = report.stockout_predictions.filter((p) => {
    if (filter === "critical") return p.severity === "critical";
    if (filter === "high") return p.severity === "critical" || p.severity === "high";
    if (filter === "moderate") {
      return p.severity === "critical" || p.severity === "high" || p.severity === "moderate";
    }
    return true;
  });

  for (const p of rows) {
    const tr = el("tr");
    const facName = facMap.get(p.facility_id)?.name || p.facility_id;
    const medName = medMap.get(p.medicine_id)?.name || p.medicine_id;
    const dos = p.days_until_stockout !== null ? `${p.days_until_stockout.toFixed(1)}d` : "No demand";
    const win = p.confidence_interval_days
      ? `${p.confidence_interval_days[0].toFixed(1)}-${p.confidence_interval_days[1].toFixed(1)}d`
      : "—";
    const sevBadge = el("span", `badge badge-${p.severity}`, p.severity);
    const sevCell = el("td");
    sevCell.append(sevBadge);

    tr.append(
      el("td", "", facName),
      el("td", "", medName),
      el("td", "", String(p.current_usable_stock)),
      el("td", "", `${p.predicted_daily_demand.toFixed(2)}/d`),
      el("td", "", `${p.demand_trend_per_day >= 0 ? "+" : ""}${p.demand_trend_per_day.toFixed(2)}`),
      el("td", "", dos),
      el("td", "", win),
      sevCell,
    );
    els.stockoutsTbody.append(tr);
  }
}

function renderTransfers(report) {
  const { facMap, medMap } = buildLookupMaps(report);
  els.transfersTbody.replaceChildren();

  if (!report.transfer_proposals.length) {
    const tr = el("tr");
    const td = el("td", "", "No inter-facility transfers required under current parameters.");
    td.colSpan = 9;
    tr.append(td);
    els.transfersTbody.append(tr);
    return;
  }

  for (const t of report.transfer_proposals) {
    const tr = el("tr");
    const srcName = facMap.get(t.source_facility_id)?.name || t.source_facility_id;
    const dstName = facMap.get(t.target_facility_id)?.name || t.target_facility_id;
    const medName = medMap.get(t.medicine_id)?.name || t.medicine_id;

    const actionTd = el("td");
    actionTd.append(el("span", `badge badge-${t.status}`, t.status));

    const actions = el("div", "action-group");
    for (const [label, status] of [
      ["Approve", "approved"],
      ["Execute", "executed"],
      ["Reject", "rejected"],
    ]) {
      const btn = el("button", "btn btn-secondary btn-sm", label);
      btn.type = "button";
      btn.setAttribute("aria-label", `${label} transfer proposal ${t.proposal_id}`);
      btn.addEventListener("click", () => updateProposalStatus(t.proposal_id, status));
      actions.append(btn);
    }
    actionTd.append(actions);

    const targetDos = t.target_days_of_supply_after_transfer !== null
      ? `${t.target_days_of_supply_after_transfer.toFixed(1)}d`
      : "—";

    tr.append(
      el("td", "", t.proposal_id),
      el("td", "", `${medName} (${t.batch_id})`),
      el("td", "", `${srcName} → ${dstName}`),
      el("td", "", String(t.quantity)),
      el("td", "", `${t.distance_km.toFixed(1)} km / ${t.estimated_transit_days.toFixed(2)}d`),
      el("td", "", targetDos),
      el("td", "", `${t.units_saved_from_expiry}u ($${t.estimated_value_saved_usd.toFixed(2)})`),
      el("td", "", `${t.feasibility_score.toFixed(1)}/100`),
      actionTd,
    );
    els.transfersTbody.append(tr);
  }
}

function renderExpiry(report) {
  const { facMap, medMap } = buildLookupMaps(report);
  els.expiryTbody.replaceChildren();

  for (const r of report.expiry_risks) {
    const tr = el("tr");
    const facName = facMap.get(r.facility_id)?.name || r.facility_id;
    const medName = medMap.get(r.medicine_id)?.name || r.medicine_id;
    tr.append(
      el("td", "", r.batch_id),
      el("td", "", facName),
      el("td", "", medName),
      el("td", "", String(r.quantity)),
      el("td", "", `${r.days_until_expiry}d`),
      el("td", "", String(r.projected_waste_units)),
      el("td", "", `$${r.estimated_waste_value_usd.toFixed(2)}`),
      el("td", "", r.recommended_action.replaceAll("_", " ")),
    );
    els.expiryTbody.append(tr);
  }
}

function renderProcurement(report) {
  const { facMap, medMap } = buildLookupMaps(report);
  els.procurementTbody.replaceChildren();

  for (const p of report.procurement_recommendations) {
    const tr = el("tr");
    const facName = facMap.get(p.facility_id)?.name || p.facility_id;
    const medName = medMap.get(p.medicine_id)?.name || p.medicine_id;
    const urgCell = el("td");
    urgCell.append(el("span", `badge badge-${p.urgency}`, p.urgency));

    tr.append(
      el("td", "", facName),
      el("td", "", medName),
      el("td", "", `${p.current_usable_stock} (+${p.planned_inbound_transfer_units})`),
      el("td", "", String(p.reorder_point_units)),
      el("td", "", String(p.recommended_order_quantity)),
      el("td", "", `${p.lead_time_days}d`),
      el("td", "", `$${p.estimated_cost_usd.toFixed(2)}`),
      urgCell,
      el("td", "", p.rationale),
    );
    els.procurementTbody.append(tr);
  }
}

async function updateProposalStatus(proposalId, status) {
  showError("");
  try {
    const resp = await fetch("/api/proposals/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId, status }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || "Failed to update proposal status.");
    }
    announce(`Proposal ${proposalId} marked as ${status}.`);
    await runAnalysis();
  } catch (err) {
    showError(err.message);
  }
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
  const saved = window.localStorage.getItem("medchain-theme");
  if (saved === "high-contrast") {
    document.documentElement.setAttribute("data-theme", "high-contrast");
    els.contrastToggle.setAttribute("aria-pressed", "true");
  }

  els.contrastToggle.addEventListener("click", () => {
    const active = document.documentElement.getAttribute("data-theme") === "high-contrast";
    if (active) {
      document.documentElement.removeAttribute("data-theme");
      els.contrastToggle.setAttribute("aria-pressed", "false");
      window.localStorage.setItem("medchain-theme", "standard");
      announce("Switched to standard contrast theme.");
    } else {
      document.documentElement.setAttribute("data-theme", "high-contrast");
      els.contrastToggle.setAttribute("aria-pressed", "true");
      window.localStorage.setItem("medchain-theme", "high-contrast");
      announce("Switched to high contrast dark theme.");
    }
  });
}

function initEvents() {
  els.scenarioSelect.addEventListener("change", () => {
    state.isCustom = false;
    runAnalysis();
  });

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
    if (state.report) renderStockouts(state.report);
  });

  els.exportReportBtn.addEventListener("click", () => {
    if (!state.report) return;
    const blob = new Blob([JSON.stringify(state.report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `medchain-report-${state.report.scenario.scenario_id}.json`;
    link.click();
    URL.revokeObjectURL(url);
    announce("Exported supply intelligence report as JSON.");
  });

  els.resetProposalsBtn.addEventListener("click", async () => {
    showError("");
    try {
      const resp = await fetch("/api/proposals/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!resp.ok) throw new Error("Failed to reset transfer authorizations.");
      announce("All transfer proposal authorizations reset to pending.");
      await runAnalysis();
    } catch (err) {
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
      const parsed = JSON.parse(els.customJsonInput.value);
      state.customPayload = parsed;
      state.isCustom = true;
      runAnalysis();
    } catch {
      showError("Invalid JSON syntax in custom scenario editor.");
    }
  });
}

initTabs();
initThemeToggle();
initEvents();
updateSliderLabels();
runAnalysis();
