"""DB-wide admission, not a GPU scheduler. Never store credentials or payloads."""
import asyncio
import hashlib
import ipaddress
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from datetime import timedelta
from itertools import islice
from threading import Lock
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from ..database import is_sqlite_lock_error
from ..models import Analysis, ConcurrencyConfiguration, EvidenceEmbeddingProfile, LLMCallSlot, VLLMProfile, utcnow
from .worker_db_checks import worker_check_engine, worker_slot_engine

MAX_ANALYSES_PER_PURPOSE = 512
MAX_SERVER_CALLS = 512
QUEUE_LIMIT_OBSERVATION = "queue_limit_observation"
_production_call = ContextVar("production_model_call", default=False)
logger = logging.getLogger("waf-worker")
_SLOT_TIMINGS = ("authorization", "capacity_read", "writer_connection", "write_lock", "reserve", "retry_wait",
                 "model_execution", "release")
_deferred_releases = WeakKeyDictionary()
_deferred_lock = Lock()


@contextmanager
def model_call_purpose(purpose):
    """Inherit trusted analysis purpose through nested async model calls."""
    token = _production_call.set(purpose == "production")
    try:
        yield
    finally:
        _production_call.reset(token)


def server_key(profile):
    """Aliases/models/path variations at one host:port share the same limit."""
    parsed = urlsplit(profile.base_url)
    host = parsed.hostname
    if not host or parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
        raise ValueError("invalid_llm_server")
    try:
        host = ipaddress.ip_address(host).compressed
    except ValueError:
        host = host.lower().rstrip(".")
    if ":" in host:
        host = f"[{host}]"
    return f"{host}:{parsed.port or (443 if parsed.scheme == 'https' else 80)}"


def lock_configuration(db):
    # SQLite is the currently supported shared queue. Serialize count + claim
    # and settings changes under the same short writer transaction.
    db.execute(insert(ConcurrencyConfiguration).values(id=1, revision=0, production=1, test=1,
               server_limits={}).on_conflict_do_nothing(index_elements=["id"]))
    db.execute(update(ConcurrencyConfiguration).where(ConcurrencyConfiguration.id == 1)
               .values(revision=ConcurrencyConfiguration.revision))
    config = db.get(ConcurrencyConfiguration, 1, populate_existing=True)
    observation = db.info.get(QUEUE_LIMIT_OBSERVATION)
    if observation is not None:
        observation.update(production=config.production, test=config.test)
    return config


def purpose_filter(purpose):
    return Analysis.analysis_purpose == "test" if purpose == "test" else Analysis.analysis_purpose != "test"


def active_analyses(db, purpose):
    return db.scalar(select(func.count()).select_from(Analysis).where(
        Analysis.model_test_run_id.is_(None), purpose_filter(purpose), Analysis.status == "processing",
        Analysis.lease_expires_at > utcnow()))


def configuration_document(db):
    config = db.get(ConcurrencyConfiguration, 1)
    limits = dict(config.server_limits) if config else {}
    reservations = dict(config.production_reservations) if config else {}
    servers = {}
    for profile_type in (VLLMProfile, EvidenceEmbeddingProfile):
        profiles = db.execute(select(profile_type.id, profile_type.name, profile_type.base_url)
                              .order_by(profile_type.name, profile_type.id))
        for profile in profiles:
            try:
                key = server_key(profile)
            except ValueError:
                continue
            entry = servers.setdefault(key, {"server_key": key, "max_calls": limits.get(key, 1),
                "production_reserved": reservations.get(key, 0), "profiles": []})
            entry["profiles"].append({"id": profile.id, "name": profile.name})
    state = {"revision": config.revision if config else 0,
             "production": config.production if config else 1, "test": config.test if config else 1,
             "servers": list(servers.values())}
    token = hashlib.sha256(json.dumps({**state, "saved_limits": limits,
        "saved_reservations": reservations}, sort_keys=True).encode()).hexdigest()
    return {**state, "state_token": token,
            "active": {purpose: active_analyses(db, purpose) for purpose in ("production", "test")}}


def configured_server_limit(engine, profile):
    with Session(worker_check_engine(engine)) as db:
        config = db.get(ConcurrencyConfiguration, 1)
        limit, reserved = _server_capacity(config, server_key(profile))
        return limit if _production_call.get() else limit - reserved


def _server_capacity(config, key):
    if config is None:
        return 1, 0
    return config.server_limits.get(key, 1), config.production_reservations.get(key, 0)


def _has_call_capacity(db, config, key, now, is_production):
    limit, reserved = _server_capacity(config, key)
    counts = select(func.count()).select_from(LLMCallSlot).where(
        LLMCallSlot.server_key == key, LLMCallSlot.expires_at > now)
    if is_production or not reserved:
        return db.scalar(counts) < limit
    total, other = db.execute(counts.add_columns(
        func.count().filter(LLMCallSlot.is_production.is_(False)))).one()
    return total < limit and other < limit - reserved


@contextmanager
def _measure(timings, name):
    started = time.monotonic()
    try:
        yield
    finally:
        if timings is not None:
            timings[name] += (time.monotonic() - started) * 1000


def try_reserve(engine, key, hold_seconds, *, is_production=None, timings=None):
    if is_production is None:
        is_production = _production_call.get()
    writer = worker_slot_engine(engine)
    reader = worker_check_engine(engine)
    # The advisory read ends before acquiring a writer connection. A worker
    # without a separate read pool can borrow the short-lived slot pool here.
    with _measure(timings, "capacity_read"), Session(writer if reader is engine else reader) as db:
        if not _has_call_capacity(db, db.get(ConcurrencyConfiguration, 1), key, utcnow(), is_production):
            return None
    with Session(writer) as db:
        with _measure(timings, "writer_connection"):
            db.connection()
        with _measure(timings, "write_lock"):
            if writer is engine:
                config = lock_configuration(db)
            else:
                # SQLite serializes this transaction with configuration writes
                # and reservations from every worker that shares the file.
                db.execute(text("BEGIN IMMEDIATE"))
        with _measure(timings, "reserve"):
            if writer is not engine:
                config = db.get(ConcurrencyConfiguration, 1)
            now = utcnow()
            if not _has_call_capacity(db, config, key, now, is_production):
                return None
            db.execute(delete(LLMCallSlot).where(LLMCallSlot.expires_at <= now))
            token = str(uuid.uuid4())
            db.add(LLMCallSlot(id=token, server_key=key, is_production=is_production,
                              expires_at=now + timedelta(seconds=hold_seconds)))
            db.commit()
            return token


def _deferred_tokens(writer):
    with _deferred_lock:
        return tuple(islice(_deferred_releases.get(writer, ()), 64))


def _delete_released_slots(writer, tokens):
    with writer.begin() as connection:
        connection.execute(delete(LLMCallSlot).where(LLMCallSlot.id.in_(tokens)))
    with _deferred_lock:
        pending = _deferred_releases.get(writer)
        if pending:
            for token in tokens:
                pending.pop(token, None)


def release(engine, token):
    writer = worker_slot_engine(engine)
    # Use the same transaction to return already finished calls deferred by
    # contention. Their tokens are safe to delete again after a concurrent retry.
    _delete_released_slots(writer, (token, *_deferred_tokens(writer)))


def retry_deferred_slot_releases(writer):
    tokens = _deferred_tokens(writer)
    if not tokens:
        return
    try:
        _delete_released_slots(writer, tokens)
    except (OperationalError, PoolTimeoutError) as exc:
        if not isinstance(exc, PoolTimeoutError) and not is_sqlite_lock_error(exc):
            logger.error("model slot release recovery failed error_type=%s", type(exc).__name__)


def _retry_slot_contention(engine, exc):
    return worker_slot_engine(engine) is not engine and (
        isinstance(exc, PoolTimeoutError) or is_sqlite_lock_error(exc))


async def _release_slot(engine, token):
    for delay in (0.05, 0.1, None):
        try:
            release(engine, token)
            return True
        except (OperationalError, PoolTimeoutError) as exc:
            if not _retry_slot_contention(engine, exc):
                raise
            if delay is None:
                with _deferred_lock:
                    _deferred_releases.setdefault(worker_slot_engine(engine), {})[token] = None
                logger.warning("model slot release deferred reason=sqlite_contention")
                return False
            await asyncio.sleep(delay)


@asynccontextmanager
async def call_slot(engine, profile, check=None, *, timeout_seconds, wait_timeout_seconds=None):
    """Wait outside model deadlines, then hold one slot across serial retries.

    A hard local deadline precedes reservation expiry by 30s. Process crashes
    release capacity after expiry. Remote GPU cancellation cannot be guaranteed.
    """
    if engine is None:  # Pure adapter/offline callers have no shared runtime.
        if check:
            check()  # Omitting capacity coordination must never omit egress.
        yield {"wait_ms": 0, "limited": False}
        return
    key, started, token = server_key(profile), time.monotonic(), None
    timings = dict.fromkeys(_SLOT_TIMINGS, 0.0)
    admission = {"limited": True, "slot_busy_retries": 0}
    try:
        async with asyncio.timeout(wait_timeout_seconds):
            while token is None:
                if check:
                    with _measure(timings, "authorization"):
                        check()
                try:
                    token = try_reserve(engine, key, timeout_seconds + 30, timings=timings)
                except (OperationalError, PoolTimeoutError) as exc:
                    if not _retry_slot_contention(engine, exc):
                        raise
                    admission["slot_busy_retries"] += 1
                if token is None:
                    with _measure(timings, "retry_wait"):
                        await asyncio.sleep(0.25)
        reserved_at = time.monotonic()
        if check:
            # Permissions and claim ownership may change while waiting.
            with _measure(timings, "authorization"):
                check()
        remaining = timeout_seconds - (time.monotonic() - reserved_at)
        if remaining <= 0:
            raise TimeoutError("llm_call_deadline_exceeded")
        admission["wait_ms"] = round((time.monotonic() - started) * 1000)
        with _measure(timings, "model_execution"):
            async with asyncio.timeout(remaining):
                yield admission
    finally:
        if token is not None:
            with _measure(timings, "release"):
                admission["slot_release_deferred"] = not await _release_slot(engine, token)
            admission["timings_ms"] = {name: round(value) for name, value in timings.items()}
