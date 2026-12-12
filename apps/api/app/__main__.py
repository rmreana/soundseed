"""Supported launcher (Gate A F-002): `python -m app` from apps/api with PYTHONPATH set.

Validates the configuration BEFORE binding, then binds exactly APP_HOST:APP_PORT with proxy headers
disabled, so `--host 0.0.0.0` style overrides are impossible through this entry point.
"""
from __future__ import annotations

import os
import sys


def main() -> int:
    os.umask(0o077)
    import uvicorn

    from app.config import Settings, StartupError, validate_startup

    settings = Settings()
    try:
        validate_startup(settings)
    except StartupError as exc:
        print(f"refusing to start: {exc}", file=sys.stderr)
        return 2
    from app.main import create_app

    try:
        application = create_app(settings)
    except StartupError as exc:
        print(f"refusing to start: {exc}", file=sys.stderr)
        return 2
    uvicorn.run(application, host=settings.app_host, port=settings.app_port, proxy_headers=False,
                forwarded_allow_ips=None, server_header=False, date_header=True, access_log=False,
                log_level=settings.log_level.lower())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
