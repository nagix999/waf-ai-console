"""Admin-only settings. There is deliberately no delete-now endpoint."""
from datetime import date, datetime
import hmac
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..time_display import as_kst
from ..database import get_db
from ..models import AccessAudit, Analysis, ProductionPromotion, RetentionDaily, RetentionRun, ServiceApiKey, utcnow
from ..security import Principal, require_scope
from ..services import retention
from ..services.feedback_queries import version_label
from ..services.retention_stats import archived_stats
from ..services.test_runs import read_snapshot, write_lock


def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/admin/retention", tags=["retention"], dependencies=[Depends(private)])
Db = Annotated[Session, Depends(get_db)]
Admin = Annotated[Principal, Depends(require_scope("admin"))]


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    revision: int = Field(ge=0)
    detail_days: int = Field(ge=1, le=3650)
    stats_days: int = Field(ge=1, le=3650)
    minute_kst: int = Field(ge=0, lt=1440)

    @model_validator(mode="after")
    def validate_period(self):
        if self.detail_days > self.stats_days:
            raise ValueError("retention_statistics_too_short")
        return self


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    policy: Policy
    confirmation: str | None = Field(default=None, max_length=4096)


def _iso(value):
    return as_kst(value).isoformat() if value else None


def _document(db):
    policy = retention.get_policy(db)
    history = db.scalars(select(RetentionRun).order_by(RetentionRun.id.desc()).limit(10))
    return {"policy": Policy.model_validate(policy, from_attributes=True).model_dump(),
            "next_due": _iso(policy.next_due),
            "stored": db.scalar(select(func.count()).select_from(Analysis).where(
                Analysis.analysis_purpose == "production")),
            "runs": [{"id": row.id, "status": row.status, "started_at": _iso(row.started_at),
                      "finished_at": _iso(row.finished_at), "removed": row.removed, "copies": row.copies,
                      "blocked": row.blocked, "expired_groups": row.expired_groups, "error_code": row.error_code}
                     for row in history]}


@router.get("")
def read_policy(db: Db, admin: Admin):
    read_snapshot(db)
    return _document(db)


def _preview(db, policy, now):
    if retention.get_policy(db).revision != policy.revision:
        raise HTTPException(409, "retention_policy_changed")
    return retention.preview(db, policy, retention.next_slot(now, policy.minute_kst))


def _signature(policy, preview, actor):
    return json.dumps([policy.model_dump(), preview, actor], sort_keys=True, separators=(",", ":"))


@router.post("/preview")
def preview_policy(policy: Policy, request: Request, db: Db, admin: Admin):
    read_snapshot(db)
    now = utcnow()
    preview = _preview(db, policy, now)
    token = request.app.state.crypto.encrypt_text(json.dumps(
        [now.timestamp(), _signature(policy, preview, admin.username)]))
    public = {k: v for k, v in preview.items() if k != "scope"}
    for key in ("scheduled_at", "cutoff"):
        public[key] = _iso(datetime.fromisoformat(public[key]))
    return {**public, "confirmation": token}


@router.put("")
def save_policy(change: Change, request: Request, db: Db, admin: Admin):
    policy, now = change.policy, utcnow()
    if policy.enabled:
        try:
            stamp, signed = json.loads(request.app.state.crypto.decrypt_text(change.confirmation or ""))
            if not 0 <= now.timestamp() - stamp < 600 or not isinstance(signed, str):
                raise ValueError()
        except (TypeError, ValueError, UnicodeError):
            raise HTTPException(409, "retention_preview_required") from None
        # Preview can be large. Keep it off the writer lane. This is approval
        # for a recurring schedule, not an immediate purge of a frozen ID list.
        read_snapshot(db)
        current = _preview(db, policy, now)
        if not hmac.compare_digest(signed, _signature(policy, current, admin.username)):
            raise HTTPException(409, "retention_preview_changed")
        db.rollback()
    write_lock(db)
    saved = retention.get_policy(db)
    if saved.revision != policy.revision:
        raise HTTPException(409, "retention_policy_changed")
    running = retention.last_run(db)
    if running and running.status == "running":
        if policy.enabled:
            raise HTTPException(409, "retention_already_running")
        running.status, running.finished_at = "stopped", now
    saved.revision += 1
    saved.enabled = policy.enabled
    saved.detail_days = policy.detail_days
    saved.stats_days = policy.stats_days
    saved.minute_kst = policy.minute_kst
    saved.next_due = retention.next_slot(now, policy.minute_kst) if saved.enabled else None
    saved.updated_at = now
    db.add(saved)
    db.add(AccessAudit(actor_kind=admin.kind, actor_id=admin.username or "admin",
        action="retention_schedule_enabled" if saved.enabled else "retention_schedule_disabled",
        resource_type="retention_policy", resource_id=str(saved.revision)))
    db.commit()
    read_snapshot(db)
    return _document(db)


@router.get("/statistics")
def statistics(db: Db, admin: Admin, date_from: date, date_to: date,
               key_id: str | None = Query(None, min_length=1, max_length=36),
               configuration_id: str | None = Query(None, min_length=1, max_length=36)):
    if not 0 <= (date_to - date_from).days < 3650:
        raise HTTPException(422, "invalid_statistics_range")
    read_snapshot(db)
    keys = [{"id": key, "name": name} for key, name in db.execute(select(
        ServiceApiKey.id, ServiceApiKey.name).where(ServiceApiKey.purpose == "production",
        ServiceApiKey.deleted_at.is_(None)).order_by(ServiceApiKey.name))]
    if key_id and not any(k["id"] == key_id for k in keys):
        raise HTTPException(404, "service_api_key_not_found")
    versions = [{"id": key, "name": version_label(rules, applied)}
                for key, rules, applied in db.execute(select(ProductionPromotion.id,
                    ProductionPromotion.snapshot_json["prompt"]["fixed_rules_version"].as_string(),
                    ProductionPromotion.created_at).where(ProductionPromotion.id.in_(
                        select(RetentionDaily.configuration_id))).order_by(ProductionPromotion.created_at.desc()))]
    result = archived_stats(db, date_from.isoformat(), date_to.isoformat(), key_id, configuration_id)
    # Feedback aggregates follow the same access audit policy as live feedback.
    db.rollback()
    db.add(AccessAudit(actor_kind=admin.kind, actor_id=admin.username or "admin",
        action="view_retention_statistics", resource_type="retention_daily", resource_id="filtered"))
    db.commit()
    return {**result, "keys": keys, "versions": versions}
