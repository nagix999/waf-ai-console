"""Audited comparison history for admins. Only tests allow manual comparisons."""

from datetime import datetime
from threading import BoundedSemaphore
from time import perf_counter
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, load_only

from ..time_display import as_kst
from .analyses import DbSession, record_access
from ..agent.evidence_relations import VERSION as LEGACY_RELATIONS_VERSION
from ..agent.evidence_relations_v238 import VERSION as RELATIONS_VERSION
from ..models import AgentRun, AgentStep, Analysis, utcnow
from ..security import Principal, require_scope
from ..services.bge_embedding_client import (
    EMBEDDING_PROVIDER_ERROR_CODES, EMBEDDING_TIMEOUT_SECONDS, EmbeddingConnectionError, embed_texts,
)
from ..services.concurrency import call_slot
from ..services.embedding_profiles import ADMIN_EMBEDDING_SLOT_WAIT_SECONDS, resolve_active_embedding_profile
from ..services.evidence_display_access import read_evidence_relations
from ..services.evidence_display_plan_v3 import source_hash
from ..services.evidence_embedding_comparison import EvidenceEmbeddingComparisonError, eligible_pairs
from ..services.embedding_union import compare_evidence_embeddings
from ..services.test_runs import write_lock


router = APIRouter(tags=["analyses"], include_in_schema=False)
Admin = Annotated[Principal, Depends(require_scope("admin"))]
PATH = "/analyses/{analysis_id}/evidence-embedding-comparison"
STEP = "embedding_evidence_comparison"
_SLOT = BoundedSemaphore(1)
_NO_STORE = {"Cache-Control": "no-store"}
_ERRORS = {
    "embedding_not_configured": (409, "embedding_not_configured"),
    "embedding_profile_not_verified": (409, "embedding_not_configured"),
    "embedding_target_not_allowed": (409, "embedding_target_not_allowed"),
    "embedding_profile_changed": (409, "embedding_profile_changed"),
    "embedding_comparison_busy": (409, "embedding_comparison_busy"),
    "embedding_timeout": (504, "embedding_connection_timeout"),
    **dict.fromkeys(EMBEDDING_PROVIDER_ERROR_CODES, (502, "embedding_provider_rejected")),
    "embedding_response_invalid": (502, "embedding_response_invalid"),
    "embedding_response_model_mismatch": (502, "embedding_response_invalid"),
    "evidence_embedding_vectors_invalid": (502, "embedding_response_invalid"),
}


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary_evidence_id: str = Field(pattern=r"^e[1-9][0-9]?$")
    verifier_evidence_id: str = Field(pattern=r"^e[1-9][0-9]?$")
    supports: Literal["attack_request", "normal_request", "context"]
    cosine_similarity: float = Field(ge=-1, le=1, allow_inf_nan=False)
    possible_duplicate: bool | None = None


class SavedComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal["evidence-embedding-comparison-v1"]
    status: Literal["completed", "skipped"]
    model: str = Field(min_length=1, max_length=256)
    profile_name: str | None = Field(default=None, max_length=120)
    profile_id: str | None = Field(default=None, max_length=36)
    profile_revision: int | None = Field(default=None, ge=1)
    threshold: float | None = Field(ge=-1, le=1, allow_inf_nan=False)
    completed_at: datetime
    duration_ms: int = Field(ge=0)
    source_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    comparisons: list[Pair] = Field(max_length=25)


def _error(status, code):
    return HTTPException(status, code, headers=_NO_STORE)


def _find_analysis(db, analysis_id, *, allow_production=False):
    # Fetch neither the raw request nor its encrypted execution input.
    analysis = db.get(Analysis, analysis_id, options=[load_only(Analysis.id, Analysis.analysis_purpose,
        Analysis.status, Analysis.result_json)], populate_existing=True)
    purposes = ("test", "production") if allow_production else ("test",)
    if analysis is None or analysis.analysis_purpose not in purposes:
        raise _error(404, "analysis_not_found")
    if (analysis.status != "completed" or not isinstance(analysis.result_json, dict)
            or analysis.result_json.get("schema_version") != "waf-analysis-v3"):
        raise _error(409, "embedding_result_not_available")
    return analysis


def _current_run(db, analysis_id):
    run = db.execute(select(AgentRun.id, AgentRun.status).where(AgentRun.analysis_id == analysis_id)
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).limit(1)).first()
    if run is None or run.status != "completed":
        raise _error(409, "embedding_result_not_available")
    return run.id


def _latest_step(db, run_id):
    return db.scalar(select(AgentStep).where(AgentStep.run_id == run_id, AgentStep.step_type == STEP)
                     .order_by(AgentStep.sequence.desc()).limit(1))


def _binding(db, crypto, analysis):
    relations = read_evidence_relations(db, crypto, analysis)
    # The read validates legacy links against their saved contract first.
    comparison_relations = ({**relations, "version": RELATIONS_VERSION}
                            if relations["version"] == LEGACY_RELATIONS_VERSION else relations)
    return relations, comparison_relations, source_hash(analysis.result_json, comparison_relations)


def _comparison_rows(result, comparison_relations, comparisons, groups):
    indexed = {item["evidence_id"]: item["interpretation_ko"] for item in result["evidence"]}
    different_contexts = set()
    if comparisons and comparison_relations["groups"]:
        different_contexts = {(pair.primary_id, pair.verifier_id)
                              for pair in eligible_pairs(result, comparison_relations)
                              if pair.linked_context_differs}
    pairs = []
    for pair in comparisons:
        left, right = pair.primary_evidence_id, pair.verifier_evidence_id
        item = {**pair.model_dump(exclude_none=True), "primary_interpretation_ko": indexed[left],
                "verifier_interpretation_ko": indexed[right],
                "editor_grouped": None if groups is None else any({left, right} <= group for group in groups)}
        if (left, right) in different_contexts:
            item["linked_context_differs"] = True
        pairs.append(item)
    return pairs


def _public_comparison(db, crypto, analysis, relations, comparison_relations, saved):
    from ..services.evidence_embedding_display_jobs_v2 import get_display_view
    view = get_display_view(db, crypto, analysis, relations=relations)
    plan = view.get("plan")
    groups = ([set(group["member_ids"]) for group in plan["groups"]]
              if view["status"] == "completed" and plan is not None else None)
    return {**saved.model_dump(mode="json", exclude={"source_hash", "profile_id", "profile_revision", "comparisons"}),
            "completed_at": as_kst(saved.completed_at),
            "comparisons": _comparison_rows(analysis.result_json, comparison_relations, saved.comparisons, groups)}


def _automatic_comparison(db, crypto, analysis):
    from ..services.evidence_embedding_display_jobs_v2 import read_embedding_result
    saved = read_embedding_result(db, crypto, analysis)
    if saved is None:
        return None
    comparison = None
    if saved["status"] in {"completed", "skipped"}:
        _, relations, _ = _binding(db, crypto, analysis)
        groups = [set(pair) for pair in saved["merged_pairs"]]
        pairs = [Pair.model_validate(pair) for pair in saved["comparisons"]]
        comparison = {name: saved[name] for name in ("version", "status", "threshold", "model", "profile_name",
                                                      "completed_at", "duration_ms")}
        comparison["completed_at"] = as_kst(saved["completed_at"])
        comparison["comparisons"] = _comparison_rows(analysis.result_json, relations, pairs, groups)
    return {"mode": "automatic", "status": saved["status"], "configured": True, "model": saved["model"],
            "comparison": comparison}


@router.get(PATH)
def get_embedding_comparison(analysis_id: str, request: Request, response: Response, db: DbSession, principal: Admin):
    response.headers.update(_NO_STORE)
    _find_analysis(db, analysis_id, allow_production=True)
    record_access(db, principal, "view_evidence_embedding_comparison", "analysis", analysis_id)
    crypto = request.app.state.crypto
    try:
        analysis = _find_analysis(db, analysis_id, allow_production=True)
        automatic = _automatic_comparison(db, crypto, analysis)
        if automatic is not None:
            return automatic
        # Production history must never fall through to today's Test profile or
        # a manual comparison step from another execution.
        if analysis.analysis_purpose == "production":
            return {"status": "not_recorded", "comparison": None}
        try:
            connection = resolve_active_embedding_profile(db, crypto)
        except EmbeddingConnectionError:
            connection = None
        step = _latest_step(db, _current_run(db, analysis_id))
        comparison = None
        if step is not None and step.output_ciphertext:
            saved = SavedComparison.model_validate_json(crypto.decrypt_text(step.output_ciphertext))
            relations, comparison_relations, digest = _binding(db, crypto, analysis)
            if saved.source_hash == digest:
                comparison = _public_comparison(db, crypto, analysis, relations, comparison_relations, saved)
        return {"configured": connection is not None, "model": connection.model if connection else None,
                "comparison": comparison}
    except (ValueError, KeyError, TypeError, SQLAlchemyError):
        raise _error(503, "embedding_comparison_unavailable") from None


@router.post(PATH)
async def run_embedding_comparison(analysis_id: str, request: Request, response: Response, db: DbSession, principal: Admin):
    response.headers.update(_NO_STORE)
    _find_analysis(db, analysis_id)
    if not _SLOT.acquire(blocking=False):
        raise _error(409, "embedding_comparison_busy")
    try:
        record_access(db, principal, "compare_evidence_embeddings", "analysis", analysis_id)
        crypto = request.app.state.crypto
        analysis = _find_analysis(db, analysis_id)
        if _automatic_comparison(db, crypto, analysis) is not None:
            raise _error(409, "embedding_comparison_automatic")
        run_id = _current_run(db, analysis_id)
        _, comparison_relations, digest = _binding(db, crypto, analysis)
        result = analysis.result_json
        connection = resolve_active_embedding_profile(db, crypto)
        engine = db.get_bind()
        # Release the DB connection before contacting the model.
        db.close()

        def check_connection():
            with Session(engine) as check_db:
                if resolve_active_embedding_profile(check_db, crypto) != connection:
                    raise EmbeddingConnectionError("embedding_profile_changed")

        async def embed(texts):
            try:
                async with call_slot(engine, connection, check_connection,
                                     timeout_seconds=EMBEDDING_TIMEOUT_SECONDS + 2,
                                     wait_timeout_seconds=ADMIN_EMBEDDING_SLOT_WAIT_SECONDS):
                    return await embed_texts(connection, texts)
            except TimeoutError:
                raise EvidenceEmbeddingComparisonError("embedding_comparison_busy") from None
            except EmbeddingConnectionError as exc:
                raise EvidenceEmbeddingComparisonError(exc.code) from None

        started_at = utcnow()
        started = perf_counter()
        scored = await compare_evidence_embeddings(result, relations=comparison_relations, embed=embed,
                                                   threshold=connection.threshold)
        saved = SavedComparison(**scored, model=connection.model, profile_id=connection.profile_id,
                                profile_name=connection.profile_name, profile_revision=connection.profile_revision,
                                source_hash=digest, completed_at=utcnow(),
                                duration_ms=round((perf_counter() - started) * 1000))
        write_lock(db)
        analysis = _find_analysis(db, analysis_id)
        live_relations, live_comparison_relations, live_digest = _binding(db, crypto, analysis)
        if _current_run(db, analysis_id) != run_id or live_digest != digest:
            raise _error(409, "embedding_result_changed")
        try:
            live_connection = resolve_active_embedding_profile(db, crypto)
        except EmbeddingConnectionError:
            raise _error(409, "embedding_profile_changed") from None
        if (live_connection.profile_id, live_connection.profile_revision) != (
                connection.profile_id, connection.profile_revision):
            raise _error(409, "embedding_profile_changed")
        step = _latest_step(db, run_id)
        if step is None:
            last_sequence = db.scalar(select(func.max(AgentStep.sequence)).where(AgentStep.run_id == run_id)) or 0
            step = AgentStep(run_id=run_id, sequence=last_sequence + 1, step_type=STEP, name="근거 유사도 비교")
            db.add(step)
        step.status = saved.status
        step.started_at = started_at
        step.completed_at = saved.completed_at
        step.output_ciphertext = crypto.encrypt_text(saved.model_dump_json(exclude_none=False))
        step.encryption_key_version = request.app.state.settings.encryption_key_version
        comparison = _public_comparison(db, crypto, analysis, live_relations, live_comparison_relations, saved)
        db.commit()
        return {"configured": True, "model": connection.model, "comparison": comparison}
    except (EmbeddingConnectionError, EvidenceEmbeddingComparisonError) as exc:
        status, code = _ERRORS.get(exc.code, (503, "embedding_comparison_unavailable"))
        raise _error(status, code) from None
    except (ValueError, KeyError, TypeError, SQLAlchemyError):
        raise _error(503, "embedding_comparison_unavailable") from None
    finally:
        _SLOT.release()
