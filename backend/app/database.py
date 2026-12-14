from collections.abc import Generator
import json
import sqlite3

from fastapi import Request
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def case_metadata_search(name, category, difficulty, tags, query):
    """Keep Unicode casefold/tag search semantics while paging inside SQLite."""
    tag_values = json.loads(tags) if tags else []
    text = " ".join(str(value or "") for value in (name, category, difficulty, tag_values))
    return int(query.casefold() in text.casefold())


def build_engine(database_url: str, *, sqlite_busy_timeout_ms: int = 30_000,
                 sqlite_query_only: bool = False, pool_size: int | None = None,
                 pool_timeout: float = 30) -> Engine:
    kwargs: dict = {}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": sqlite_busy_timeout_ms / 1000}
        if database_url.endswith(":memory:"):
            kwargs["poolclass"] = StaticPool
    if pool_size is not None:
        kwargs.update(pool_size=pool_size, max_overflow=0, pool_timeout=pool_timeout)
    engine = create_engine(database_url, **kwargs)
    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def configure_sqlite(dbapi_connection, _connection_record) -> None:
            dbapi_connection.create_function("waf_case_search", 5, case_metadata_search, deterministic=True)
            cursor = dbapi_connection.cursor()
            if sqlite_query_only:
                cursor.execute("PRAGMA query_only=ON")
            else:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={int(sqlite_busy_timeout_ms)}")
            cursor.close()
    return engine


def is_sqlite_lock_error(exc: OperationalError) -> bool:
    cause = exc.orig
    code = getattr(cause, "sqlite_errorcode", None)
    return (isinstance(cause, sqlite3.OperationalError) and isinstance(code, int)
            and (code & 0xff) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED})


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def get_db(request: Request) -> Generator[Session, None, None]:
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()
