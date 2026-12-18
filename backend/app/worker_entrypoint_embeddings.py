"""Launch the analysis coordinator with the embedding display lane."""

import os
import signal
import socket
from threading import Event, Thread

from .config import get_settings
from .operational_logging import configure_worker_logging
from .database import build_engine, build_session_factory
from .services.concurrency import retry_deferred_slot_releases
from .services.crypto import CryptoService
from .services.evidence_display_worker_embeddings import serve as serve_display
from .services.worker_coordinator_stable import serve as serve_analyses
from .services.worker_db_checks import build_worker_slot_engine, is_file_sqlite
from .services.worker_stability import COORDINATION_BUSY_TIMEOUT_MS
from .services.retention import serve as serve_retention


def main():
    configure_worker_logging()
    settings = get_settings()
    engine = build_engine(settings.database_url)
    sessions = build_session_factory(engine)
    # Fast failures on scheduler/lease writes keep the control loop responsive.
    # Analysis writes retain the normal timeout and use the same SQLite file.
    queue_engine = None
    if is_file_sqlite(engine):
        queue_engine = build_engine(settings.database_url, sqlite_busy_timeout_ms=COORDINATION_BUSY_TIMEOUT_MS)
    queue_sessions = build_session_factory(queue_engine) if queue_engine is not None else None
    slot_engine = build_worker_slot_engine(engine)
    crypto = CryptoService(settings.data_encryption_key, settings.encryption_key_version)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    stop = Event()
    previous = {value: signal.signal(value, lambda *_: stop.set()) for value in (signal.SIGINT, signal.SIGTERM)}
    lane = None
    maintenance = None
    if settings.worker_role in {"analysis", "both"}:
        lane = Thread(target=serve_display, args=(sessions, crypto, settings, worker_id, stop),
                      kwargs={"slot_engine": slot_engine}, name="waf-evidence-display")
        lane.start()
        if is_file_sqlite(engine):
            maintenance = Thread(target=serve_retention, args=(settings, crypto, stop), name="waf-retention")
            maintenance.start()
    try:
        serve_analyses(sessions, crypto, settings, worker_id, stop=stop, install_signals=False,
                       coordination_sessions=queue_sessions, slot_engine=slot_engine)
    finally:
        stop.set()
        if lane:
            lane.join()
        if maintenance:
            maintenance.join()
        for value, handler in previous.items():
            signal.signal(value, handler)
        if queue_engine is not None:
            queue_engine.dispose()
        if slot_engine is not None:
            retry_deferred_slot_releases(slot_engine)
            slot_engine.dispose()
        engine.dispose()


if __name__ == "__main__":
    main()
