/**
 * MedPulse AI API client & verified operator session helper.
 */

function makeClientToken() {
  if (globalThis.crypto && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

export async function authenticateOperator(operatorId, password) {
  const resp = await fetch("/api/auth/session", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Request-Id": makeClientToken(),
    },
    body: JSON.stringify({ operator_id: operatorId, password }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || "Unable to authenticate operator session.");
  }
  return data;
}

export async function logoutOperator(token) {
  const resp = await fetch("/api/auth/logout", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      "X-Request-Id": makeClientToken(),
    },
    body: JSON.stringify({}),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || "Unable to terminate operator session.");
  }
  return data;
}

export async function postAnalysis(endpoint, body) {
  const resp = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || "Analysis request failed.");
  }
  return data;
}

export async function postProposalAction(token, scenarioKey, proposalId, status) {
  const resp = await fetch("/api/proposals/action", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      "X-Request-Id": makeClientToken(),
      "X-Request-Nonce": makeClientToken(),
    },
    body: JSON.stringify({
      scenario_key: scenarioKey,
      proposal_id: proposalId,
      status,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    const err = new Error(data.error || "Failed to update proposal status.");
    err.statusCode = resp.status;
    throw err;
  }
  return data;
}

export async function postResetProposals(token) {
  const resp = await fetch("/api/proposals/reset", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      "X-Request-Id": makeClientToken(),
      "X-Request-Nonce": makeClientToken(),
    },
    body: JSON.stringify({}),
  });
  const data = await resp.json();
  if (!resp.ok) {
    const err = new Error(data.error || "Failed to reset proposal authorizations.");
    err.statusCode = resp.status;
    throw err;
  }
  return data;
}

export async function fetchAuditLog(token) {
  const resp = await fetch("/api/proposals/audit", {
    method: "GET",
    headers: {
      Authorization: `Bearer ${token}`,
      "X-Request-Id": makeClientToken(),
    },
  });
  const data = await resp.json();
  if (!resp.ok) {
    const err = new Error(data.error || "Unable to load audit log.");
    err.statusCode = resp.status;
    throw err;
  }
  return data;
}
