/**
 * MedChain AI API client & signed operator session helper.
 */

export async function createOperatorSession(role = "pharmacist", operatorId = "duty-pharmacist") {
  const resp = await fetch("/api/auth/session", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator_id: operatorId, role }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || "Unable to authenticate operator session.");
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
    },
    body: JSON.stringify({
      scenario_key: scenarioKey,
      proposal_id: proposalId,
      status,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || "Failed to update proposal status.");
  }
  return data;
}

export async function postResetProposals(token) {
  const resp = await fetch("/api/proposals/reset", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({}),
  });
  const data = await resp.json();
  if (!resp.ok) {
    throw new Error(data.error || "Failed to reset proposal authorizations.");
  }
  return data;
}
