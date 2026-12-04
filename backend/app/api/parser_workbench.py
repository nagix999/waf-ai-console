"""Admin-only encrypted parser authoring. No direct Production activation."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from ..database import get_db
from ..models import ParserWorkbenchJob
from ..parser_rule_schemas import RuleProposalV1
from ..parser_rule_schemas_v2 import RuleProposalV2
from ..parser_rule_schemas_v3 import FramingV3, RuleProposalV3
from ..security import Principal, require_scope
from ..services import parser_code_probe as code_probe
from ..services import parser_workbench as service
from ..services.parser_workbench_jobs import enqueue_job
from .parsers import errors

router = APIRouter(prefix="/admin/parser-workbench", tags=["parser-workbench"])
DbSession = Annotated[Session, Depends(get_db)]
Admin = Annotated[Principal, Depends(require_scope("admin"))]
SessionView = Literal["full", "summary"]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Source(Closed):
    dataset_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    test_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    analysis_ids: list[str] | None = Field(default=None, min_length=2, max_length=100)
    case_ids: list[str] | None = Field(default=None, min_length=2, max_length=100)

    @model_validator(mode="after")
    def one_source(self):
        if sum(value is not None for value in (self.dataset_version_id, self.test_run_id, self.analysis_ids)) != 1:
            raise ValueError("parser_source_required")
        if self.analysis_ids and any(not value or len(value) > 36 for value in self.analysis_ids):
            raise ValueError("parser_source_invalid")
        if self.case_ids and any(not value or len(value) > 36 for value in self.case_ids):
            raise ValueError("parser_source_invalid")
        return self


class Create(Closed):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    source: Source
    baseline_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    max_cases: StrictInt = Field(default=100, ge=2, le=100)
    workbench_version: Literal[1, 2] = 1
    allow_authoring_only: StrictBool = False
    improvement_from_session_id: str | None = Field(default=None, min_length=1, max_length=36)
    improvement_parent_revision: StrictInt | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def improvement_parent(self):
        if self.allow_authoring_only and self.workbench_version != 2:
            raise ValueError("parser_workbench_version_mismatch")
        if ((self.improvement_from_session_id is None) != (self.improvement_parent_revision is None)
                or self.improvement_from_session_id is not None and self.workbench_version != 2):
            raise ValueError("parser_improvement_source_invalid")
        return self


class Revision(Closed):
    expected_revision: StrictInt = Field(ge=1)


class Selection(Revision):
    selected_group_ids: list[str] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def valid_identifiers(self):
        if any(not identifier or len(identifier) > 36 for identifier in self.selected_group_ids):
            raise ValueError("parser_rule_selection_invalid")
        return self


class Preview(Closed):
    source: Source
    max_cases: StrictInt = Field(default=100, ge=2, le=100)
    limit: StrictInt = Field(default=50, ge=1, le=100)
    offset: StrictInt = Field(default=0, ge=0, le=100000)


class CodeSource(Closed):
    case_id: str = Field(min_length=1, max_length=36)
    dataset_version_id: str | None = Field(default=None, min_length=1, max_length=36)
    test_run_id: str | None = Field(default=None, min_length=1, max_length=36)

    @model_validator(mode="after")
    def one_source(self):
        if (self.dataset_version_id is None) == (self.test_run_id is None):
            raise ValueError("parser_code_input_invalid")
        return self


class CodeEngines(Closed):
    engine_versions: list[code_probe.CodeEngine] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def distinct_engines(self):
        if len(set(self.engine_versions)) != len(self.engine_versions):
            raise ValueError("parser_code_input_invalid")
        return self


class CodeComparison(CodeEngines):
    raw_payload: str | None = None
    source: CodeSource | None = None

    @model_validator(mode="after")
    def valid_comparison(self):
        if (self.raw_payload is None) == (self.source is None):
            raise ValueError("parser_code_input_invalid")
        return self


class CodeDatasetComparison(CodeEngines):
    dataset_version_id: str = Field(min_length=1, max_length=36)


async def _read_code_input(request: Request, model):
    # Authenticate before reading the body and cap both the encoded request and
    # its decoded source. Fixed errors never expose input or validation details.
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > code_probe.MAX_REQUEST_BYTES:
                raise HTTPException(413, "parser_source_size_limit")
            body.extend(chunk)
        return model.model_validate_json(body)
    except (ValueError, ClientDisconnect):
        raise HTTPException(422, "parser_code_input_invalid") from None


async def _code_comparison_input(request: Request, _principal: Admin):
    return await _read_code_input(request, CodeComparison)


async def _code_dataset_comparison_input(request: Request, _principal: Admin):
    return await _read_code_input(request, CodeDatasetComparison)


class JobCreate(Revision):
    profile_id: str = Field(min_length=1, max_length=36)
    internal_data_confirmed: StrictBool
    group_ids: list[str] | None = Field(default=None, min_length=1, max_length=20)
    auto_regroup_failed: StrictBool = False

    @model_validator(mode="after")
    def confirmed(self):
        if self.internal_data_confirmed is not True:
            raise ValueError("parser_internal_data_confirmation_required")
        return self


class Group(Closed):
    group_id: str = Field(min_length=1, max_length=36, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    waf_vendor: str = Field(min_length=1, max_length=120)
    case_ids: list[str] = Field(min_length=1, max_length=100)
    target_rule_id: str | None = Field(default=None, min_length=1, max_length=36)
    rule: RuleProposalV1 | RuleProposalV2 | RuleProposalV3 | None = None
    content_scope: Literal["http_request", "http_partial", "body_only"] | None = None
    framing: FramingV3 | None = None
    format_confirmation: dict[str, StrictBool] | None = None


class Groups(Revision):
    groups: list[Group] = Field(min_length=0, max_length=20)
    unclassified_case_ids: list[str] = Field(default_factory=list, max_length=100)


class GroupConfirmation(Revision):
    scope: StrictBool
    framing: StrictBool


class Pair(Closed):
    name: str = Field(max_length=65536)
    value: str = Field(max_length=65536)


class Expected(Closed):
    state: Literal["present", "absent", "unknown", "uncollected"]
    value: str | list[Pair] | None = None

    @model_validator(mode="after")
    def present_value(self):
        if self.state == "present" and self.value is None:
            raise ValueError("parser_expected_value_required")
        if self.state != "present" and self.value is not None:
            raise ValueError("parser_unexpected_value")
        if isinstance(self.value, str) and len(self.value) > 65536:
            raise ValueError("parser_expected_value_limit")
        if isinstance(self.value, list) and len(self.value) > 512:
            raise ValueError("parser_expected_value_limit")
        return self


class Expectation(Closed):
    case_id: str = Field(min_length=1, max_length=36)
    fields: dict[str, Expected] = Field(max_length=6)

    @model_validator(mode="after")
    def typed_fields(self):
        if set(self.fields) - set(service.FIELDS):
            raise ValueError("parser_expected_field_invalid")
        for key, expected in self.fields.items():
            if expected.state == "present" and (isinstance(expected.value, list) != (key in {"headers", "query"})):
                raise ValueError("parser_expected_type_invalid")
        return self


class Expectations(Revision):
    items: list[Expectation] = Field(max_length=100)


class Save(Revision):
    name: str = Field(min_length=1, max_length=120)
    parent_id: str | None = Field(default=None, min_length=1, max_length=36)
    review_scope: Literal["independent", "authoring"] = "independent"


def _actor(principal):
    return principal.username or "unknown"


def _service(db, crypto, identifier):
    row = service.get_session(db, identifier)
    if row.metadata_json.get("workbench_version") == 2 or (
            service._decrypt(crypto, row.input_ciphertext).get("schema_version") == "parser-workbench-v2"):
        from ..services import parser_workbench_v2
        return parser_workbench_v2
    return service


def _response(db, request, row, principal, view, *, target=None):
    db.flush()
    crypto = request.app.state.crypto
    target = target or _service(db, crypto, row.id)
    options = {} if target is service else {"view": view}
    result = target.session_detail(db, crypto, row.id, _actor(principal), **options)
    db.commit()
    return result


@router.get("/catalog")
def catalog(request: Request, db: DbSession, principal: Admin):
    with errors(db):
        from ..services import parser_workbench_v2
        result = parser_workbench_v2.catalog(db, request.app.state.crypto, _actor(principal))
        db.commit()
        return result


@router.get("/code-parsers")
def code_parsers(db: DbSession, principal: Admin):
    with errors(db):
        result = code_probe.catalog(db, _actor(principal))
        db.commit()
        return result


@router.get("/code-test-runs/{identifier}/logs")
def code_test_logs(identifier: str, db: DbSession, principal: Admin):
    with errors(db):
        result = code_probe.test_logs(db, identifier, _actor(principal))
        db.commit()
        return result


@router.post("/compare-code")
def compare_code(request: Request, db: DbSession, principal: Admin,
                 payload: Annotated[CodeComparison, Depends(_code_comparison_input)]):
    with errors(db):
        result = code_probe.compare(db, request.app.state.crypto, payload, _actor(principal))
        db.commit()
        return result


@router.post("/compare-code/dataset")
def compare_code_dataset(request: Request, db: DbSession, principal: Admin,
                         payload: Annotated[CodeDatasetComparison, Depends(_code_dataset_comparison_input)]):
    with errors(db):
        result = code_probe.compare_dataset(db, request.app.state.crypto, payload, _actor(principal))
        db.commit()
        return result


@router.post("/sessions", status_code=201)
def create(payload: Create, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        if payload.workbench_version == 2:
            from ..services import parser_workbench_v2 as target
        else:
            target = service
        row = target.create_session(db, request.app.state.crypto, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=target)


@router.post("/source-preview")
def preview(payload: Preview, request: Request, db: DbSession, principal: Admin):
    with errors(db):
        result = service.source_preview(db, request.app.state.crypto, payload, _actor(principal))
        db.commit()
        return result


@router.get("/sessions/{identifier}")
def detail(identifier: str, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        row = service.get_session(db, identifier)
        return _response(db, request, row, principal, view)


@router.get("/sessions/{identifier}/cases/{case_id}")
def case_detail(identifier: str, case_id: str, request: Request, db: DbSession, principal: Admin,
                expected_revision: int = Query(ge=1)):
    with errors(db):
        from ..services import parser_workbench_v2
        crypto = request.app.state.crypto
        if _service(db, crypto, identifier) is not parser_workbench_v2:
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = service.get_session(db, identifier)
        result = parser_workbench_v2.case_detail(db, crypto, row, case_id, expected_revision, _actor(principal))
        db.commit()
        return result


@router.post("/sessions/{identifier}/discover", status_code=202)
def discover(identifier: str, payload: JobCreate, request: Request, db: DbSession, principal: Admin):
    with errors(db):
        if payload.auto_regroup_failed:
            raise service.ParserVersionError("parser_workbench_auto_regroup_not_supported", 422)
        row = enqueue_job(db, request.app.state.crypto, identifier, payload, _actor(principal), "format_discovery")
        result = service.job_summary(row)
        db.commit()
        return result


@router.post("/sessions/{identifier}/groups")
def groups(identifier: str, payload: Groups, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        target = _service(db, request.app.state.crypto, identifier)
        if target is service and (not payload.groups or payload.unclassified_case_ids or any(
                g.content_scope is not None or g.framing is not None or g.format_confirmation is not None
                or isinstance(g.rule, (RuleProposalV2, RuleProposalV3)) for g in payload.groups)):
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = target.confirm_groups(db, request.app.state.crypto, identifier, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=target)


@router.post("/sessions/{identifier}/groups/{group_id}/confirmation")
def group_confirmation(identifier: str, group_id: str, payload: GroupConfirmation,
                       request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        from ..services import parser_workbench_v2
        if _service(db, request.app.state.crypto, identifier) is not parser_workbench_v2:
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = parser_workbench_v2.confirm_group(db, request.app.state.crypto, identifier,
            group_id, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=parser_workbench_v2)


@router.post("/sessions/{identifier}/generate", status_code=202)
def generate(identifier: str, payload: JobCreate, request: Request, db: DbSession, principal: Admin):
    with errors(db):
        if payload.auto_regroup_failed and _service(db, request.app.state.crypto, identifier) is service:
            raise service.ParserVersionError("parser_workbench_auto_regroup_not_supported", 422)
        row = enqueue_job(db, request.app.state.crypto, identifier, payload, _actor(principal), "rule_generation")
        result = service.job_summary(row)
        db.commit()
        return result


@router.post("/sessions/{identifier}/selection")
def selection(identifier: str, payload: Selection, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        from ..services import parser_workbench_v2
        if _service(db, request.app.state.crypto, identifier) is not parser_workbench_v2:
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = parser_workbench_v2.select_rules(db, request.app.state.crypto, identifier, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=parser_workbench_v2)


@router.put("/sessions/{identifier}/expectations")
def expectations(identifier: str, payload: Expectations, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        target = _service(db, request.app.state.crypto, identifier)
        if target is service and any(e.state == "uncollected" for item in payload.items for e in item.fields.values()):
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = target.save_expectations(db, request.app.state.crypto, identifier, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=target)


@router.post("/sessions/{identifier}/validate")
def validate(identifier: str, payload: Revision, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        target = _service(db, request.app.state.crypto, identifier)
        row = target.validate_session(db, request.app.state.crypto, identifier, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=target)


@router.post("/sessions/{identifier}/save-candidate", status_code=201)
def save(identifier: str, payload: Save, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        target = _service(db, request.app.state.crypto, identifier)
        if target is service and payload.review_scope == "authoring":
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = target.save_candidate(db, request.app.state.crypto, identifier, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=target)


@router.post("/sessions/{identifier}/preview")
def authoring_preview(identifier: str, payload: Revision, request: Request, db: DbSession, principal: Admin, view: SessionView = "full"):
    with errors(db):
        from ..services import parser_workbench_v2
        if _service(db, request.app.state.crypto, identifier) is not parser_workbench_v2:
            raise service.ParserVersionError("parser_workbench_version_mismatch", 422)
        row = parser_workbench_v2.preview_session(db, request.app.state.crypto, identifier, payload, _actor(principal))
        return _response(db, request, row, principal, view, target=parser_workbench_v2)


@router.get("/rules/{version_id}/{rule_id}")
def rule_detail(version_id: str, rule_id: str, request: Request, db: DbSession, principal: Admin):
    with errors(db):
        from ..services import parser_workbench_v2
        result = parser_workbench_v2.rule_detail(db, request.app.state.crypto, version_id, rule_id, _actor(principal))
        db.commit()
        return result


@router.get("/sessions/{identifier}/jobs")
def jobs(identifier: str, request: Request, db: DbSession, principal: Admin):
    with errors(db):
        workbench = service.get_session(db, identifier)
        rows = list(db.scalars(select(ParserWorkbenchJob)
            .where(ParserWorkbenchJob.workbench_id == identifier).order_by(ParserWorkbenchJob.created_at, ParserWorkbenchJob.id)))
        latest = rows[-1] if rows else None
        authoring_ids = None
        from ..services.parser_workbench_progress import progress_job_is_current
        if latest is not None and progress_job_is_current(latest, workbench.revision):
            frozen = service._decrypt(request.app.state.crypto, workbench.input_ciphertext)
            authoring_ids = {case["case_id"] for case in frozen.get("cases", []) if case.get("role") == "authoring"}
        items = [service.job_summary(row, crypto=request.app.state.crypto if row is latest else None,
            current_revision=workbench.revision, authoring_case_ids=authoring_ids) for row in rows]
        service.audit(db, _actor(principal), "list_parser_workbench_jobs", identifier, "parser_workbench")
        db.commit()
        return {"items": items}
