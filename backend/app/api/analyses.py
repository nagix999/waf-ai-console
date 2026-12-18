import asyncio
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..models import AccessAudit, AgentRun, AgentStep, Analysis, EvidenceDisplayJob, Review
from ..agent.evidence_relations import EvidenceRelations
from ..agent.evidence_relations_v238 import EvidenceRelations as EvidenceRelationsV2
from ..services.evidence_relation_dispatch_v250 import empty_relations, validate_saved_relations
from ..schemas import (
    AgentRunResponse,
    AgentStepResponse,
    AccessAuditResponse,
    AnalysisDetail,
    CoreAnalysisDetail,
    AnalysisInput,
    AnalysisRequest,
    AnalysisListResponse,
    AnalysisSummary,
    RawEventResponse,
    SingleTestTemplateResponse,
    ReviewCreate,
    ReviewResponse,
    UploadResponse,
)
from ..security import CurrentPrincipal, Principal, require_scope
from ..services.analysis import AnalysisIngestError, fetch_analysis, fetch_analysis_status, to_detail, to_summary
from ..services.analysis_query import AnalysisFilters, filtered_evaluation_summary, find_analyses
from ..services.analysis_access import ServiceAnalysisScope
from ..services.event_lookup import EventLookupError, lookup_event_analysis
from ..services.timing import run_duration_ms, step_duration_ms
from ..services.payload_decoding import decode_payload
from ..services.uploads import UploadFormatError, extract_test_upload_row, normalize_upload_row, parse_upload
from ..services.upload_expected_labels import enqueue_with_expected_label
from ..services.input_schemas import InputSchemaError, pin_schema
from ..retry_schemas import RetryEligibility, RetryRequest, RetryResponse
from ..services.analysis_retries import RetryError, eligibility, enqueue_retry
from sqlalchemy.exc import SQLAlchemyError

router = APIRouter(tags=["analyses"])
DbSession = Annotated[Session, Depends(get_db)]


def require_source(principal: Principal) -> str:
    if principal.source_system:
        return principal.source_system
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="source_system_required")


def visible_source(principal: Principal) -> str | None:
    return None if "admin" in principal.scopes else ServiceAnalysisScope(require_source(principal), principal.purpose)


def response_result_version(principal: Principal, requested: str | None) -> str:
    # POST retains its service-key v2 default; GET supplies its own v3 default.
    return requested or ("v3" if "admin" in principal.scopes else "v2")


async def wait_for_analysis(db: Session, identifier: str, source, wait_seconds: int):
    """Wait after durable admission; never retain a DB connection while asleep."""
    deadline = asyncio.get_running_loop().time() + wait_seconds

    def read_status():
        try:
            current = fetch_analysis_status(db, identifier, source)
            if current == "completed":
                display = db.scalar(select(EvidenceDisplayJob.status).where(
                    EvidenceDisplayJob.analysis_id == identifier))
                if display in {"pending", "running"}:
                    return "processing"
            return current
        finally:
            # A SELECT opens a Session transaction and checks out a connection.
            # Close each short read even when the HTTP wait is cancelled. The
            # Session remains reusable; the independently committed job does not
            # belong to this HTTP connection and must never be cancelled here.
            db.close()

    if wait_seconds:
        # Callers commit admission before this function. In particular, release
        # any duplicate Test-session lookup lock before entering a long wait.
        db.close()
    current = read_status() if wait_seconds else None
    while wait_seconds and current in {"pending", "processing"}:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        await asyncio.sleep(min(0.25, remaining))
        current = read_status()
    db.expire_all()
    row = fetch_analysis(db, identifier, source)
    if row is None:
        raise HTTPException(404, "analysis_not_found")
    return row


def begin_analysis_read_snapshot(db: Session) -> None:
    # SQLite legacy transaction mode does not begin a DBAPI transaction for
    # SELECT. Keep count, page, labels and aggregate on one read snapshot in
    # these read-only routes; leave ingest, worker and global DB behavior alone.
    connection = db.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")


def safe_validation_errors(exc: ValidationError) -> list[dict]:
    return [
        {
            "field": ".".join(str(part) for part in error["loc"]),
            "type": error["type"],
            "message": error["msg"],
        }
        for error in exc.errors(include_input=False, include_context=False, include_url=False)
    ]


def record_access(db: Session, principal: Principal, action: str, resource_type: str, resource_id: str) -> None:
    db.add(
        AccessAudit(
            actor_kind=principal.kind,
            actor_id=principal.username or principal.source_system or "unknown",
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
        )
    )
    db.commit()


def core_detail_response(db, crypto, row, response, principal, *, result_version="v3"):
    """One authorized, audited, source-consistent public presentation read."""
    from ..result_contracts import StoredResultInvalid
    from ..services.core_result_response import to_core_detail, set_core_headers
    if isinstance(row.result_json, dict) and row.result_json.get("schema_version") == "waf-analysis-v3":
        # Audit before reading any encrypted presentation/source relationship.
        # This operation never appends or changes an analysis/display job.
        identifier = row.id
        db.rollback()
        record_access(db, principal, "view_core_result", "analysis", identifier)
        begin_analysis_read_snapshot(db)
        db.refresh(row)
    try:
        detail, metadata = to_core_detail(db, crypto, row, result_version=result_version)
    except StoredResultInvalid:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise HTTPException(503, "core_result_unavailable", headers={"Cache-Control": "no-store"}) from None
    set_core_headers(response, metadata)
    return detail


@router.post(
    "/analyses",
    response_model=CoreAnalysisDetail,
    responses={202: {"model": CoreAnalysisDetail, "description": "Queued or still processing"},
               409: {"description": "기존 이벤트와 충돌하거나 운영 분석 자동 삭제 후 30일 이내에 같은 연동에서 같은 이벤트를 재접수함 (event_retention_expired)"}},
)
async def create_analysis(
    payload: AnalysisRequest,
    request: Request,
    response: Response,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("ingest"))],
    wait_seconds: int = Query(default=300, ge=0, le=600, description="응답에서 분석과 근거 정리 완료를 함께 기다릴 총 시간(초). 기본 300초, 최대 600초이며 0이면 즉시 반환합니다. 테스트명이나 모델 실행 시간 제한이 아닙니다. 미완료는 202이며 기한이 지나거나 연결이 끊겨도 접수된 작업은 계속 처리합니다."),
    test_run_id: str | None = Query(default=None, max_length=36, description="Test 키 전용. POST /api/v1/test-sessions 응답의 id를 전달합니다. 테스트명·임의 ID는 사용할 수 없으며 생략하면 테스트를 자동 생성합니다."),
    result_version: Literal["v2", "v3"] | None = Query(default=None, description="서비스 키는 기본 v2 호환 응답입니다. v3는 기존 필드 구조의 핵심 근거 응답이며 v2도 같은 핵심 근거만 변환합니다. 전체 원본은 내부에 보존하며 과거 결과는 원래 버전을 유지합니다."),
) -> CoreAnalysisDetail:
    from ..services.initial_assessment import FIELDS
    if set(FIELDS).intersection(payload.model_fields_set) and not (
        principal.kind == "service_api_key" and principal.purpose in {"production", "test"}
    ):
        raise HTTPException(422, "initial_assessment_service_key_required")
    if principal.purpose == "test":
        if set(request.query_params) - {"wait_seconds", "test_run_id", "result_version"}:
            raise HTTPException(422, "unsupported_query_parameter")
        from ..services.test_api import ingest
        from .validation_datasets import errors
        with errors(db):
            run, items = ingest(db, request.app.state.crypto, request.app.state.settings, principal,
                                [payload.model_dump(mode="json", exclude_unset=True)], run_id=test_run_id)
        item = items[0][0]
        if not item.analysis_id:
            raise HTTPException(413 if item.error_code == "payload_too_large" else 422, item.error_code or "invalid_test_event")
        row = await wait_for_analysis(db, item.analysis_id, visible_source(principal), wait_seconds)
        row._test_run_id = run.id
        detail = core_detail_response(db, request.app.state.crypto, row, response, principal,
            result_version=response_result_version(principal, result_version))
        if detail.status in {"pending", "processing"}:
            response.status_code = 202
        return detail
    return await submit_analysis(payload, request, response, db, principal, wait_seconds, "production", "service_api", result_version=result_version)


@router.post(
    "/test-analyses", response_model=CoreAnalysisDetail,
    responses={202: {"model": CoreAnalysisDetail, "description": "Queued or still processing"}},
)
async def create_test_analysis(
    payload: AnalysisRequest,
    request: Request,
    response: Response,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
    name: str = Query(..., min_length=1, max_length=120),
    idempotency_key: str = Query(..., min_length=8, max_length=120),
    wait_seconds: int = Query(default=0, ge=0, le=60),
    result_version: Literal["v2", "v3"] | None = Query(default=None),
) -> CoreAnalysisDetail:
    if set(request.query_params) - {"wait_seconds", "name", "idempotency_key", "result_version"}:
        raise HTTPException(422, "unsupported_query_parameter")
    from .test_runs import submit
    from ..models import TestRunItem
    run, _ = submit(db, request, principal, name=name, idempotency_key=idempotency_key,
        rows=[payload.model_dump(mode="json", exclude_unset=True)], kind="direct")
    item = db.scalar(select(TestRunItem).where(TestRunItem.test_run_id == run.id))
    if item.analysis_id is None:
        raise HTTPException(413 if item.error_code == "payload_too_large" else 422,
                            item.error_code or "invalid_test_event")
    row = await wait_for_analysis(db, item.analysis_id, None, wait_seconds)
    row._test_run_id = run.id
    detail = core_detail_response(db, request.app.state.crypto, row, response, principal,
        result_version=response_result_version(principal, result_version))
    if detail.status in {"pending", "processing"}:
        response.status_code = 202
    return detail


async def submit_analysis(
    payload: AnalysisRequest, request: Request, response: Response, db: Session,
    principal: Principal, wait_seconds: int, purpose: str, channel: str,
    *, result_version: str | None = None,
) -> AnalysisDetail:
    if set(request.query_params) - {"wait_seconds", "result_version"}:
        raise HTTPException(status_code=422, detail="unsupported_query_parameter")
    try:
        row, _duplicate, _label_state = enqueue_with_expected_label(
            db, request.app.state.crypto, require_source(principal), payload.event_input(),
            expected_verdict=payload.expected_verdict,
            actor=principal.username or require_source(principal), actor_kind=principal.kind,
            source_kind="reference", label_source_ref="analysis-request:expected_verdict",
            analysis_purpose=purpose, ingest_channel=channel,
            payload_max_bytes=request.app.state.settings.payload_max_bytes,
            service_api_key_id=principal.service_api_key_id,
            initial_assessment={key: getattr(payload, key) for key in ("initial_verdict", "initial_probability", "initial_model_version")},
        )
    except AnalysisIngestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.issues or exc.code) from None
    row = await wait_for_analysis(db, row.id, visible_source(principal), wait_seconds)
    detail = core_detail_response(db, request.app.state.crypto, row, response, principal,
        result_version=response_result_version(principal, result_version))
    if detail.status in {"pending", "processing"}:
        response.status_code = status.HTTP_202_ACCEPTED
    return detail


@router.get("/analyses", response_model=AnalysisListResponse)
def list_analyses(
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("ingest"))],
    filters: Annotated[AnalysisFilters, Query()],
) -> AnalysisListResponse:
    begin_analysis_read_snapshot(db)
    rows, total = find_analyses(db, filters, visible_source(principal))
    return AnalysisListResponse(
        items=[to_summary(row) for row in rows], total=total, limit=filters.limit, offset=filters.offset,
        evaluation_summary=filtered_evaluation_summary(db, filters, visible_source(principal)),
    )


@router.post("/analyses/performance-summary")
def analysis_performance_summary(
    filters: AnalysisFilters,
    request: Request,
    response: Response,
    db: DbSession,
    _principal: Annotated[Principal, Depends(require_scope("admin"))],
):
    if request.query_params:
        raise HTTPException(422, "unsupported_query_parameter")
    from ..services.analysis_performance_summary import filtered_performance_summary
    begin_analysis_read_snapshot(db)
    response.headers["Cache-Control"] = "no-store"
    return filtered_performance_summary(db, filters)


@router.get("/analyses/by-event", response_model=CoreAnalysisDetail)
def get_analysis_by_event(
    request: Request,
    response: Response,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("ingest"))],
    event_id: str = Query(..., min_length=1, max_length=255),
    test_run_id: str | None = Query(default=None, min_length=1, max_length=36),
    result_version: Literal["v2", "v3"] = Query(default="v3"),
) -> CoreAnalysisDetail:
    if set(request.query_params) - {"event_id", "test_run_id", "result_version"}:
        raise HTTPException(422, "unsupported_query_parameter")
    source = ServiceAnalysisScope(require_source(principal), principal.purpose)
    begin_analysis_read_snapshot(db)
    try:
        row = lookup_event_analysis(db, event_id, source=source, test_run_id=test_run_id)
    except EventLookupError as exc:
        raise HTTPException(exc.status_code, exc.code) from None
    response.headers["Cache-Control"] = "no-store"
    return core_detail_response(db, request.app.state.crypto, row, response, principal, result_version=result_version)


@router.get("/analyses/{analysis_id}", response_model=CoreAnalysisDetail)
def get_analysis(
    analysis_id: str, db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("ingest"))],
    request: Request = None,
    response: Response = None,
    result_version: Literal["v2", "v3"] = Query(default="v3", description="분석 조회는 기본 v3 핵심 근거 응답입니다. v2는 같은 핵심 근거의 기존 호환 형식입니다. 근거 정리 대기 중에는 status=processing, result=null이며 전체 원본과 과거 저장 결과는 보존합니다."),
) -> CoreAnalysisDetail:
    begin_analysis_read_snapshot(db)
    row = fetch_analysis(db, analysis_id, visible_source(principal))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="analysis_not_found")
    if request is None:
        # Preserve direct internal callers without an HTTP request context.
        return to_detail(row, result_version=response_result_version(principal, result_version))
    return core_detail_response(db, request.app.state.crypto, row, response, principal,
        result_version=response_result_version(principal, result_version))


@router.get("/analyses/{analysis_id}/event", response_model=RawEventResponse)
def get_raw_event(
    analysis_id: str,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
) -> RawEventResponse:
    row = db.get(Analysis, analysis_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="analysis_not_found")
    try:
        payload = request.app.state.crypto.decrypt_text(row.payload_ciphertext)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    record_access(db, principal, "view_raw_event", "analysis", row.id)
    return RawEventResponse(
        analysis_id=row.id,
        event_id=row.event_id,
        payload=payload,
        extra_fields=row.extra_fields,
        encryption_key_version=row.encryption_key_version,
        decoding=decode_payload(payload),
    )


@router.get("/analyses/{analysis_id}/single-test-template", response_model=SingleTestTemplateResponse)
def get_single_test_template(
    analysis_id: str, request: Request, response: Response, db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
) -> SingleTestTemplateResponse:
    from ..services.single_test_templates import source_analysis, template
    response.headers["Cache-Control"] = "no-store"
    try:
        source_analysis(db, analysis_id)
        # Audit before decrypting even when the copy subsequently fails.
        record_access(db, principal, "view_single_test_template", "analysis", analysis_id)
        return template(db, request.app.state.crypto, analysis_id)
    except AnalysisIngestError as exc:
        raise HTTPException(exc.status_code, exc.code, headers={"Cache-Control": "no-store"}) from None


@router.get("/analyses/{analysis_id}/retry-eligibility", response_model=RetryEligibility)
def get_retry_eligibility(analysis_id: str, request: Request, db: DbSession,
                          _principal: Annotated[Principal, Depends(require_scope("admin"))]) -> RetryEligibility:
    try:
        return eligibility(db, request.app.state.crypto, analysis_id, request.app.state.settings.agent_mode)
    except RetryError as exc:
        raise HTTPException(exc.status_code, exc.code) from None
    except SQLAlchemyError:
        raise HTTPException(503, "retry_storage_unavailable") from None


@router.post("/analyses/{analysis_id}/retry", response_model=RetryResponse, status_code=202)
def retry_failed_analysis(analysis_id: str, payload: RetryRequest, request: Request, db: DbSession,
                           principal: Annotated[Principal, Depends(require_scope("admin"))]) -> RetryResponse:
    try:
        return enqueue_retry(db, request.app.state.crypto, request.app.state.settings,
                             analysis_id, payload, principal.username or "unknown")
    except RetryError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.code) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "retry_concurrent_request_conflict") from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "retry_storage_unavailable") from None


@router.post("/analyses/{analysis_id}/reviews", response_model=ReviewResponse, status_code=status.HTTP_201_CREATED)
def create_review(
    analysis_id: str,
    payload: ReviewCreate,
    response: Response,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("review"))],
) -> ReviewResponse:
    analysis = fetch_analysis(db, analysis_id, visible_source(principal))
    if analysis is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="analysis_not_found")
    if analysis.event_id != payload.event_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="event_id_mismatch")
    source_system = analysis.source_system if principal.purpose == "test" else require_source(principal)
    existing = db.scalar(
        select(Review).where(
            Review.source_system == source_system,
            Review.external_review_id == payload.external_review_id,
        )
    )
    if existing:
        validate_review_duplicate(existing, analysis_id, payload)
        response.status_code = status.HTTP_200_OK
        return ReviewResponse.model_validate(existing, from_attributes=True)
    row = Review(analysis_id=analysis_id, source_system=source_system, **payload.model_dump())
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.scalar(
            select(Review).where(
                Review.source_system == source_system,
                Review.external_review_id == payload.external_review_id,
            )
        )
        if row is None:
            raise
        validate_review_duplicate(row, analysis_id, payload)
        response.status_code = status.HTTP_200_OK
    db.refresh(row)
    return ReviewResponse.model_validate(row, from_attributes=True)


def validate_review_duplicate(existing: Review, analysis_id: str, payload: ReviewCreate) -> None:
    # Never reinterpret historical decisions or ratings as empty categories.
    if existing.decision is not None or existing.rating is not None or existing.analysis_id != analysis_id or any(
        getattr(existing, field) != value for field, value in payload.model_dump().items()
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="external_review_id_conflict")


@router.get("/analyses/{analysis_id}/evidence-relations", response_model=EvidenceRelations | EvidenceRelationsV2, include_in_schema=False)
def get_evidence_relations(
    analysis_id: str,
    request: Request,
    response: Response,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
) -> dict:
    """Admin presentation links only; never extend the public result contract."""
    analysis = db.get(Analysis, analysis_id)
    if analysis is None:
        raise HTTPException(404, "analysis_not_found")
    response.headers["Cache-Control"] = "no-store"
    result = analysis.result_json
    empty = empty_relations(result)
    if analysis.status != "completed" or not isinstance(result, dict) or result.get("schema_version") != "waf-analysis-v3":
        record_access(db, principal, "view_evidence_relations", "analysis", analysis_id)
        return empty
    latest = db.execute(select(AgentRun.id, AgentRun.status).where(AgentRun.analysis_id == analysis_id)
                        .order_by(desc(AgentRun.created_at), desc(AgentRun.id)).limit(1)).first()
    ciphertext = None
    if latest and latest.status == "completed":
        ciphertext = db.scalar(select(AgentStep.output_ciphertext).where(
            AgentStep.run_id == latest.id, AgentStep.step_type == "finalize", AgentStep.status == "completed",
        ).order_by(desc(AgentStep.sequence)).limit(1))
    # Audit before decrypting, including a failed read. No source text, relation
    # document, or model output belongs in the audit/error response.
    record_access(db, principal, "view_evidence_relations", "analysis", analysis_id)
    if not ciphertext:
        return empty
    try:
        saved = json.loads(request.app.state.crypto.decrypt_text(ciphertext))
        if not isinstance(saved, dict):
            raise ValueError("evidence_relations_invalid")
        if "evidence_relations" not in saved:
            return empty
        from ..result_contracts import validate_new_result
        canonical = validate_new_result(result)
        if saved.get("schema_version") != "waf-analysis-v3" or saved.get("evidence") != canonical["evidence"]:
            raise ValueError("evidence_relations_invalid")
        return validate_saved_relations(saved["evidence_relations"], canonical)
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise HTTPException(500, "evidence_relations_unavailable", headers={"Cache-Control": "no-store"}) from None


@router.get("/analyses/{analysis_id}/evidence-display", include_in_schema=False)
def get_evidence_display(
    analysis_id: str,
    request: Request,
    response: Response,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
) -> dict:
    """Source-bound display IDs only; no public-result or canonical rewrites."""
    response.headers["Cache-Control"] = "no-store"
    analysis = db.get(Analysis, analysis_id)
    if analysis is None:
        raise HTTPException(404, "analysis_not_found", headers={"Cache-Control": "no-store"})
    record_access(db, principal, "view_evidence_display", "analysis", analysis_id)
    try:
        from ..services.evidence_display_access import read_display_view
        view = read_display_view(db, request.app.state.crypto, analysis)
        # Scores are internal projection inputs. Only the separately audited
        # comparison route exposes them to an administrator.
        return {key: value for key, value in view.items() if key != "comparison"}
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise HTTPException(503, "evidence_display_unavailable", headers={"Cache-Control": "no-store"}) from None


@router.get("/analyses/{analysis_id}/agent-runs", response_model=list[AgentRunResponse])
def get_agent_runs(
    analysis_id: str,
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
) -> list[AgentRunResponse]:
    if db.get(Analysis, analysis_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="analysis_not_found")
    runs = db.scalars(
        select(AgentRun)
        .options(selectinload(AgentRun.steps))
        .where(AgentRun.analysis_id == analysis_id)
        .order_by(desc(AgentRun.created_at))
    ).all()
    record_access(db, principal, "view_agent_runs", "analysis", analysis_id)
    result: list[AgentRunResponse] = []
    for run in runs:
        steps = []
        for step in run.steps:
            try:
                input_text = request.app.state.crypto.decrypt_text(step.input_ciphertext) if step.input_ciphertext else None
                output_text = request.app.state.crypto.decrypt_text(step.output_ciphertext) if step.output_ciphertext else None
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
            steps.append(
                AgentStepResponse(
                    id=step.id,
                    sequence=step.sequence,
                    step_type=step.step_type,
                    name=step.name,
                    status=step.status,
                    input=input_text,
                    output=output_text,
                    metadata=step.metadata_json,
                    tool_calls=step.tool_calls_json,
                    started_at=step.started_at,
                    completed_at=step.completed_at,
                    duration_ms=step_duration_ms(step),
                )
            )
        result.append(
            AgentRunResponse(
                id=run.id,
                analysis_id=run.analysis_id,
                framework_run_id=run.framework_run_id,
                fingerprint=run.fingerprint,
                status=run.status,
                failure_id=run.failure_id,
                started_at=run.started_at,
                completed_at=run.completed_at,
                duration_ms=run_duration_ms(run),
                steps=steps,
            )
        )
    return result


@router.get("/audit-logs", response_model=list[AccessAuditResponse])
def get_audit_logs(
    db: DbSession,
    _principal: Annotated[Principal, Depends(require_scope("admin"))],
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AccessAuditResponse]:
    rows = db.scalars(select(AccessAudit).order_by(desc(AccessAudit.created_at)).limit(limit)).all()
    return [AccessAuditResponse.model_validate(row, from_attributes=True) for row in rows]


@router.post("/uploads", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_events(
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("ingest"))],
    file: UploadFile = File(...),
    test_run_id: str | None = Query(default=None, max_length=36, description="Test 키 전용. POST /api/v1/test-sessions 응답의 id를 전달합니다. 테스트명·임의 ID는 사용할 수 없으며 생략하면 테스트를 자동 생성합니다."),
) -> UploadResponse:
    if principal.purpose == "test":
        if set(request.query_params) - {"test_run_id"}:
            raise HTTPException(422, "unsupported_query_parameter")
        content = await file.read(request.app.state.settings.upload_max_bytes + 1)
        await file.close()
        if len(content) > request.app.state.settings.upload_max_bytes:
            raise HTTPException(413, "upload_too_large")
        try:
            rows = parse_upload(file.filename or "", content)
        except (UploadFormatError, ValueError, RecursionError, UnicodeError):
            raise HTTPException(422, "invalid_test_document") from None
        from ..services.test_api import ingest
        from .validation_datasets import errors
        with errors(db):
            run, items = ingest(db, request.app.state.crypto, request.app.state.settings, principal,
                                rows, run_id=test_run_id, upload=True)
        return UploadResponse(accepted=sum(item.ingest_status == "accepted" and not duplicate for item, duplicate in items),
            duplicates=sum(duplicate for _, duplicate in items), rejected=sum(item.ingest_status == "rejected" for item, _ in items),
            analysis_ids=[item.analysis_id for item, _ in items if item.analysis_id],
            errors=[{"row": item.row_number, "message": item.error_code} for item, _ in items if item.error_code][:100],
            label_attached=sum(bool(item.label_id) and not duplicate for item, duplicate in items),
            label_unchanged=sum(bool(item.label_id) and duplicate for item, duplicate in items), test_run_id=run.id)
    return await submit_upload(request, db, principal, file, "production", "file_upload")


@router.post("/test-uploads", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_test_events(
    request: Request,
    db: DbSession,
    principal: Annotated[Principal, Depends(require_scope("admin"))],
    file: UploadFile = File(...),
    name: str = Query(..., min_length=1, max_length=120),
    idempotency_key: str = Query(..., min_length=8, max_length=120),
) -> UploadResponse:
    if set(request.query_params) - {"name", "idempotency_key"}:
        raise HTTPException(422, "unsupported_query_parameter")
    from .test_runs import upload_test_run
    from ..models import TestRunItem
    # This direct call does not pass through FastAPI's Form dependency binding.
    # The legacy endpoint always uses the configured Test defaults.
    detail = await upload_test_run(request, db, principal, name, idempotency_key, file, candidate_configuration=None)
    rows = list(db.scalars(select(TestRunItem).where(TestRunItem.test_run_id == detail.id).order_by(TestRunItem.row_number)))
    return UploadResponse(accepted=detail.accepted, duplicates=detail.duplicates, rejected=detail.rejected,
        analysis_ids=[row.analysis_id for row in rows if row.analysis_id],
        errors=[{"row": row.row_number, "message": row.error_code} for row in rows if row.error_code][:100],
        label_attached=sum(row.label_id is not None and row.ingest_status == "accepted" for row in rows),
        label_unchanged=sum(row.label_id is not None and row.ingest_status == "duplicate" for row in rows),
        test_run_id=detail.id)


async def submit_upload(
    request: Request, db: Session, principal: Principal, file: UploadFile, purpose: str, channel: str,
) -> UploadResponse:
    if request.query_params:
        raise HTTPException(status_code=422, detail="unsupported_query_parameter")
    content = await file.read(request.app.state.settings.upload_max_bytes + 1)
    if len(content) > request.app.state.settings.upload_max_bytes:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="upload_too_large")
    try:
        rows = parse_upload(file.filename or "", content)
    except UploadFormatError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    accepted = duplicates = rejected = 0
    label_attached = label_unchanged = 0
    analysis_ids: list[str] = []
    errors: list[dict] = []
    source_system = require_source(principal)
    try:
        schema_snapshot = pin_schema(db, request.app.state.crypto, Analysis())
        db.commit()  # Persist first-use default before row-level transactions.
    except InputSchemaError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.code) from None
    for index, raw_row in enumerate(rows, start=1):
        try:
            raw_row, expected_verdict = extract_test_upload_row(raw_row)
            payload = AnalysisInput.model_validate(normalize_upload_row(raw_row))
            analysis, duplicate, label_state = enqueue_with_expected_label(
                db, request.app.state.crypto, source_system, payload,
                expected_verdict=expected_verdict,
                actor=principal.username or source_system,
                actor_kind=principal.kind,
                analysis_purpose=purpose, service_api_key_id=principal.service_api_key_id,
                source_kind="reference", label_source_ref="analysis-request:expected_verdict",
                payload_max_bytes=request.app.state.settings.payload_max_bytes,
                ingest_channel=channel,
                schema_snapshot=schema_snapshot,
            )
            label_attached += label_state == "attached"
            label_unchanged += label_state == "unchanged"
            analysis_ids.append(analysis.id)
            if duplicate:
                duplicates += 1
            else:
                accepted += 1
        except ValidationError as exc:
            rejected += 1
            if len(errors) < 100:
                errors.append({"row": index, "validation": safe_validation_errors(exc)})
        except AnalysisIngestError as exc:
            rejected += 1
            if len(errors) < 100:
                errors.append({"row": index, "message": exc.code, **({"validation": exc.issues} if exc.issues else {})})
        except UploadFormatError as exc:
            rejected += 1
            if len(errors) < 100:
                errors.append({"row": index, "message": str(exc)})
        except ValueError as exc:
            rejected += 1
            if len(errors) < 100:
                errors.append({"row": index, "message": type(exc).__name__})
    return UploadResponse(
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
        analysis_ids=analysis_ids,
        errors=errors,
        label_attached=label_attached,
        label_unchanged=label_unchanged,
    )
