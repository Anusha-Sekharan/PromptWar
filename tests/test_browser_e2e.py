"""Real headless-Chrome DevTools (CDP) end-to-end browser tests."""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess  # noqa: S404
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

from medpulse.api.auth import (
    OperatorRecord,
    OperatorRegistry,
    OperatorRole,
    hash_operator_password,
    resolve_signing_secret,
)
from medpulse.api.server import create_server


def _find_chromium_binary() -> str | None:
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    candidates = (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
    )
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


class _MinimalCDPClient:
    """Zero-dependency RFC 6455 WebSocket client for localhost Chrome DevTools."""

    def __init__(self, host: str, port: int, path: str) -> None:
        self._sock = socket.create_connection((host, port), timeout=10.0)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self._sock.sendall(handshake)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed unexpectedly.")
            buf += chunk
        header_end = buf.index(b"\r\n\r\n") + 4
        if b"101 " not in buf[:header_end]:
            raise RuntimeError("WebSocket upgrade rejected by browser.")
        self._rx_buf = bytearray(buf[header_end:])
        self._msg_id = 0
        self.exceptions: list[str] = []
        self.console_errors: list[str] = []

    def close(self) -> None:
        self._sock.close()

    def _read_exact(self, n: int) -> bytes:
        while len(self._rx_buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket connection closed.")
            self._rx_buf.extend(chunk)
        out = bytes(self._rx_buf[:n])
        del self._rx_buf[:n]
        return out

    def _send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_frame(self) -> tuple[int, bytes]:
        while True:
            b1, b2 = self._read_exact(2)
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._read_exact(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._read_exact(8))
            if b2 & 0x80:
                mask = self._read_exact(4)
                raw = self._read_exact(length)
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(raw))
            else:
                payload = self._read_exact(length)
            if opcode == 0x9:  # ping -> pong
                self._send_pong(payload)
                continue
            return opcode, payload

    def _send_pong(self, payload: bytes) -> None:
        mask = os.urandom(4)
        header = bytearray([0x8A, 0x80 | len(payload)])
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._msg_id += 1
        target_id = self._msg_id
        self._send_text(json.dumps({"id": target_id, "method": method, "params": params or {}}))
        while True:
            opcode, payload = self._recv_frame()
            if opcode != 0x1:
                continue
            msg = json.loads(payload.decode("utf-8"))
            if msg.get("method") == "Runtime.exceptionThrown":
                desc = msg.get("params", {}).get("exceptionDetails", {}).get("text", "exception")
                self.exceptions.append(str(desc))
            elif msg.get("method") == "Runtime.consoleAPICalled":
                params_obj = msg.get("params", {})
                if params_obj.get("type") == "error":
                    args = params_obj.get("args", [])
                    self.console_errors.append(str(args))
            if msg.get("id") == target_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error for {method}: {msg['error']}")
                return dict(msg.get("result", {}))

    def eval_js(self, expr: str) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {"expression": expr, "awaitPromise": True, "returnByValue": True},
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")


def _wait_until(fn: Any, *, timeout: float = 8.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = fn()
        if val:
            return val
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for browser condition.")


class BrowserE2ETests(unittest.TestCase):
    def test_dashboard_auth_rbac_and_lifecycle_in_headless_browser(self) -> None:
        chrome_bin = _find_chromium_binary()
        if not chrome_bin:
            self.skipTest("Chromium/Chrome/Edge binary not available for browser E2E.")

        tmp_dir = tempfile.TemporaryDirectory()
        user_data_dir = Path(tmp_dir.name) / "chrome_profile"
        user_data_dir.mkdir(parents=True, exist_ok=True)
        state_file = Path(tmp_dir.name) / "e2e_state.json"

        creds = {
            "viewer-1": (OperatorRole.VIEWER, secrets.token_urlsafe(12)),
            "pharm-1": (OperatorRole.PHARMACIST, secrets.token_urlsafe(12)),
            "logistics-1": (OperatorRole.LOGISTICS_COORDINATOR, secrets.token_urlsafe(12)),
            "auditor-1": (OperatorRole.AUDITOR, secrets.token_urlsafe(12)),
            "director-1": (OperatorRole.SUPPLY_DIRECTOR, secrets.token_urlsafe(12)),
        }
        registry = OperatorRegistry(
            [
                OperatorRecord(
                    operator_id=op_id,
                    role=role,
                    credential_hash=hash_operator_password(pw, iterations=100_000),
                )
                for op_id, (role, pw) in creds.items()
            ]
        )
        signing_secret = resolve_signing_secret({"MEDPULSE_API_SECRET": secrets.token_urlsafe(32)})
        try:
            server = create_server(
                host="127.0.0.1",
                port=0,
                state_file=state_file,
                operator_registry=registry,
                signing_secret=signing_secret,
            )
        except PermissionError as exc:
            tmp_dir.cleanup()
            self.skipTest(f"Socket binding prohibited in sandbox: {exc}")
            return

        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        app_url = f"http://127.0.0.1:{server.server_address[1]}/"

        proc = subprocess.Popen(  # noqa: S603
            [
                chrome_bin,
                "--headless=new",
                "--remote-debugging-port=0",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                f"--user-data-dir={user_data_dir}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cdp: _MinimalCDPClient | None = None
        try:
            port_file = user_data_dir / "DevToolsActivePort"
            _wait_until(
                lambda: port_file.is_file() and len(port_file.read_text().splitlines()) >= 1
            )
            cdp_port = int(port_file.read_text().splitlines()[0].strip())

            def _get_page_ws_path() -> str | None:
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", cdp_port, timeout=2)
                    conn.request("GET", "/json/list")
                    data = json.loads(conn.getresponse().read().decode("utf-8"))
                    conn.close()
                    for item in data:
                        if item.get("type") == "page":
                            ws_url = str(item["webSocketDebuggerUrl"])
                            return "/" + ws_url.split("/", 3)[3]
                except OSError:
                    return None
                return None

            ws_path = _wait_until(_get_page_ws_path)
            cdp = _MinimalCDPClient("127.0.0.1", cdp_port, ws_path)
            cdp.call("Runtime.enable")
            cdp.call("Page.enable")
            cdp.call("Page.navigate", {"url": app_url})

            _wait_until(
                lambda: cdp.eval_js("document.querySelectorAll('#transfers-tbody tr').length > 0")
            )
            cdp.eval_js("document.getElementById('tab-transfers').click()")

            # 1. Unauthenticated: all mutation buttons & reset are disabled, audit hidden
            unauth_state = cdp.eval_js(
                """(() => ({
                    resetDisabled: document.getElementById('reset-proposals-btn').disabled,
                    auditHidden: document.getElementById('audit-section').classList.contains(
                        'hidden'
                    ),
                    enabledActions: Array.from(
                        document.querySelectorAll('#transfers-tbody button')
                    ).filter(b => !b.disabled).length
                }))()"""
            )
            self.assertTrue(unauth_state["resetDisabled"])
            self.assertTrue(unauth_state["auditHidden"])
            self.assertEqual(unauth_state["enabledActions"], 0)

            def sign_in(op_id: str, pw: str) -> None:
                op_json = json.dumps(op_id)
                pw_json = json.dumps(pw)
                cdp.eval_js(
                    f"""(() => {{
                        document.getElementById('operator-id-input').value = {op_json};
                        document.getElementById('operator-password-input').value = {pw_json};
                        document.getElementById('login-btn').click();
                    }})()"""
                )

            def sign_out() -> None:
                cdp.eval_js("document.getElementById('logout-btn').click()")
                _wait_until(
                    lambda: cdp.eval_js(
                        "document.getElementById('session-bar').classList.contains('hidden')"
                    )
                )

            # 2. Wrong password shows error banner and stays signed out
            sign_in("pharm-1", "invalid-credential-value")
            _wait_until(
                lambda: cdp.eval_js(
                    "!document.getElementById('error-banner').classList.contains('hidden')"
                )
            )
            err_text = cdp.eval_js("document.getElementById('error-banner').textContent")
            self.assertIn("Invalid", err_text)

            # 3. Viewer sign-in keeps mutation buttons disabled & audit hidden
            sign_in("viewer-1", creds["viewer-1"][1])
            _wait_until(
                lambda: (
                    "viewer-1 (viewer)"
                    in (cdp.eval_js("document.getElementById('session-badge').textContent") or "")
                )
            )
            self.assertEqual(
                cdp.eval_js(
                    "Array.from(document.querySelectorAll('#transfers-tbody button'))"
                    ".filter(b => !b.disabled).length"
                ),
                0,
            )
            self.assertTrue(
                cdp.eval_js("document.getElementById('audit-section').classList.contains('hidden')")
            )
            sign_out()

            # 4. Pharmacist approves TRF-0001
            sign_in("pharm-1", creds["pharm-1"][1])
            _wait_until(
                lambda: (
                    "pharm-1 (pharmacist)"
                    in (cdp.eval_js("document.getElementById('session-badge').textContent") or "")
                )
            )
            self.assertTrue(cdp.eval_js("document.getElementById('reset-proposals-btn').disabled"))
            cdp.eval_js(
                "document.querySelector("
                "'button[aria-label=\"Approve transfer proposal TRF-0001\"]'"
                ").click()"
            )
            _wait_until(
                lambda: (
                    cdp.eval_js(
                        "document.querySelector('#transfers-tbody tr td:last-child .badge')"
                        ".textContent"
                    )
                    == "approved"
                )
            )
            sign_out()

            # 5. Logistics coordinator executes TRF-0001
            sign_in("logistics-1", creds["logistics-1"][1])
            _wait_until(
                lambda: (
                    "logistics-1 (logistics_coordinator)"
                    in (cdp.eval_js("document.getElementById('session-badge').textContent") or "")
                )
            )
            cdp.eval_js(
                "document.querySelector("
                "'button[aria-label=\"Execute transfer proposal TRF-0001\"]'"
                ").click()"
            )
            _wait_until(
                lambda: (
                    cdp.eval_js(
                        "document.querySelector('#transfers-tbody tr td:last-child .badge')"
                        ".textContent"
                    )
                    == "executed"
                )
            )
            sign_out()

            # 6. Auditor verifies audit log displays transitions & request IDs
            sign_in("auditor-1", creds["auditor-1"][1])
            _wait_until(
                lambda: cdp.eval_js(
                    "!document.getElementById('audit-section').classList.contains('hidden') && "
                    "document.querySelectorAll('#audit-tbody tr').length >= 2"
                )
            )
            audit_text = cdp.eval_js("document.getElementById('audit-tbody').textContent")
            self.assertIn("approved", audit_text)
            self.assertIn("executed", audit_text)
            sign_out()

            # 7. Supply director resets authorizations
            sign_in("director-1", creds["director-1"][1])
            _wait_until(
                lambda: not cdp.eval_js("document.getElementById('reset-proposals-btn').disabled")
            )
            cdp.eval_js("document.getElementById('reset-proposals-btn').click()")
            _wait_until(
                lambda: (
                    cdp.eval_js(
                        "document.querySelector('#transfers-tbody tr td:last-child .badge')"
                        ".textContent"
                    )
                    == "pending"
                )
            )
            sign_out()

            # 8. High contrast toggle & zero console/page errors
            cdp.eval_js("document.getElementById('contrast-toggle').click()")
            self.assertEqual(
                cdp.eval_js("document.documentElement.getAttribute('data-theme')"),
                "high-contrast",
            )
            cdp.eval_js("document.getElementById('contrast-toggle').click()")
            self.assertIsNone(cdp.eval_js("document.documentElement.getAttribute('data-theme')"))

            self.assertEqual(cdp.exceptions, [])
            self.assertEqual(cdp.console_errors, [])
        finally:
            if cdp is not None:
                cdp.close()
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=2)
            with contextlib.suppress(OSError):
                tmp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
