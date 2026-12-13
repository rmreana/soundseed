"""App factory: `create_app(settings=None, engines=None)`.

Startup fails closed (see config.validate_startup). Run with `python -m app` (or scripts/dev-api.sh),
which binds APP_HOST with proxy headers disabled. `app.main:app` is created lazily on first access so
importing this module (e.g. in tests) never loads the real engines.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import campaigns, creative, jobs, suite, system
from app.api.errors import install_error_handlers
from app.config import (
    APP_VERSION,
    Settings,
    StartupError,
    build_engine_settings,
    normalized_origins,
    validate_startup,
)
from app.models import init_db, make_engine, make_session_factory
from app.repositories import ensure_local_owner
from app.security.bind_check import check_server_bind
from app.security.middleware import EdgeGuard, MutationGuard
from app.services.campaigns.pipeline import PipelineHandlers, on_job_failed
from app.services.campaigns.runtime import Runtime
from app.services.campaigns.status import recompute
from app.services.engines import Engines, load_engines
from app.services.storage import LocalStorage
from app.utils.logging import setup_logging
from app.workers import JobManager, set_known_secrets

log = logging.getLogger("soundseed.app")

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None, engines: Engines | None = None) -> FastAPI:
    settings = settings or Settings()
    validate_startup(settings)
    secrets = settings.secret_values()
    setup_logging(settings.log_level, secrets)
    set_known_secrets(secrets)
    os.umask(0o077)  # F-013: data/ dirs 0700, files 0600

    db_engine = make_engine(settings.sqlite_path)
    init_db(db_engine)
    sf = make_session_factory(db_engine)
    storage = LocalStorage(settings.storage_root)
    if engines is None:
        engines = load_engines(build_engine_settings(settings))
    with sf() as db:
        owner_id = ensure_local_owner(db)

    rt = Runtime(settings=settings, sf=sf, storage=storage, engines=engines, owner_id=owner_id)

    def on_campaign_change(campaign_id: str) -> None:
        with sf() as db:
            recompute(db, campaign_id)

    rt.jobs = JobManager(sf, settings, PipelineHandlers(rt).as_dict(), on_campaign_change=on_campaign_change,
                         on_job_failed=lambda job: on_job_failed(rt, job))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            check_server_bind(app_env=settings.app_env)  # F-026: before uvicorn binds, before any job runs
        except StartupError as exc:
            log.error("refusing to start: %s", exc)
            db_engine.dispose()
            raise
        rt.jobs.start()  # includes startup recovery of interrupted jobs
        log.info("api started", extra={"version": APP_VERSION, "demo_mode": settings.demo_mode})
        try:
            yield
        finally:
            rt.jobs.stop()
            db_engine.dispose()

    app = FastAPI(
        title="Soundseed API", version=APP_VERSION, debug=False, lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=None, redoc_url=None, swagger_ui_oauth2_redirect_url=None,  # F-022: no CDN-loaded docs UI
    )
    app.state.rt = rt
    install_error_handlers(app)
    for module in (system, campaigns, creative, jobs, suite):
        app.include_router(module.router, prefix=API_PREFIX)

    # add_middleware wraps: the LAST added is the OUTERMOST (F-012 order: Edge -> CORS -> MutationGuard)
    app.add_middleware(MutationGuard, settings=settings)
    app.add_middleware(
        CORSMiddleware, allow_origins=normalized_origins(settings), allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Soundseed-Client", "Idempotency-Key", "Range"],
        expose_headers=["Content-Disposition", "Content-Range", "Accept-Ranges", "Content-Length", "Retry-After",
                        "X-Request-ID"],
        max_age=600,
    )
    app.add_middleware(EdgeGuard, settings=settings)
    return app


_app: FastAPI | None = None


def __getattr__(name: str):  # PEP 562: `app.main:app` is built on first access only
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)
