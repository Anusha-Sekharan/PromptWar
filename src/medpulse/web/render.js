/**
 * Safe DOM rendering helpers for MedPulse AI (strict textContent, zero HTML sinks).
 */

export function el(tag, className = "", text = "") {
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

function buildLookupMaps(report) {
  const facMap = new Map(report.scenario.facilities.map((f) => [f.facility_id, f]));
  const medMap = new Map(report.scenario.medicines.map((m) => [m.medicine_id, m]));
  return { facMap, medMap };
}

export function renderKpis(container, summary) {
  container.replaceChildren();
  const cards = [
    ["Critical Stockout Alerts", String(summary.critical_stockout_count)],
    ["Shortages Mitigated", String(summary.shortages_mitigated_by_transfer)],
    [
      "Active Transfer Proposals",
      `${summary.transfer_proposal_count} (${summary.total_transfer_units} units)`,
    ],
    ["Expiry Units Rescued", String(summary.total_units_saved_from_expiry)],
    ["Waste Value Saved", `$${Number(summary.total_value_saved_usd).toFixed(2)}`],
    ["Procurement Spend", `$${Number(summary.total_procurement_cost_usd).toFixed(2)}`],
  ];
  for (const [label, value] of cards) {
    const card = el("div", "kpi-card");
    card.append(el("span", "kpi-label", label), el("strong", "kpi-value", value));
    container.append(card);
  }
}

export function renderNetworkMap(svg, summaryEl, report) {
  svg.replaceChildren();
  const facilities = report.scenario.facilities;
  if (!facilities.length) return;

  const activeTransfers = report.transfer_proposals.filter((t) => t.status !== "rejected");
  const summaryText =
    `${facilities.length} facilities plotted; ` +
    `${activeTransfers.length} active transfer corridors.`;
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
    coords.set(fac.facility_id, { x: padX + nx * width, y: padY + ny * height });
  }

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
    svg.append(
      svgEl("line", {
        x1: src.x,
        y1: src.y,
        x2: dst.x,
        y2: dst.y,
        stroke: "#0b5cab",
        "stroke-width": "2.5",
        "stroke-dasharray": "6 4",
      }),
    );
    const label = svgEl("text", {
      x: (src.x + dst.x) / 2,
      y: (src.y + dst.y) / 2 - 6,
      "text-anchor": "middle",
      "font-size": "11",
      "font-weight": "700",
      fill: "currentColor",
    });
    label.textContent = `${trf.quantity}u ${trf.medicine_id}`;
    svg.append(label);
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
    svg.append(
      svgEl("circle", {
        cx: pt.x,
        cy: pt.y,
        r: "14",
        fill: colorBySev[sev] || "#15803d",
        stroke: "#ffffff",
        "stroke-width": "2.5",
      }),
    );
    const text = svgEl("text", {
      x: pt.x,
      y: pt.y + 28,
      "text-anchor": "middle",
      "font-size": "11",
      "font-weight": "700",
      fill: "currentColor",
    });
    text.textContent = fac.facility_id;
    svg.append(text);
  }
  summaryEl.textContent = summaryText;
}

export function renderInsights(container, report) {
  container.replaceChildren();
  if (!report.decision_insights.length) {
    container.append(el("p", "panel-note", "All facilities are within healthy thresholds."));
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
    container.append(card);
  }
}

export function renderStockouts(tbody, report, filter) {
  const { facMap, medMap } = buildLookupMaps(report);
  tbody.replaceChildren();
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
    const dos = p.days_until_stockout !== null ? `${p.days_until_stockout.toFixed(1)}d` : "None";
    const win = p.confidence_interval_days
      ? `${p.confidence_interval_days[0].toFixed(1)}-${p.confidence_interval_days[1].toFixed(1)}d`
      : "—";
    const sevCell = el("td");
    sevCell.append(el("span", `badge badge-${p.severity}`, p.severity));
    const trend = `${p.demand_trend_per_day >= 0 ? "+" : ""}${p.demand_trend_per_day.toFixed(2)}`;
    tr.append(
      el("td", "", facName),
      el("td", "", medName),
      el("td", "", String(p.current_usable_stock)),
      el("td", "", `${p.predicted_daily_demand.toFixed(2)}/d`),
      el("td", "", trend),
      el("td", "", dos),
      el("td", "", win),
      sevCell,
    );
    tbody.append(tr);
  }
}

export function renderTransfers(tbody, report, onAction, permissions = new Set()) {
  const { facMap, medMap } = buildLookupMaps(report);
  tbody.replaceChildren();
  if (!report.transfer_proposals.length) {
    const tr = el("tr");
    const td = el("td", "", "No inter-facility transfers required under current parameters.");
    td.colSpan = 9;
    tr.append(td);
    tbody.append(tr);
    return;
  }

  const allowedTransitions = {
    pending: new Set(["approved", "rejected"]),
    approved: new Set(["executed", "rejected"]),
    rejected: new Set(),
    executed: new Set(),
  };

  for (const t of report.transfer_proposals) {
    const tr = el("tr");
    const srcName = facMap.get(t.source_facility_id)?.name || t.source_facility_id;
    const dstName = facMap.get(t.target_facility_id)?.name || t.target_facility_id;
    const medName = medMap.get(t.medicine_id)?.name || t.medicine_id;
    const actionTd = el("td");
    actionTd.append(el("span", `badge badge-${t.status}`, t.status));

    const actions = el("div", "action-group");
    const allowed = allowedTransitions[t.status] || new Set();
    for (const [label, nextStatus, reqPerm] of [
      ["Approve", "approved", "proposal:approve"],
      ["Execute", "executed", "proposal:execute"],
      ["Reject", "rejected", "proposal:reject"],
    ]) {
      const btn = el("button", "btn btn-secondary btn-sm", label);
      btn.type = "button";
      btn.disabled = !allowed.has(nextStatus) || !permissions.has(reqPerm);
      btn.setAttribute("aria-label", `${label} transfer proposal ${t.proposal_id}`);
      btn.addEventListener("click", () => onAction(t.proposal_id, nextStatus));
      actions.append(btn);
    }
    actionTd.append(actions);

    const targetDos = t.target_days_of_supply_after_transfer !== null
      ? `${t.target_days_of_supply_after_transfer.toFixed(1)}d`
      : "—";
    const transit = `${t.distance_km.toFixed(1)} km / ${t.estimated_transit_days.toFixed(2)}d`;
    const rescued = `${t.units_saved_from_expiry}u ($${t.estimated_value_saved_usd.toFixed(2)})`;
    tr.append(
      el("td", "", t.proposal_id),
      el("td", "", `${medName} (${t.batch_id})`),
      el("td", "", `${srcName} → ${dstName}`),
      el("td", "", String(t.quantity)),
      el("td", "", transit),
      el("td", "", targetDos),
      el("td", "", rescued),
      el("td", "", `${t.feasibility_score.toFixed(1)}/100`),
      actionTd,
    );
    tbody.append(tr);
  }
}

export function renderExpiry(tbody, report) {
  const { facMap, medMap } = buildLookupMaps(report);
  tbody.replaceChildren();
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
    tbody.append(tr);
  }
}

export function renderProcurement(tbody, report) {
  const { facMap, medMap } = buildLookupMaps(report);
  tbody.replaceChildren();
  if (!report.procurement_recommendations.length) {
    const tr = el("tr");
    const td = el("td", "", "No immediate supplier purchase orders required.");
    td.colSpan = 9;
    tr.append(td);
    tbody.append(tr);
    return;
  }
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
    tbody.append(tr);
  }
}

export function renderAuditLog(tbody, entries) {
  tbody.replaceChildren();
  if (!entries.length) {
    const tr = el("tr");
    const td = el("td", "", "No proposal audit events recorded yet.");
    td.colSpan = 6;
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const entry of entries.slice().reverse()) {
    const tr = el("tr");
    tr.append(
      el("td", "", entry.timestamp || ""),
      el("td", "", entry.request_id || "—"),
      el("td", "", `${entry.operator_id} (${entry.role})`),
      el("td", "", entry.proposal_id || "*"),
      el("td", "", `${entry.from_status} → ${entry.to_status}`),
      el("td", "", entry.scenario_key || "*"),
    );
    tbody.append(tr);
  }
}
