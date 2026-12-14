"""Route short reads and model slot writes away from analysis transactions."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import NamedTuple

from sqlalchemy import Engine

from ..database import build_engine


class WorkerDBRoute(NamedTuple):
    analysis: Engine
    checks: Engine | None
    slots: Engine | None


_worker_db_route: ContextVar[WorkerDBRoute | None] = ContextVar("worker_db_route", default=None)


def is_file_sqlite(engine: Engine) -> bool:
    database = engine.url.database
    return (engine.dialect.name == "sqlite" and bool(database) and database != ":memory:"
            and not database.startswith("file::memory:") and engine.url.query.get("mode") != "memory")


def build_worker_check_engine(engine: Engine) -> Engine | None:
    if not is_file_sqlite(engine):
        return None
    return build_engine(engine.url.render_as_string(hide_password=False), sqlite_query_only=True)


def build_worker_slot_engine(engine: Engine) -> Engine | None:
    if not is_file_sqlite(engine):
        return None
    return build_engine(engine.url.render_as_string(hide_password=False), sqlite_busy_timeout_ms=500,
                        pool_size=4, pool_timeout=1)


def _separate_sqlite_pool(engine: Engine, other: Engine) -> bool:
    return is_file_sqlite(engine) and engine.url == other.url and engine.pool is not other.pool


@contextmanager
def worker_db_check_scope(engine: Engine, check_engine: Engine | None, *, slot_engine: Engine | None = None):
    # Keep fresh checks on the same SQLite database, using another pool. An
    # in-memory database has no file that can be shared by distinct engines.
    if check_engine is not None and not _separate_sqlite_pool(engine, check_engine):
        raise ValueError("worker_check_engine_mismatch")
    if slot_engine is not None and (not _separate_sqlite_pool(engine, slot_engine)
                                    or (check_engine is not None and slot_engine.pool is check_engine.pool)):
        raise ValueError("worker_slot_engine_mismatch")
    token = _worker_db_route.set(WorkerDBRoute(engine, check_engine, slot_engine))
    try:
        yield
    finally:
        _worker_db_route.reset(token)


def worker_check_engine(engine: Engine) -> Engine:
    route = _worker_db_route.get()
    return (route.checks or engine) if route is not None and route.analysis is engine else engine


def worker_slot_engine(engine: Engine) -> Engine:
    route = _worker_db_route.get()
    return (route.slots or engine) if route is not None and route.analysis is engine else engine
