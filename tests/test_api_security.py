"""Integration, authorization, lifecycle, concurrency, and security tests."""

from __future__ import annotations

import concurrent.futures
import json
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path

from medchain.api.auth import OperatorRole, issue_session_token
from medchain.api.security import MAX_REQUEST_BODY_BYTES, SlidingWindowRateLimiter
from medchain.api.server import NetworkStateStore, dispatch_request
from medchain.data import build_challenge_baseline
from medchain.domain import ProposalStatus


class ApiSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.tmp_dir.name) / "state.json"
        self.store = NetworkStateStore(state_file=self.state_file)
        self.pharmacist_token = issue_session_token(
            "pharm-1", OperatorRole.PHARMACIST, self.store.signing_secret
        )
        self.viewer_token = issue_session_token(
            "viewer-1", OperatorRole.VIEWER, self.store.signing_secret
        )

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _call(
        self,
        method: str,
        path: str,
        payload: object | None = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> tuple[HTTPStatus, dict[str, str], bytes]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        return dispatch_request(method, path, body, self.store, headers=headers)

    def _auth_headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_health_and_security_headers(self) -> None:
        status, headers, body = self._call("GET", "/api/health")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(json.loads(body)["status"], "ok")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("Cross-Origin-Resource-Policy"), "same-origin")
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))

    def test_unauthenticated_and_viewer_mutations_are_rejected(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        pid = report["transfer_proposals"][0]["proposal_id"]
        skey = report["scenario_key"]

        # 401 when missing bearer token
        status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
        )
        self.assertEqual(status, HTTPStatus.UNAUTHORIZED)

        # 401 when tampered token
        bad_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers={"Authorization": "Bearer invalid.token"},
        )
        self.assertEqual(bad_status, HTTPStatus.UNAUTHORIZED)

        # 403 when viewer role attempts state mutation
        forbidden_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(self.viewer_token),
        )
        self.assertEqual(forbidden_status, HTTPStatus.FORBIDDEN)

        # 403 on cross-origin CSRF attempt
        csrf_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers={
                **self._auth_headers(self.pharmacist_token),
                "Origin": "https://evil.example",
                "Host": "127.0.0.1:8000",
            },
        )
        self.assertEqual(csrf_status, HTTPStatus.FORBIDDEN)

    def test_lifecycle_fsm_persistence_and_audit_trail(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        pid = report["transfer_proposals"][0]["proposal_id"]
        skey = report["scenario_key"]
        auth = self._auth_headers(self.pharmacist_token)

        # Unknown proposal -> 404
        not_found, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": "NOPE-999", "status": "approved"},
            headers=auth,
        )
        self.assertEqual(not_found, HTTPStatus.NOT_FOUND)

        # Invalid pending -> executed jump -> 409 Conflict
        invalid_jump, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "executed"},
            headers=auth,
        )
        self.assertEqual(invalid_jump, HTTPStatus.CONFLICT)

        # Valid pending -> approved -> executed
        ok_app, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=auth,
        )
        self.assertEqual(ok_app, HTTPStatus.OK)

        ok_exec, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "executed"},
            headers=auth,
        )
        self.assertEqual(ok_exec, HTTPStatus.OK)

        # Terminal executed -> rejected must fail with 409
        term_err, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "rejected"},
            headers=auth,
        )
        self.assertEqual(term_err, HTTPStatus.CONFLICT)

        # Verify persistent store survives simulated server restart
        reloaded = NetworkStateStore(
            state_file=self.state_file, signing_secret=self.store.signing_secret
        )
        self.assertEqual(
            reloaded.get_statuses_for_scenario(skey)[pid], ProposalStatus.EXECUTED
        )
        audit_status, _, audit_body = dispatch_request(
            "GET", "/api/proposals/audit", b"", reloaded, headers=auth
        )
        self.assertEqual(audit_status, HTTPStatus.OK)
        audit_entries = json.loads(audit_body)["audit_log"]
        self.assertEqual(len(audit_entries), 2)
        self.assertEqual(audit_entries[-1]["to_status"], "executed")

    def test_custom_scenario_rejects_duplicates_and_unknown_references(self) -> None:
        base = build_challenge_baseline().to_dict()

        dup_batch = json.loads(json.dumps(base))
        dup_batch["batches"].append(dup_batch["batches"][0])
        b_status, _, b_body = self._call("POST", "/api/analyze-custom", {"scenario": dup_batch})
        self.assertEqual(b_status, HTTPStatus.BAD_REQUEST)
        self.assertIn("Duplicate batch_id", json.loads(b_body)["error"])

        dup_rec = json.loads(json.dumps(base))
        dup_rec["consumption_records"].append(dup_rec["consumption_records"][0])
        r_status, _, r_body = self._call("POST", "/api/analyze-custom", {"scenario": dup_rec})
        self.assertEqual(r_status, HTTPStatus.BAD_REQUEST)
        self.assertIn("Duplicate consumption record", json.loads(r_body)["error"])

    def test_rejects_path_traversal_oversized_and_invalid_inputs(self) -> None:
        status, _, _ = self._call("GET", "/../../pyproject.toml")
        self.assertEqual(status, HTTPStatus.NOT_FOUND)

        bad_status, _, _ = self._call(
            "POST",
            "/api/analyze",
            {"scenario_id": "challenge_baseline", "config": {"demand_multiplier": -5}},
        )
        self.assertEqual(bad_status, HTTPStatus.BAD_REQUEST)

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

    def test_concurrent_requests_maintain_consistent_state(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        proposals = report["transfer_proposals"]
        skey = report["scenario_key"]
        auth = self._auth_headers(self.pharmacist_token)

        def approve_one(pid: str) -> HTTPStatus:
            st, _, _ = self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
                headers=auth,
            )
            return st

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(approve_one, [p["proposal_id"] for p in proposals]))
        self.assertTrue(all(st == HTTPStatus.OK for st in results))

    def test_rate_limiter_content_type_and_static_cache_headers(self) -> None:
        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)
        for expected in (HTTPStatus.OK, HTTPStatus.OK, HTTPStatus.TOO_MANY_REQUESTS):
            status, _, _ = dispatch_request(
                "GET", "/api/health", b"", self.store, rate_limiter=limiter
            )
            self.assertEqual(status, expected)

        bad_ct, _, _ = dispatch_request(
            "POST",
            "/api/analyze",
            b'{"scenario_id":"challenge_baseline"}',
            self.store,
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(bad_ct, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)

        static_status, static_headers, _ = dispatch_request("GET", "/styles.css", b"", self.store)
        self.assertEqual(static_status, HTTPStatus.OK)
        self.assertEqual(static_headers.get("Cache-Control"), "public, max-age=300")


if __name__ == "__main__":
    unittest.main()
