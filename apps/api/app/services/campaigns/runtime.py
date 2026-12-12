"""Shared runtime container handed to routes and job handlers."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.services.engines import Engines
from app.services.storage import LocalStorage
from app.workers import JobManager


@dataclass
class Runtime:
    settings: Settings
    sf: sessionmaker
    storage: LocalStorage
    engines: Engines
    owner_id: str
    jobs: JobManager | None = None
