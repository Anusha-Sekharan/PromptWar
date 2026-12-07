"""Vercel Python serverless entrypoint delegating to MedPulse AI."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from medpulse.api.auth import resolve_operator_registry, resolve_signing_secret  # noqa: E402
from medpulse.api.server import NetworkStateStore, create_handler_class  # noqa: E402

_STATE_FILE = Path(
    os.environ.get("MEDPULSE_STATE_FILE", "").strip()
    or str(Path(tempfile.gettempdir()) / "medpulse_state.json")
)
_REGISTRY, _ = resolve_operator_registry()
_STORE = NetworkStateStore(
    state_file=_STATE_FILE,
    signing_secret=resolve_signing_secret(),
    operator_registry=_REGISTRY,
)
_BaseHandler = create_handler_class(_STORE)


class handler(_BaseHandler):  # type: ignore[valid-type, misc]  # noqa: N801
    """Vercel Python BaseHTTPRequestHandler entrypoint."""
