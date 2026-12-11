"""Drain pinned embedding and historical display jobs on the bounded lane."""

import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic
import uuid

from .evidence_display_worker_v238 import CAPACITY_REFRESH_SECONDS, MAX_DISPLAY_JOBS, configured_capacity
from .evidence_embedding_display_jobs import claim_next, process_job


logger = logging.getLogger("waf-worker")


def serve(session_factory, crypto, settings, worker_id, stop):
    completed = Event()
    jobs, capacity, next_capacity_check = set(), 1, 0.0
    poll_seconds = min(settings.worker_poll_seconds, 5)
    with ThreadPoolExecutor(max_workers=MAX_DISPLAY_JOBS, thread_name_prefix="waf-evidence-display") as pool:
        while not stop.is_set():
            completed.clear()
            for job in list(jobs):
                if not job.done():
                    continue
                jobs.remove(job)
                try:
                    job.result()
                except Exception as exc:
                    logger.error("display job failed error_type=%s", type(exc).__name__)
            try:
                if monotonic() >= next_capacity_check:
                    capacity = configured_capacity(session_factory)
                    next_capacity_check = monotonic() + CAPACITY_REFRESH_SECONDS
                while not stop.is_set() and len(jobs) < capacity:
                    owner = worker_id + ":display:" + str(uuid.uuid4())
                    with session_factory() as db:
                        identifier = claim_next(db, owner)
                    if identifier is None:
                        break
                    job = pool.submit(process_job, session_factory, crypto, identifier, owner, stop=stop)
                    jobs.add(job)
                    job.add_done_callback(lambda _: completed.set())
            except Exception as exc:
                logger.error("display lane recovery failed error_type=%s", type(exc).__name__)
            if jobs:
                completed.wait(poll_seconds)
            else:
                stop.wait(poll_seconds)
