"""Startup bind check (F-026): refuse to serve when the ASGI server is about to bind a non-loopback address.

`python -m app` (the supported launcher) binds the validated APP_HOST. A direct `uvicorn app.main:app
--host 0.0.0.0` (or `uvicorn.run(app, host=...)`) bypasses that validation. uvicorn runs the ASGI lifespan
startup BEFORE it creates its listening sockets (uvicorn 0.56 `Server.startup`), so the socket cannot be
inspected yet; instead we read the bind target from the live `uvicorn.Config` object(s) of this process and
fail the lifespan startup, which makes uvicorn exit without binding.

Limits (documented, the per-request EdgeGuard stays the primary control):
- servers other than uvicorn, and `--lifespan off`, are not covered (a warning is logged when no server
  config can be found outside tests);
- with `--workers N`/`--reload` the supervisor binds the socket before the worker runs this check; the worker
  then refuses to start, so the port accepts connections but nothing serves them.
"""
from __future__ import annotations

import gc
import ipaddress
import logging

from app.config import StartupError

log = logging.getLogger("soundseed.app")


def _host_is_loopback(host: object) -> bool:
    if not isinstance(host, str) or not host:
        return False
    name = host.strip().strip("[]").split("%")[0].lower()
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False  # any other hostname could resolve anywhere: refuse


def _uvicorn_configs() -> list[object]:
    try:
        from uvicorn.config import Config
    except ImportError:  # pragma: no cover - uvicorn is a dependency
        return []
    # type() (not isinstance) so dead weakref proxies in the heap never raise ReferenceError
    return [o for o in gc.get_objects() if issubclass(type(o), Config)]


def bind_problems(configs: list[object]) -> list[str]:
    """Return human-readable reasons why any of these server configs would bind a non-loopback address."""
    problems: list[str] = []
    for cfg in configs:
        if getattr(cfg, "uds", None):
            continue  # unix domain socket: not reachable over the network
        if getattr(cfg, "fd", None) is not None:
            problems.append("serving from an inherited file descriptor (bind address unknown)")
        elif not _host_is_loopback(getattr(cfg, "host", None)):
            problems.append("bind host is not a loopback address")
    return problems


def check_server_bind(*, app_env: str, configs: list[object] | None = None) -> None:
    """Raise StartupError if the ASGI server is configured to bind a non-loopback address."""
    configs = _uvicorn_configs() if configs is None else configs
    if not configs:
        if app_env != "test":
            log.warning("server bind address unknown; non-loopback requests are still rejected by EdgeGuard")
        return
    problems = bind_problems(configs)
    if problems:
        raise StartupError("refusing to serve: " + "; ".join(sorted(set(problems)))
                           + " (start the API with `python -m app` / scripts/dev-api.sh)")
