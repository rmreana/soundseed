"""F-026: the lifespan refuses to serve when uvicorn is configured to bind a non-loopback address."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.config import StartupError
from app.main import create_app
from app.security import bind_check
from app.security.bind_check import bind_problems, check_server_bind
from fastapi.testclient import TestClient

from .conftest import make_engines, make_settings

REPO = Path(__file__).resolve().parents[4]


def cfg(host="127.0.0.1", fd=None, uds=None):
    return SimpleNamespace(host=host, fd=fd, uds=uds)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost", "LOCALHOST"])
def test_loopback_binds_accepted(host):
    assert bind_problems([cfg(host)]) == []
    check_server_bind(app_env="development", configs=[cfg(host)])


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "10.0.0.2", "example.com", "", None,
                                  "::ffff:192.168.1.10", "fe80::1"])
def test_non_loopback_binds_refused(host):
    with pytest.raises(StartupError):
        check_server_bind(app_env="development", configs=[cfg(host)])


def test_fd_refused_and_uds_accepted():
    with pytest.raises(StartupError):
        check_server_bind(app_env="development", configs=[cfg(fd=3)])
    check_server_bind(app_env="development", configs=[cfg(host="0.0.0.0", uds="/tmp/x.sock")])


def test_any_bad_config_refuses():
    with pytest.raises(StartupError):
        check_server_bind(app_env="development", configs=[cfg("127.0.0.1"), cfg("0.0.0.0")])


def test_no_server_config_is_allowed(caplog):
    check_server_bind(app_env="development", configs=[])  # unknown server: EdgeGuard remains the control
    assert "bind address unknown" in caplog.text


def test_lifespan_refuses_before_jobs_start(tmp_path, monkeypatch):
    monkeypatch.setattr(bind_check, "_uvicorn_configs", lambda: [cfg("0.0.0.0")])
    app = create_app(make_settings(tmp_path), make_engines())
    with pytest.raises(StartupError), TestClient(app):
        pass
    assert app.state.rt.jobs._thread is None  # the job dispatcher never started


def test_lifespan_allows_loopback(tmp_path, monkeypatch):
    monkeypatch.setattr(bind_check, "_uvicorn_configs", lambda: [cfg("127.0.0.1")])
    with TestClient(create_app(make_settings(tmp_path), make_engines())) as c:
        assert c.get("/api/v1/health").status_code == 200


def _env(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    env.update(APP_ENV="development", DEMO_MODE="true", DATABASE_URL=f"sqlite:///{tmp_path}/j.db",
               STORAGE_PATH=str(tmp_path / "s"), PYTHONPATH=f"{REPO}/apps/api:{REPO}/packages/contracts")
    return env


def _run_uvicorn(tmp_path, host: str) -> tuple[int | None, str]:
    """Start real `uvicorn app.main:app` on an ephemeral port; return (exit code or None if still running, log)."""
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", host, "--port", "0"],
                         cwd=REPO, env=_env(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.monotonic() + 60
    try:
        while time.monotonic() < deadline and p.poll() is None:
            time.sleep(0.2)
            if host.startswith("127.") and tmp_path.joinpath("j.db").exists():
                time.sleep(3)  # give uvicorn time to log startup
                break
        rc = p.poll()
    finally:
        if p.poll() is None:
            p.terminate()
        out, _ = p.communicate(timeout=30)
    return rc, out


def test_real_uvicorn_non_loopback_exits_without_binding(tmp_path):
    rc, out = _run_uvicorn(tmp_path, "0.0.0.0")
    assert rc is not None and rc != 0, out
    assert "refusing to start" in out
    assert "Uvicorn running on" not in out


def test_real_uvicorn_loopback_starts(tmp_path):
    rc, out = _run_uvicorn(tmp_path, "127.0.0.1")
    assert rc is None, out
    assert "Application startup complete" in out
