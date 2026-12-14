from typing import Annotated, Literal
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..agent.grounding_repair import DIAGNOSTIC_VERSIONS
from ..models import AccessAudit, AgentConfiguration, AgentRun, AgentStep, Analysis, VLLMProfile, utcnow
from ..security import Principal, require_scope
from ..services.agent_configuration import configuration_document, has_input_budget, validate_role_profile
from ..services.concurrency import MAX_ANALYSES_PER_PURPOSE, MAX_SERVER_CALLS
from ..services.internal_egress import lock_egress_mutation
from ..services.vllm_profiles import TargetNotAllowedError
from .model_profiles import begin_test_read_snapshot, validate_profile_for_request

router = APIRouter(prefix="/admin/agent-settings", tags=["agent-settings"])
Db = Annotated[Session, Depends(get_db)]
Admin = Annotated[Principal, Depends(require_scope("admin"))]


class RoleSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary_profile_id: str | None = Field(max_length=36)
    # null is the explicit "same as Primary" selection, not a failure fallback.
    verifier_profile_id: str | None = Field(max_length=36)
    evidence_editor_enabled: bool = Field(default=False, strict=True)
    evidence_editor_profile_id: str | None = Field(default=None, max_length=36)


class ConfigurationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_state_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    production: RoleSelection | None = None
    test: RoleSelection
    external_transfer_acknowledged: bool = False


class ServerConcurrency(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    server_key: str = Field(min_length=1, max_length=255)
    max_calls: int = Field(ge=1, le=MAX_SERVER_CALLS)
    production_reserved: int = Field(default=0, ge=0, le=MAX_SERVER_CALLS - 1,
        description="운영 전용으로 남길 호출 수. 생략하면 기존 값을 유지하고 신규 서버의 기본값은 0입니다. 전체 호출 상한보다 작아야 합니다.")


class ConcurrencyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_state_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    production: int = Field(ge=1, le=MAX_ANALYSES_PER_PURPOSE)
    test: int = Field(ge=1, le=MAX_ANALYSES_PER_PURPOSE)
    servers: list[ServerConcurrency] = Field(max_length=1000)

    @model_validator(mode="after")
    def unique_servers(self):
        if len({item.server_key for item in self.servers}) != len(self.servers):
            raise ValueError("duplicate_llm_server")
        return self


@router.get("/concurrency")
def get_concurrency(db: Db, _admin: Admin, response: Response):
    from ..services.concurrency import configuration_document
    response.headers["Cache-Control"] = "no-store"
    begin_test_read_snapshot(db)
    return configuration_document(db)


@router.put("/concurrency")
def set_concurrency(payload: ConcurrencyUpdate, db: Db, admin: Admin, response: Response):
    from ..services.concurrency import configuration_document, lock_configuration
    response.headers["Cache-Control"] = "no-store"
    config = lock_configuration(db)
    current = configuration_document(db)
    if current["state_token"] != payload.expected_state_token:
        raise HTTPException(409, "concurrency_configuration_changed")
    if {item.server_key for item in payload.servers} != {item["server_key"] for item in current["servers"]}:
        raise HTTPException(422, "concurrency_server_list_changed")
    reservations = dict(config.production_reservations)
    effective_servers = []
    for item in payload.servers:
        reserved = (item.production_reserved if "production_reserved" in item.model_fields_set
                    else reservations.get(item.server_key, 0))
        # Validate the effective value even when a legacy client omits the new
        # setting while lowering max_calls. Never silently erase a reservation.
        if type(reserved) is not int or not 0 <= reserved < item.max_calls:
            raise HTTPException(422, "concurrency_production_reservation_invalid")
        effective_servers.append({"server_key": item.server_key, "max_calls": item.max_calls,
                                  "production_reserved": reserved})
        if "production_reserved" in item.model_fields_set:
            reservations[item.server_key] = reserved
    config.production, config.test = payload.production, payload.test
    # Preserve limits for temporarily absent endpoints; never silently reset.
    config.server_limits = {**config.server_limits, **{item.server_key: item.max_calls for item in payload.servers}}
    config.production_reservations = reservations
    config.revision += 1
    from ..services.change_events import record_change
    record_change(db, category="runtime", actor=admin.username or "admin", action="update_concurrency",
        resource_type="concurrency_configuration", resource_id=str(config.revision),
        before={"production": current["production"], "test": current["test"], "servers": [
            {"server_key": server["server_key"], "max_calls": server["max_calls"],
             "production_reserved": server["production_reserved"]} for server in current["servers"]]},
        after={"production": payload.production, "test": payload.test, "servers": effective_servers})
    db.add(AccessAudit(actor_kind=admin.kind, actor_id=admin.username or "admin",
                      action="update_concurrency_configuration", resource_type="concurrency_configuration",
                      resource_id=str(config.revision)))
    db.commit()
    return configuration_document(db)


@router.get("")
def get_configuration(db: Db, _admin: Admin, response: Response):
    response.headers["Cache-Control"] = "no-store"
    begin_test_read_snapshot(db)
    return configuration_document(db)


@router.get("/diagnostics")
def get_diagnostics(db: Db, _admin: Admin, response: Response,
                    days: Annotated[int, Query(ge=1, le=90)] = 7,
                    purpose: Literal["all", "production", "test"] = "all"):
    response.headers["Cache-Control"] = "no-store"
    begin_test_read_snapshot(db)
    value = lambda path: func.json_extract(Analysis.result_json, "$.diagnostics." + path)
    measured = value("version").in_((*DIAGNOSTIC_VERSIONS, "evidence-selection-v4")) & (Analysis.status == "completed")
    count = lambda condition: func.coalesce(func.sum(case((condition, 1), else_=0)), 0)
    reasons = ("primary_evidence_rejected", "verifier_evidence_rejected", "primary_model_inconclusive",
               "verifier_model_inconclusive", "verifier_failed", "verdict_disagreement", "input_integrity_limited")
    fields = {"total": func.count(), "completed": count(Analysis.status == "completed"),
              "failed": count(Analysis.status == "failed"), "measured": count(measured),
              "inconclusive": count(measured & (Analysis.verdict == "inconclusive"))}
    for reason in reasons:
        fields[reason] = count(measured & value("inconclusive_reasons").contains('"' + reason + '"'))
    for role in ("primary", "verifier"):
        for field in ("repair_attempted", "repair_recovered", "grounding_downgraded"):
            fields[role + "_" + field] = count(measured & (value(f"roles.{role}.{field}") == 1))
    for signal in ("parser_incomplete", "input_truncated", "input_integrity_observed"):
        fields[signal] = count(measured & value("input_signals").contains('"' + signal + '"'))
    query = select(*(expression.label(name) for name, expression in fields.items())).select_from(Analysis).where(
        Analysis.created_at >= utcnow() - timedelta(days=days))
    if purpose != "all":
        query = query.where(Analysis.analysis_purpose == purpose)
    counts = dict(db.execute(query).mappings().one())
    last_run = select(AgentRun.id).where(AgentRun.analysis_id == Analysis.id).order_by(
        AgentRun.created_at.desc(), AgentRun.id.desc()).limit(1).correlate(Analysis).scalar_subquery()
    category = func.json_extract(AgentStep.metadata_json, "$.failure_category")
    failures = select(category, func.count()).select_from(Analysis).join(AgentStep, AgentStep.run_id == last_run).where(
        Analysis.created_at >= utcnow() - timedelta(days=days), AgentStep.status == "failed",
        AgentStep.step_type.in_(("llm_primary", "llm_verifier")),
        category.in_(("output_validation_failed", "output_incomplete", "model_refusal", "invocation_failed")))
    if purpose != "all":
        failures = failures.where(Analysis.analysis_purpose == purpose)
    failure_counts = dict(db.execute(failures.group_by(category)).all())
    return {"days": days, "purpose": purpose, "counts": counts,
            "llm_failure_counts": failure_counts,
            "inconclusive_rate": counts["inconclusive"] / counts["measured"] if counts["measured"] else None,
            "unmeasured_completed": counts["completed"] - counts["measured"],
            "reason_counts_overlap": True, "raw_data_read": False}


@router.put("")
def set_configuration(payload: ConfigurationUpdate, db: Db, admin: Admin, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    lock_egress_mutation(db)
    current = configuration_document(db)
    if current["state_token"] != payload.expected_state_token:
        raise HTTPException(409, "agent_configuration_changed")
    requested_production = {**current["assignments"]["production"], **(payload.production.model_dump(exclude_unset=True) if payload.production else {})}
    if requested_production != current["assignments"]["production"]:
        raise HTTPException(409, "production_promotion_required")
    selected = {}
    from ..services.prompt_policies import PromptPolicyError, get_active_policy, read_policy_text
    try:
        policy_text = read_policy_text(get_active_policy(db, request.app.state.crypto), request.app.state.crypto)
    except PromptPolicyError as exc:
        raise HTTPException(exc.status_code, exc.code) from None
    for purpose in ("test",):
        roles = getattr(payload, purpose)
        # Older clients save only Primary/Verifier. Preserve the optional role.
        for field in ("evidence_editor_enabled", "evidence_editor_profile_id"):
            if field not in roles.model_fields_set:
                setattr(roles, field, current["assignments"][purpose][field])
        previous = current["assignments"][purpose]
        if roles.evidence_editor_enabled and (not previous["evidence_editor_enabled"]
                or roles.evidence_editor_profile_id != previous["evidence_editor_profile_id"]):
            from ..services.candidate_configurations import require_legacy_editor_admission
            from ..services.analysis import AnalysisIngestError
            try:
                require_legacy_editor_admission()
            except AnalysisIngestError as exc:
                raise HTTPException(exc.status_code, exc.code) from None
        if not roles.evidence_editor_enabled:
            roles.evidence_editor_profile_id = None
        if (roles.verifier_profile_id or roles.evidence_editor_enabled) and not roles.primary_profile_id:
            raise HTTPException(422, "agent_primary_required")
        for role in ("primary_profile_id", "verifier_profile_id", "evidence_editor_profile_id"):
            identifier = getattr(roles, role)
            if identifier:
                profile = db.get(VLLMProfile, identifier)
                try:
                    validate_role_profile(db, profile)
                except TargetNotAllowedError as exc:
                    raise HTTPException(409, str(exc)) from None
                validate_profile_for_request(profile, request, db)
                if role != "evidence_editor_profile_id" and not has_input_budget(profile, policy_text):
                    raise HTTPException(422, "agent_context_budget_too_small")
                if profile.provider == "openai" and not payload.external_transfer_acknowledged:
                    raise HTTPException(422, "agent_external_transfer_acknowledgement_required")
                selected[purpose, role] = profile
    config = db.get(AgentConfiguration, 1)
    if config is None:
        config = AgentConfiguration(id=1, revision=0)
        db.add(config)
    for profile in db.scalars(select(VLLMProfile)):
        profile.is_test = False
    db.flush()  # Respect the existing partial unique Primary-role indexes.
    for purpose in ("test",):
        primary = selected.get((purpose, "primary_profile_id"))
        if primary:
            primary.is_test = True
        setattr(config, purpose + "_verifier_profile_id", getattr(payload, purpose).verifier_profile_id)
        setattr(config, purpose + "_evidence_editor_enabled", getattr(payload, purpose).evidence_editor_enabled)
        setattr(config, purpose + "_evidence_editor_profile_id", getattr(payload, purpose).evidence_editor_profile_id)
    config.revision += 1
    from ..services.change_events import record_change
    record_change(db, category="configuration", actor=admin.username or "admin", action="update_test_defaults",
        resource_type="agent_configuration", resource_id="test", before=current["assignments"]["test"], after=payload.test.model_dump())
    db.add(AccessAudit(actor_kind=admin.kind, actor_id=admin.username or "admin",
                       action="update_agent_configuration", resource_type="agent_configuration",
                       resource_id=str(config.revision)))
    db.commit()
    return configuration_document(db)
