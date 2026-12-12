"""Shared test setup: make `app` and `soundseed_contracts` importable and forbid outbound network."""
from __future__ import annotations

import socket
import sys
from pathlib import Path

import pytest

_API = Path(__file__).resolve().parents[1]
for p in (_API, _API.parents[1] / "packages" / "contracts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture(autouse=True)
def _no_external_network(monkeypatch):
    """Tests must never reach the network: only loopback / unix sockets may connect."""
    real_connect = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else None
        if host is not None and host not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"network access blocked in tests: {host}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)
