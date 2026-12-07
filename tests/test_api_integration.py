"""End-to-end API integration tests across HTTP handler, auth, and persistence."""

from __future__ import annotations

import io
import json
import secrets
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path

from medpulse.api.auth import (
    OperatorRecord,
    OperatorRegistry,
    OperatorRole,
    hash_operator_password,
)
from medpulse.api.server import NetworkStateStore, create_handler_class


def _send_http_request(
    handler_cls: type,
    raw_http: bytes,
) -> tuple[int, dict[str, str], bytes]:
    raw_response = io.BytesIO()

    class FakeSocket:
        def settimeout(self, _value: float | None) -> None:
            return

        def sendall(self, data: bytes) -> None:
            raw_response.write(data)

        def makefile(self, _mode: str, *_args: object) -> io.BytesIO:
            return io.BytesIO(raw_http)

    handler_cls(FakeSocket(), ("127.0.0.1", 50000), None)
    raw = raw_response.getvalue()
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    status_code = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status_code, headers, body


def _post_http(
    handler_cls: type,
    path: str,
    payload: object,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, object]]:
    body_bytes = json.dumps(payload).encode("utf-8")
    req_headers = {
        "Host": "127.0.0.1:8000",
        "Content-Type": "application/json",
        "Content-Length": str(len(body_bytes)),
        **(headers or {}),
    }
    header_blob = "".join(f"{k}: {v}\r\n" for k, v in req_headers.items())
    raw_http = f"POST {path} HTTP/1.0\r\n{header_blob}\r\n".encode("ascii") + body_bytes
    status, resp_headers, resp_body = _send_http_request(handler_cls, raw_http)
    return status, resp_headers, json.loads(resp_body.decode("utf-8"))


def _get_http(
    handler_cls: type,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = {"Host": "127.0.0.1:8000", **(headers or {})}
    header_blob = "".join(f"{k}: {v}\r\n" for k, v in req_headers.items())
    raw_http = f"GET {path} HTTP/1.0\r\n{header_blob}\r\n".encode("ascii")
    return _send_http_request(handler_cls, raw_http)


class ApiIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.tmp_dir.name) / "integration_state.json"
        self.creds = {
            "pharm-1": (OperatorRole.PHARMACIST, secrets.token_urlsafe(12)),
            "logistics-1": (OperatorRole.LOGISTICS_COORDINATOR, secrets.token_urlsafe(12)),
            "compliance-1": (OperatorRole.COMPLIANCE_OFFICER, secrets.token_urlsafe(12)),
            "auditor-1": (OperatorRole.AUDITOR, secrets.token_urlsafe(12)),
            "director-1": (OperatorRole.SUPPLY_DIRECTOR, secrets.token_urlsafe(12)),
        }
        records = [
            OperatorRecord(
                operator_id=op_id,
                role=role,
                credential_hash=hash_operator_password(pw, iterations=100_000),
            )
            for op_id, (role, pw) in self.creds.items()
        ]
        self.store = NetworkStateStore(
            state_file=self.state_file, operator_registry=OperatorRegistry(records)
        )
        self.handler_cls = create_handler_class(self.store)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _login(self, operator_id: str) -> str:
        _, pw = self.creds[operator_id]
        st, _, data = _post_http(
            self.handler_cls,
            "/api/auth/session",
            {"operator_id": operator_id, "password": pw},
        )
        self.assertEqual(st, HTTPStatus.OK)
        return str(data["token"])

    def test_end_to_end_http_workflow_and_static_assets(self) -> None:
        for asset in ("/", "/api.js", "/render.js", "/app.js", "/styles.css"):
            st, hdrs, body = _get_http(self.handler_cls, asset)
            self.assertEqual(st, HTTPStatus.OK)
            self.assertEqual(hdrs.get("x-frame-options"), "DENY")
            self.assertGreater(len(body), 50)

        # Analyze scenario via HTTP POST
        st, _, report = _post_http(
            self.handler_cls,
            "/api/analyze",
            {"scenario_id": "challenge_baseline", "config": {"demand_multiplier": 1.2}},
        )
        self.assertEqual(st, HTTPStatus.OK)
        skey = str(report["scenario_key"])
        proposals = report["transfer_proposals"]
        assert isinstance(proposals, list)
        pid0 = str(proposals[0]["proposal_id"])
        pid1 = str(proposals[1]["proposal_id"])

        pharm_tok = self._login("pharm-1")
        logistics_tok = self._login("logistics-1")
        compliance_tok = self._login("compliance-1")
        auditor_tok = self._login("auditor-1")
        director_tok = self._login("director-1")

        # Approve -> Execute -> Reject second proposal
        st_app, _, app_res = _post_http(
            self.handler_cls,
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid0, "status": "approved"},
            headers={
                "Authorization": f"Bearer {pharm_tok}",
                "X-Request-Id": "int-req-1",
                "X-Request-Nonce": "int-nonce-1",
            },
        )
        self.assertEqual(st_app, HTTPStatus.OK)
        self.assertEqual(app_res["request_id"], "int-req-1")

        st_exec, _, _ = _post_http(
            self.handler_cls,
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid0, "status": "executed"},
            headers={
                "Authorization": f"Bearer {logistics_tok}",
                "X-Request-Id": "int-req-2",
                "X-Request-Nonce": "int-nonce-2",
            },
        )
        self.assertEqual(st_exec, HTTPStatus.OK)

        st_rej, _, _ = _post_http(
            self.handler_cls,
            "/api/proposals/action",
            {"scenario_key": skey, "proposal_id": pid1, "status": "rejected"},
            headers={
                "Authorization": f"Bearer {compliance_tok}",
                "X-Request-Id": "int-req-3",
                "X-Request-Nonce": "int-nonce-3",
            },
        )
        self.assertEqual(st_rej, HTTPStatus.OK)

        # Auditor inspects audit trail
        st_audit, _, audit_raw = _get_http(
            self.handler_cls,
            "/api/proposals/audit",
            headers={"Authorization": f"Bearer {auditor_tok}"},
        )
        self.assertEqual(st_audit, HTTPStatus.OK)
        audit_data = json.loads(audit_raw.decode("utf-8"))
        self.assertEqual(len(audit_data["audit_log"]), 3)
        self.assertEqual(
            [e["request_id"] for e in audit_data["audit_log"]],
            ["int-req-1", "int-req-2", "int-req-3"],
        )

        # Director resets proposals, then logs out and token is rejected
        st_rst, _, _ = _post_http(
            self.handler_cls,
            "/api/proposals/reset",
            {},
            headers={
                "Authorization": f"Bearer {director_tok}",
                "X-Request-Nonce": "int-nonce-4",
            },
        )
        self.assertEqual(st_rst, HTTPStatus.OK)

        st_out, _, _ = _post_http(
            self.handler_cls,
            "/api/auth/logout",
            {},
            headers={"Authorization": f"Bearer {director_tok}"},
        )
        self.assertEqual(st_out, HTTPStatus.OK)

        st_after, _, _ = _post_http(
            self.handler_cls,
            "/api/proposals/reset",
            {},
            headers={"Authorization": f"Bearer {director_tok}"},
        )
        self.assertEqual(st_after, HTTPStatus.UNAUTHORIZED)


if __name__ == "__main__":
    unittest.main()
