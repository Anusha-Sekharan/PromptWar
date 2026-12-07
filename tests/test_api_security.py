"""Integration and security tests for the MedChain AI HTTP API and static UI."""

from __future__ import annotations

import json
import unittest
from http import HTTPStatus

from medchain.api.security import MAX_REQUEST_BODY_BYTES
from medchain.api.server import WEB_ROOT, NetworkStateStore, dispatch_request
from medchain.data import build_challenge_baseline


class ApiSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = NetworkStateStore()

    def _call(
        self, method: str, path: str, payload: object | None = None
    ) -> tuple[HTTPStatus, dict[str, str], bytes]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        return dispatch_request(method, path, body, self.store)

    def test_health_and_security_headers(self) -> None:
        status, headers, body = self._call("GET", "/api/health")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(json.loads(body)["status"], "ok")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))

    def test_analyze_and_proposal_approval_workflow(self) -> None:
        status, _, body = self._call(
            "POST",
            "/api/analyze",
            {"scenario_id": "challenge_baseline", "config": {"demand_multiplier": 1.2}},
        )
        self.assertEqual(status, HTTPStatus.OK)
        report = json.loads(body)
        first_id = report["transfer_proposals"][0]["proposal_id"]

        act_status, _, act_body = self._call(
            "POST",
            "/api/proposals/action",
            {"proposal_id": first_id, "status": "approved"},
        )
        self.assertEqual(act_status, HTTPStatus.OK)
        self.assertEqual(json.loads(act_body)["status"], "approved")

        _, _, updated_body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        updated = json.loads(updated_body)
        matched = [t for t in updated["transfer_proposals"] if t["proposal_id"] == first_id]
        self.assertEqual(matched[0]["status"], "approved")

    def test_custom_scenario_validation_and_analysis(self) -> None:
        scenario_dict = build_challenge_baseline().to_dict()
        status, _, body = self._call(
            "POST",
            "/api/analyze-custom",
            {"scenario": scenario_dict, "config": {"demand_multiplier": 1.0}},
        )
        self.assertEqual(status, HTTPStatus.OK)
        parsed = json.loads(body)
        self.assertEqual(parsed["scenario"]["scenario_id"], "challenge_baseline")

    def test_rejects_path_traversal_oversized_and_invalid_inputs(self) -> None:
        status, _, _ = self._call("GET", "/../../pyproject.toml")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)

        bad_status, _, bad_body = self._call(
            "POST",
            "/api/analyze",
            {"scenario_id": "challenge_baseline", "config": {"demand_multiplier": -5}},
        )
        self.assertEqual(bad_status, HTTPStatus.BAD_REQUEST)
        self.assertIn("error", json.loads(bad_body))

        nan_status, _, _ = dispatch_request(
            "POST",
            "/api/analyze",
            b'{"scenario_id":"challenge_baseline","config":{"demand_multiplier":NaN}}',
            self.store,
        )
        self.assertEqual(nan_status, HTTPStatus.BAD_REQUEST)

        big_status, _, _ = dispatch_request(
            "POST",
            "/api/analyze",
            b"x" * (MAX_REQUEST_BODY_BYTES + 1),
            self.store,
        )
        self.assertEqual(big_status, HTTPStatus.BAD_REQUEST)

    def test_static_files_and_method_not_allowed(self) -> None:
        for asset in ("/", "/index.html", "/styles.css", "/app.js"):
            status, headers, body = self._call("GET", asset)
            self.assertEqual(status, HTTPStatus.OK)
            self.assertGreater(len(body), 100)
            self.assertEqual(headers.get("X-Frame-Options"), "DENY")

        status, _, _ = self._call("DELETE", "/api/health")
        self.assertEqual(status, HTTPStatus.METHOD_NOT_ALLOWED)

    def test_custom_scenario_rejects_duplicate_and_unknown_references(self) -> None:
        base = build_challenge_baseline().to_dict()
        dup_fac = json.loads(json.dumps(base))
        dup_fac["facilities"].append(dup_fac["facilities"][0])
        status, _, body = self._call("POST", "/api/analyze-custom", {"scenario": dup_fac})
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        self.assertIn("Duplicate facility_id", json.loads(body)["error"])

        bad_batch = json.loads(json.dumps(base))
        bad_batch["batches"][0]["facility_id"] = "UNKNOWN-FAC"
        b_status, _, b_body = self._call("POST", "/api/analyze-custom", {"scenario": bad_batch})
        self.assertEqual(b_status, HTTPStatus.BAD_REQUEST)
        self.assertIn("unknown facility_id", json.loads(b_body)["error"])

    def test_frontend_avoids_unsafe_inner_html_and_includes_wcag_landmarks(self) -> None:
        js_source = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        html_source = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(js_source, r"\.innerHTML\s*=")
        self.assertNotRegex(js_source, r"insertAdjacentHTML")
        self.assertIn('class="skip-link"', html_source)
        self.assertIn('aria-live="polite"', html_source)
        self.assertIn('role="tablist"', html_source)
        self.assertIn('class="map-legend"', html_source)
        self.assertIn("aria-valuetext", js_source)


if __name__ == "__main__":
    unittest.main()
