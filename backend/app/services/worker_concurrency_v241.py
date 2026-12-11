"""Versioned outer coordinator; frozen claims, fences and old executions remain."""
import logging

from sqlalchemy import select

from ..agent.legacy_prompts_v241 import PROMPT_VERSION
from ..models import Analysis
from . import worker_concurrency as legacy
from . import worker_concurrency_v240 as previous
from .worker_concurrency_v240 import run_model_test


logger = logging.getLogger("waf-worker")


def run_analysis(session_factory, crypto, settings, identifier, owner, attempt):
    if settings.agent_mode == "stub":
        return previous.run_analysis(session_factory, crypto, settings, identifier, owner, attempt)
    # Route by the public label, then validate the encrypted pin inside the
    # lease fence. Historical jobs avoid an additional snapshot decryption.
    with session_factory() as db:
        version = db.scalar(select(Analysis.prompt_version).where(Analysis.id == identifier))
    if not version or not version.startswith(PROMPT_VERSION + "/"):
        return previous.run_analysis(session_factory, crypto, settings, identifier, owner, attempt)
    from .. import worker
    from .worker_runtime_v241 import process_moduagent
    with session_factory() as db:
        db.info["analysis_claim"] = (identifier, owner, attempt)
        try:
            with legacy.analysis_heartbeat(db.get_bind(), identifier, owner, attempt, settings.job_lease_seconds) as monitor:
                analysis = db.get(Analysis, identifier)
                monitor.check()
                process_moduagent(db, crypto, analysis, "", settings.verifier_confidence_threshold,
                                 request_check=monitor.check)
            logger.info("analysis completed id=%s", identifier)
        except Exception as exc:
            logger.error("analysis failed id=%s error_type=%s", identifier, type(exc).__name__)
            db.rollback()
            current = db.get(Analysis, identifier)
            if current is not None:
                worker.mark_failed(db, current, exc)
    # Storage failure must not rewrite an already completed analysis.
    try:
        from .official_evaluations import finalize_for_analysis
        finalize_for_analysis(session_factory, identifier)
    except Exception as exc:
        logger.error("evaluation save failed error_type=%s", type(exc).__name__)

