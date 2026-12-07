"""Integration, authorization, lifecycle, concurrency, and security tests."""

from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import hmac
import io
import json
import secrets
import tempfile
import time
import unittest
from http import HTTPStatus
from pathlib import Path

from medpulse.api.auth import (
    OperatorRecord,
    OperatorRegistry,
    OperatorRole,
    TokenReplayGuard,
    build_ephemeral_dev_registry,
    hash_operator_password,
    issue_session_token,
    resolve_operator_registry,
    resolve_signing_secret,
    verify_operator_password,
    verify_session_token,
)
from medpulse.api.security import MAX_REQUEST_BODY_BYTES, SlidingWindowRateLimiter
from medpulse.api.server import NetworkStateStore, create_handler_class, dispatch_request
from medpulse.data import build_challenge_baseline
from medpulse.domain import ProposalStatus


class ApiSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.tmp_dir.name) / "state.json"
        self.test_credentials = {
            "viewer-1": (OperatorRole.VIEWER, secrets.token_urlsafe(14)),
            "auditor-1": (OperatorRole.AUDITOR, secrets.token_urlsafe(14)),
            "pharm-1": (OperatorRole.PHARMACIST, secrets.token_urlsafe(14)),
            "logistics-1": (OperatorRole.LOGISTICS_COORDINATOR, secrets.token_urlsafe(14)),
            "compliance-1": (OperatorRole.COMPLIANCE_OFFICER, secrets.token_urlsafe(14)),
            "director-1": (OperatorRole.SUPPLY_DIRECTOR, secrets.token_urlsafe(14)),
        }
        self.disabled_secret = secrets.token_urlsafe(14)
        records = [
            OperatorRecord(
                operator_id=op_id,
                role=role,
                credential_hash=hash_operator_password(cred, iterations=100_000),
            )
            for op_id, (role, cred) in self.test_credentials.items()
        ]
        records.append(
            OperatorRecord(
                operator_id="disabled-1",
                role=OperatorRole.PHARMACIST,
                credential_hash=hash_operator_password(self.disabled_secret, iterations=100_000),
                active=False,
            )
        )
        self.registry = OperatorRegistry(records)
        self.store = NetworkStateStore(state_file=self.state_file, operator_registry=self.registry)
        self.viewer_token = issue_session_token(
            "viewer-1", OperatorRole.VIEWER, self.store.signing_secret
        )
        self.auditor_token = issue_session_token(
            "auditor-1", OperatorRole.AUDITOR, self.store.signing_secret
        )
        self.pharmacist_token = issue_session_token(
            "pharm-1", OperatorRole.PHARMACIST, self.store.signing_secret
        )
        self.logistics_token = issue_session_token(
            "logistics-1", OperatorRole.LOGISTICS_COORDINATOR, self.store.signing_secret
        )
        self.compliance_token = issue_session_token(
            "compliance-1", OperatorRole.COMPLIANCE_OFFICER, self.store.signing_secret
        )
        self.director_token = issue_session_token(
            "director-1", OperatorRole.SUPPLY_DIRECTOR, self.store.signing_secret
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

    def _auth_headers(self, token: str, **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", **extra}

    def test_health_and_security_headers(self) -> None:
        status, headers, body = self._call("GET", "/api/health")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(json.loads(body)["status"], "ok")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("Cross-Origin-Resource-Policy"), "same-origin")
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
        self.assertTrue(headers.get("X-Request-Id", "").startswith("req-"))

    def test_session_rejects_client_role_assignment_and_bad_credentials(self) -> None:
        _, viewer_pw = self.test_credentials["viewer-1"]

        # Client attempts to self-assign role -> 403 Forbidden
        role_override, _, _ = self._call(
            "POST",
            "/api/auth/session",
            {"operator_id": "viewer-1", "password": viewer_pw, "role": "supply_director"},
        )
        self.assertEqual(role_override, HTTPStatus.FORBIDDEN)

        # Anonymous caller attempts role escalation without credentials -> 403 Forbidden
        anon_esc, _, _ = self._call(
            "POST",
            "/api/auth/session",
            {"operator_id": "attacker", "role": "supply_director"},
        )
        self.assertEqual(anon_esc, HTTPStatus.FORBIDDEN)

        # Missing/wrong password and unknown user -> 401 Unauthorized
        missing_pw, _, _ = self._call("POST", "/api/auth/session", {"operator_id": "pharm-1"})
        self.assertEqual(missing_pw, HTTPStatus.UNAUTHORIZED)

        bad_pw, _, _ = self._call(
            "POST",
            "/api/auth/session",
            {"operator_id": "pharm-1", "password": "wrong-password-value"},
        )
        self.assertEqual(bad_pw, HTTPStatus.UNAUTHORIZED)

        unknown_op, _, _ = self._call(
            "POST",
            "/api/auth/session",
            {"operator_id": "nobody", "password": "wrong-password-value"},
        )
        self.assertEqual(unknown_op, HTTPStatus.UNAUTHORIZED)

        # Disabled account -> 403 Forbidden
        disabled_res, _, _ = self._call(
            "POST",
            "/api/auth/session",
            {"operator_id": "disabled-1", "password": self.disabled_secret},
        )
        self.assertEqual(disabled_res, HTTPStatus.FORBIDDEN)

        # Valid login assigns role strictly from server record
        ok_status, _, ok_body = self._call(
            "POST",
            "/api/auth/session",
            {"operator_id": "viewer-1", "password": viewer_pw},
        )
        self.assertEqual(ok_status, HTTPStatus.OK)
        session = json.loads(ok_body)
        self.assertEqual(session["role"], "viewer")
        self.assertEqual(session["permissions"], [])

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

        # 401 on audit without token
        audit_unauth, _, _ = self._call("GET", "/api/proposals/audit")
        self.assertEqual(audit_unauth, HTTPStatus.UNAUTHORIZED)

        # 403 when viewer role attempts state mutation or audit log access
        forbidden_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(self.viewer_token),
        )
        self.assertEqual(forbidden_status, HTTPStatus.FORBIDDEN)

        forbidden_audit, _, _ = self._call(
            "GET", "/api/proposals/audit", headers=self._auth_headers(self.viewer_token)
        )
        self.assertEqual(forbidden_audit, HTTPStatus.FORBIDDEN)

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

    def test_least_privilege_separation_of_duties(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        pid0 = report["transfer_proposals"][0]["proposal_id"]
        pid1 = report["transfer_proposals"][1]["proposal_id"]
        skey = report["scenario_key"]

        # Pharmacist can approve, but cannot execute, reject, reset, or read audit
        self.assertEqual(
            self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid0, "status": "approved"},
                headers=self._auth_headers(self.pharmacist_token),
            )[0],
            HTTPStatus.OK,
        )
        for forbidden_action in ("executed", "rejected"):
            self.assertEqual(
                self._call(
                    "POST",
                    "/api/proposals/action",
                    {"scenario_key": skey, "proposal_id": pid0, "status": forbidden_action},
                    headers=self._auth_headers(self.pharmacist_token),
                )[0],
                HTTPStatus.FORBIDDEN,
            )
        self.assertEqual(
            self._call(
                "POST",
                "/api/proposals/reset",
                {},
                headers=self._auth_headers(self.pharmacist_token),
            )[0],
            HTTPStatus.FORBIDDEN,
        )
        self.assertEqual(
            self._call(
                "GET", "/api/proposals/audit", headers=self._auth_headers(self.pharmacist_token)
            )[0],
            HTTPStatus.FORBIDDEN,
        )

        # Logistics coordinator can execute, but cannot approve, reject, reset, or read audit
        self.assertEqual(
            self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid1, "status": "approved"},
                headers=self._auth_headers(self.logistics_token),
            )[0],
            HTTPStatus.FORBIDDEN,
        )
        self.assertEqual(
            self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid0, "status": "executed"},
                headers=self._auth_headers(self.logistics_token),
            )[0],
            HTTPStatus.OK,
        )
        self.assertEqual(
            self._call(
                "GET", "/api/proposals/audit", headers=self._auth_headers(self.logistics_token)
            )[0],
            HTTPStatus.FORBIDDEN,
        )

        # Compliance officer can reject, but cannot approve, execute, or reset
        self.assertEqual(
            self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid1, "status": "approved"},
                headers=self._auth_headers(self.compliance_token),
            )[0],
            HTTPStatus.FORBIDDEN,
        )
        self.assertEqual(
            self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid1, "status": "rejected"},
                headers=self._auth_headers(self.compliance_token),
            )[0],
            HTTPStatus.OK,
        )

        # Auditor can read audit log, cannot mutate or reset
        self.assertEqual(
            self._call(
                "GET", "/api/proposals/audit", headers=self._auth_headers(self.auditor_token)
            )[0],
            HTTPStatus.OK,
        )
        self.assertEqual(
            self._call(
                "POST", "/api/proposals/reset", {}, headers=self._auth_headers(self.auditor_token)
            )[0],
            HTTPStatus.FORBIDDEN,
        )

        # Supply director can reset
        self.assertEqual(
            self._call(
                "POST", "/api/proposals/reset", {}, headers=self._auth_headers(self.director_token)
            )[0],
            HTTPStatus.OK,
        )

    def test_token_tampering_expiry_revocation_and_replay_protection(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        pid = report["transfer_proposals"][0]["proposal_id"]
        skey = report["scenario_key"]

        # Tampered token signature -> 401
        payload_b64, sig_b64 = self.pharmacist_token.split(".")
        tampered_sig = ("A" if sig_b64[0] != "A" else "B") + sig_b64[1:]
        tampered_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(f"{payload_b64}.{tampered_sig}"),
        )
        self.assertEqual(tampered_status, HTTPStatus.UNAUTHORIZED)

        # Expired token -> 401
        short_token = issue_session_token(
            "pharm-1", OperatorRole.PHARMACIST, self.store.signing_secret, ttl_seconds=1
        )
        with self.assertRaises(PermissionError):
            verify_session_token(short_token, self.store.signing_secret, now=int(time.time()) + 5)
        expired_payload = json.dumps(
            {
                "sub": "pharm-1",
                "role": "pharmacist",
                "iat": int(time.time()) - 120,
                "exp": int(time.time()) - 10,
                "jti": secrets.token_hex(8),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        exp_b64 = base64.urlsafe_b64encode(expired_payload).decode("ascii").rstrip("=")
        raw_sig = hmac.new(
            self.store.signing_secret, exp_b64.encode("ascii"), hashlib.sha256
        ).digest()
        exp_sig = base64.urlsafe_b64encode(raw_sig).decode("ascii").rstrip("=")
        expired_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(f"{exp_b64}.{exp_sig}"),
        )
        self.assertEqual(expired_status, HTTPStatus.UNAUTHORIZED)

        # Nonce replay protection -> first succeeds, replay returns 409 Conflict
        nonce = f"nonce-{secrets.token_hex(8)}"
        first_ok, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(self.pharmacist_token, **{"X-Request-Nonce": nonce}),
        )
        self.assertEqual(first_ok, HTTPStatus.OK)
        replay_status, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(self.pharmacist_token, **{"X-Request-Nonce": nonce}),
        )
        self.assertEqual(replay_status, HTTPStatus.CONFLICT)

        # Token revocation on logout prevents token reuse
        logout_status, _, _ = self._call(
            "POST", "/api/auth/logout", {}, headers=self._auth_headers(self.pharmacist_token)
        )
        self.assertEqual(logout_status, HTTPStatus.OK)
        reused_after_logout, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
            headers=self._auth_headers(self.pharmacist_token),
        )
        self.assertEqual(reused_after_logout, HTTPStatus.UNAUTHORIZED)

    def test_lifecycle_fsm_persistence_and_audit_trail(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        pid0 = report["transfer_proposals"][0]["proposal_id"]
        pid1 = report["transfer_proposals"][1]["proposal_id"]
        skey = report["scenario_key"]

        # Unknown proposal -> 404
        not_found, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": "NOPE-999", "status": "approved"},
            headers=self._auth_headers(self.pharmacist_token),
        )
        self.assertEqual(not_found, HTTPStatus.NOT_FOUND)

        # Invalid pending -> executed jump -> 409 Conflict
        invalid_jump, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid1, "status": "executed"},
            headers=self._auth_headers(self.logistics_token),
        )
        self.assertEqual(invalid_jump, HTTPStatus.CONFLICT)

        # Valid pending -> approved -> executed across separated duties
        ok_app, _, app_body = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid0, "status": "approved"},
            headers=self._auth_headers(self.pharmacist_token, **{"X-Request-Id": "req-app-1"}),
        )
        self.assertEqual(ok_app, HTTPStatus.OK)
        self.assertEqual(json.loads(app_body)["request_id"], "req-app-1")

        ok_exec, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid0, "status": "executed"},
            headers=self._auth_headers(self.logistics_token, **{"X-Request-Id": "req-exec-1"}),
        )
        self.assertEqual(ok_exec, HTTPStatus.OK)

        # Duplicate execution and terminal executed -> rejected must fail with 409
        dup_exec, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid0, "status": "executed"},
            headers=self._auth_headers(self.logistics_token),
        )
        self.assertEqual(dup_exec, HTTPStatus.CONFLICT)

        term_err, _, _ = self._call(
            "POST",
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid0, "status": "rejected"},
            headers=self._auth_headers(self.compliance_token),
        )
        self.assertEqual(term_err, HTTPStatus.CONFLICT)

        # Verify persistent store survives simulated server restart
        reloaded = NetworkStateStore(
            state_file=self.state_file,
            signing_secret=self.store.signing_secret,
            operator_registry=self.registry,
        )
        self.assertEqual(reloaded.get_statuses_for_scenario(skey)[pid0], ProposalStatus.EXECUTED)
        audit_status, _, audit_body = dispatch_request(
            "GET",
            "/api/proposals/audit",
            b"",
            reloaded,
            headers=self._auth_headers(self.auditor_token),
        )
        self.assertEqual(audit_status, HTTPStatus.OK)
        audit_entries = json.loads(audit_body)["audit_log"]
        self.assertEqual(len(audit_entries), 2)
        self.assertEqual(audit_entries[0]["request_id"], "req-app-1")
        self.assertEqual(audit_entries[1]["request_id"], "req-exec-1")
        self.assertEqual(audit_entries[-1]["to_status"], "executed")
        self.assertIn("T", audit_entries[-1]["timestamp"])

    def test_production_secret_and_operator_provisioning_rules(self) -> None:
        with self.assertRaises(ValueError):
            resolve_signing_secret({"MEDPULSE_ENV": "production"})

        for weak in ("short-secret", "changeme" * 5, "a" * 40):
            with self.assertRaises(ValueError):
                resolve_signing_secret({"MEDPULSE_ENV": "production", "MEDPULSE_API_SECRET": weak})
            with self.assertRaises(ValueError):
                resolve_signing_secret({"MEDPULSE_ENV": "development", "MEDPULSE_API_SECRET": weak})

        strong_secret = secrets.token_urlsafe(32)
        derived = resolve_signing_secret(
            {"MEDPULSE_ENV": "production", "MEDPULSE_API_SECRET": strong_secret}
        )
        self.assertEqual(len(derived), 32)

        with self.assertRaises(ValueError):
            resolve_operator_registry({"MEDPULSE_ENV": "production"})

        ops_json = json.dumps(
            [
                {
                    "operator_id": "prod-director",
                    "role": "supply_director",
                    "password_hash": hash_operator_password(
                        secrets.token_urlsafe(12), iterations=100_000
                    ),
                }
            ]
        )
        prod_registry, dev_creds = resolve_operator_registry(
            {"MEDPULSE_ENV": "production", "MEDPULSE_OPERATORS_JSON": ops_json}
        )
        self.assertEqual(dev_creds, {})
        self.assertEqual(prod_registry.list_operator_ids(), ("prod-director",))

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

    def test_concurrent_requests_and_duplicate_execution_prevention(self) -> None:
        _, _, body = self._call("GET", "/api/analyze?scenario=challenge_baseline")
        report = json.loads(body)
        proposals = report["transfer_proposals"]
        skey = report["scenario_key"]
        pharm_auth = self._auth_headers(self.pharmacist_token)
        exec_auth = self._auth_headers(self.logistics_token)

        def approve_one(pid: str) -> HTTPStatus:
            st, _, _ = self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": pid, "status": "approved"},
                headers=pharm_auth,
            )
            return st

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(approve_one, [p["proposal_id"] for p in proposals]))
        self.assertTrue(all(st == HTTPStatus.OK for st in results))

        # Race 10 threads to execute the same approved proposal -> only 1 succeeds
        target_pid = proposals[0]["proposal_id"]

        def race_execute(_idx: int) -> HTTPStatus:
            st, _, _ = self._call(
                "POST",
                "/api/proposals/action",
                {"scenario_key": skey, "proposal_id": target_pid, "status": "executed"},
                headers=exec_auth,
            )
            return st

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            exec_results = list(pool.map(race_execute, range(10)))
        self.assertEqual(exec_results.count(HTTPStatus.OK), 1)
        self.assertEqual(exec_results.count(HTTPStatus.CONFLICT), 9)

        audit_entries = self.store.get_audit_log()
        exec_audits = [
            e
            for e in audit_entries
            if e["proposal_id"] == target_pid and e["to_status"] == "executed"
        ]
        self.assertEqual(len(exec_audits), 1)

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

    def test_request_handler_setup_sets_timeout_and_serves_health(self) -> None:
        timeouts: list[float | None] = []
        raw_response = io.BytesIO()

        class FakeSocket:
            def settimeout(self, value: float | None) -> None:
                timeouts.append(value)

            def sendall(self, data: bytes) -> None:
                raw_response.write(data)

            def makefile(self, mode: str, *_args: object) -> io.BytesIO:
                return io.BytesIO(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")

        handler_cls = create_handler_class(self.store)
        handler_cls(FakeSocket(), ("127.0.0.1", 12345), None)  # type: ignore[arg-type]
        self.assertEqual(timeouts, [10.0])
        self.assertIn(b"200 OK", raw_response.getvalue())
        self.assertIn(b'"status": "ok"', raw_response.getvalue())

    def test_auth_helpers_replay_guard_eviction_and_error_routes(self) -> None:
        # Ephemeral dev registry + file provisioning
        dev_reg, dev_creds = build_ephemeral_dev_registry()
        self.assertIn("pharm-1", dev_creds)
        rec = dev_reg.authenticate("pharm-1", dev_creds["pharm-1"][1])
        self.assertEqual(rec.role, OperatorRole.PHARMACIST)

        ops_file = Path(self.tmp_dir.name) / "ops.json"
        ops_file.write_text(
            json.dumps(
                {
                    "operators": [
                        {
                            "operator_id": "file-auditor",
                            "role": "auditor",
                            "password_hash": hash_operator_password(
                                secrets.token_urlsafe(12), iterations=100_000
                            ),
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        file_reg, _ = resolve_operator_registry({"MEDPULSE_OPERATORS_FILE": str(ops_file)})
        self.assertEqual(file_reg.list_operator_ids(), ("file-auditor",))
        with self.assertRaises(ValueError):
            resolve_operator_registry({"MEDPULSE_OPERATORS_FILE": str(ops_file) + ".missing"})
        with self.assertRaises(ValueError):
            hash_operator_password("short")
        with self.assertRaises(ValueError):
            OperatorRegistry.from_json("[]")
        self.assertFalse(verify_operator_password("pw", "invalid$format"))

        # TokenReplayGuard pruning and eviction
        guard = TokenReplayGuard(max_entries=2)
        guard.revoke_token("jti-1", int(time.time()) + 60)
        guard.revoke_token("jti-2", int(time.time()) + 60)
        guard.revoke_token("jti-3", int(time.time()) + 60)
        self.assertFalse(guard.is_token_revoked("jti-1"))
        self.assertTrue(guard.is_token_revoked("jti-3"))
        guard.consume_nonce("scope", "n1")
        guard.consume_nonce("scope", "n2")
        guard.consume_nonce("scope", "n3")
        with self.assertRaises(ValueError):
            guard.consume_nonce("scope", "")

        # Token malformed / future iat
        with self.assertRaises(PermissionError):
            verify_session_token("badtoken", self.store.signing_secret)
        future_payload = json.dumps(
            {
                "sub": "pharm-1",
                "role": "pharmacist",
                "iat": int(time.time()) + 120,
                "exp": int(time.time()) + 300,
                "jti": "j1",
            },
            separators=(",", ":"),
        ).encode("utf-8")
        f_b64 = base64.urlsafe_b64encode(future_payload).decode("ascii").rstrip("=")
        f_sig = (
            base64.urlsafe_b64encode(
                hmac.new(self.store.signing_secret, f_b64.encode("ascii"), hashlib.sha256).digest()
            )
            .decode("ascii")
            .rstrip("=")
        )
        with self.assertRaises(PermissionError):
            verify_session_token(f"{f_b64}.{f_sig}", self.store.signing_secret)

        # HTTP method/route error branches
        self.assertEqual(self._call("DELETE", "/api/health")[0], HTTPStatus.METHOD_NOT_ALLOWED)
        self.assertEqual(self._call("GET", "/api/scenarios")[0], HTTPStatus.OK)
        self.assertEqual(
            self._call("GET", "/api/analyze?scenario=missing")[0], HTTPStatus.NOT_FOUND
        )
        self.assertEqual(self._call("POST", "/api/unknown", {})[0], HTTPStatus.NOT_FOUND)
        self.assertEqual(
            self._call("POST", "/api/analyze", {"scenario_id": 123})[0], HTTPStatus.BAD_REQUEST
        )
        self.assertEqual(
            self._call(
                "POST",
                "/api/analyze",
                {"scenario_id": "challenge_baseline", "include_llm_briefing": "yes"},
            )[0],
            HTTPStatus.BAD_REQUEST,
        )
        self.assertEqual(
            self._call("POST", "/api/analyze", {"scenario_id": "missing"})[0],
            HTTPStatus.BAD_REQUEST,
        )

        # Handler do_POST rejects missing/zero Content-Length
        raw_post_resp = io.BytesIO()

        class BadPostSocket:
            def settimeout(self, _v: float | None) -> None:
                return

            def sendall(self, data: bytes) -> None:
                raw_post_resp.write(data)

            def makefile(self, _mode: str, *_args: object) -> io.BytesIO:
                return io.BytesIO(
                    b"POST /api/analyze HTTP/1.0\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n"
                )

        handler_cls = create_handler_class(self.store)
        handler_cls(BadPostSocket(), ("127.0.0.1", 12346), None)  # type: ignore[arg-type]
        self.assertIn(b"400 Bad Request", raw_post_resp.getvalue())


if __name__ == "__main__":
    unittest.main()
