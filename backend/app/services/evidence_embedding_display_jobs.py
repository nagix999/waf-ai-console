"""Pinned embedding jobs and a compatibility boundary for earlier display jobs."""

import asyncio
from datetime import timezone
import hashlib
import hmac
import json
from pathlib import Path
from time import monotonic
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, select, update

from ..agent.evidence_relations import VERSION as LEGACY_RELATIONS_VERSION
from ..agent.evidence_relations_v238 import VERSION as RELATIONS_VERSION
from ..candidate_schemas import DEFAULT_EMBEDDING_THRESHOLD
from ..models import Analysis, EvidenceDisplayJob, utcnow
from ..result_contracts import validate_new_result
from . import bge_embedding_client as transport
from . import evidence_display_jobs_v4 as legacy
from .concurrency import call_slot
from .evidence_display_plan_v3 import build_display_plan, source_hash, validate_display_plan
from .evidence_embedding_comparison import EvidenceEmbeddingComparisonError, compare_evidence_embeddings, eligible_pairs
from .evidence_embedding_grouping import group_scored_evidence


VERSION = "evidence-display-embedding-v1"
_FILES = ("evidence_embedding_display_jobs.py", "evidence_embedding_grouping.py",
          "evidence_embedding_comparison.py", "evidence_display_plan_v3.py", "core_evidence_v4.py",
          "../core_result_contracts_v2.py", "../agent/evidence_relations_v238.py", "bge_embedding_client.py")
_UNSET = object()


def implementation_hash():
    root = Path(__file__).parent
    try:
        hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in _FILES}
    except OSError:
        raise ValueError("display_editor_implementation_unavailable") from None
    content = json.dumps({"version": VERSION, "files": hashes}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


class EmbeddingDisplaySnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    version: Literal["evidence-display-embedding-v1"] = VERSION
    profile_id: str = Field(min_length=1, max_length=36)
    profile_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_name: str = Field(min_length=1, max_length=120)
    model_name: str = Field(min_length=1, max_length=256)
    threshold: float = Field(ge=0, le=1, allow_inf_nan=False)
    implementation_hash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def verify_implementation(self):
        if not hmac.compare_digest(self.implementation_hash, implementation_hash()):
            raise ValueError("display_editor_snapshot_invalid")
        return self


def capture_embedding_profile(db, crypto, profile_id, threshold=DEFAULT_EMBEDDING_THRESHOLD):
    from .embedding_profiles import resolve_embedding_profile
    connection = resolve_embedding_profile(db, crypto, profile_id)
    return EmbeddingDisplaySnapshot(profile_id=profile_id, profile_name=connection.profile_name,
        profile_fingerprint=connection.profile_fingerprint, model_name=connection.model,
        threshold=threshold, implementation_hash=implementation_hash())


def resolve_pinned_embedding(db, crypto, snapshot):
    from .embedding_profiles import resolve_embedding_profile
    connection = resolve_embedding_profile(db, crypto, snapshot.profile_id,
                                           expected_fingerprint=snapshot.profile_fingerprint)
    if connection.model != snapshot.model_name:
        raise transport.EmbeddingConnectionError("embedding_profile_changed")
    return connection


def _read_snapshot_document(crypto, ciphertext):
    try:
        snapshot = json.loads(crypto.decrypt_text(ciphertext))
        if isinstance(snapshot, dict):
            return snapshot
    except (ValueError, TypeError, UnicodeError):
        pass
    raise ValueError("display_editor_snapshot_invalid")


def load_snapshot(crypto, ciphertext):
    document = _read_snapshot_document(crypto, ciphertext)
    if document.get("version") == VERSION:
        return EmbeddingDisplaySnapshot.model_validate(document)
    return legacy.DisplayEditorSnapshot.model_validate(document)


def editor_metadata(snapshot):
    if not isinstance(snapshot, EmbeddingDisplaySnapshot):
        return legacy.editor_metadata(snapshot)
    return {"enabled": True, "method": "embedding", "version": snapshot.version,
            "profile_id": snapshot.profile_id, "profile_fingerprint": snapshot.profile_fingerprint,
            "threshold": snapshot.threshold, "implementation_hash": snapshot.implementation_hash}


def _job_for(db, analysis):
    return db.scalar(select(EvidenceDisplayJob).where(EvidenceDisplayJob.analysis_id == analysis.id))


def pin_job(db, crypto, analysis, snapshot):
    if not isinstance(snapshot, EmbeddingDisplaySnapshot):
        return legacy.pin_job(db, crypto, analysis, snapshot)
    if analysis.model_test_run_id:
        return None
    selected = EmbeddingDisplaySnapshot.model_validate(snapshot.model_dump())
    db.flush()
    existing = _job_for(db, analysis)
    if existing:
        if load_snapshot(crypto, existing.snapshot_ciphertext) != selected:
            raise ValueError("display_editor_snapshot_conflict")
        return existing
    job = EvidenceDisplayJob(analysis_id=analysis.id,
        snapshot_ciphertext=crypto.encrypt_text(selected.model_dump_json()),
        encryption_key_version=crypto.key_version, status="pending", metadata_json={})
    db.add(job)
    db.flush()
    return job


def copy_job(db, crypto, original, child):
    job = _job_for(db, original)
    if job is None:
        return None
    copied = pin_job(db, crypto, child, load_snapshot(crypto, job.snapshot_ciphertext))
    if copied is not None:
        copied.snapshot_ciphertext = job.snapshot_ciphertext
    return copied


def _embedding_relations(relations):
    # Historical relations are already validated under their original contract.
    if isinstance(relations, dict) and relations.get("version") == LEGACY_RELATIONS_VERSION:
        return {**relations, "version": RELATIONS_VERSION}
    return relations


def _read_plan(crypto, analysis, job, relations):
    result = analysis.result_json
    if job.source_hash != source_hash(result, relations):
        raise ValueError("display_source_changed")
    saved = json.loads(crypto.decrypt_text(job.output_ciphertext))
    return validate_display_plan(result, relations, saved["plan"]), saved["comparison"]


def _is_embedding_job(crypto, job):
    return job is not None and _read_snapshot_document(crypto, job.snapshot_ciphertext).get("version") == VERSION


def get_display_view(db, crypto, analysis, *, relations=_UNSET, job=_UNSET):
    if job is _UNSET:
        job = _job_for(db, analysis)
    if relations is _UNSET:
        from .evidence_display_access import read_evidence_relations
        relations = read_evidence_relations(db, crypto, analysis)
    try:
        is_embedding = _is_embedding_job(crypto, job)
    except ValueError:
        is_embedding = False  # The historical reader also handles corrupt pins fail closed.
    if not is_embedding:
        return legacy.get_display_view(db, crypto, analysis, relations=relations, job=job)

    relations = _embedding_relations(relations)
    numbers = {"source_count", "group_count", "model_called", "duration_ms", "compared_pair_count",
               "merged_pair_count", "returned_count", "aliased_count", "issue_reference_reduction",
               "required_dependency_count", "projection_fallback"}
    metadata = {key: value for key, value in (job.metadata_json or {}).items()
                if key in numbers and isinstance(value, (int, bool))}
    metadata["method"] = "embedding"
    status = job.status if job.status in {"pending", "running", "completed", "skipped"} else "fallback"
    if job.error_code:
        metadata["reason"] = _failure_code(ValueError(job.error_code))
    try:
        snapshot = load_snapshot(crypto, job.snapshot_ciphertext)
        metadata["threshold"] = snapshot.threshold
        if status in {"completed", "skipped"}:
            plan, _ = _read_plan(crypto, analysis, job, relations)
        else:
            plan = legacy._fallback(analysis.result_json, relations,
                status="fallback" if status == "fallback" else "pending",
                reason="job_failed" if status == "fallback" else "job_pending")
    except (ValueError, TypeError, KeyError, UnicodeError):
        status = "fallback"
        plan = legacy._fallback(analysis.result_json, relations, reason="display_plan_invalid")
    return {"version": legacy.VIEW_VERSION, "status": status, "plan": plan,
            "relations": relations, "metadata": metadata}


def get_display_views(db, crypto, analyses, relations_by_id):
    jobs = {row.analysis_id: row for row in db.scalars(select(EvidenceDisplayJob).where(
        EvidenceDisplayJob.analysis_id.in_([row.id for row in analyses])))} if analyses else {}
    return {row.id: get_display_view(db, crypto, row, relations=relations_by_id.get(row.id), job=jobs.get(row.id))
            for row in analyses}


def read_embedding_result(db, crypto, analysis, *, relations=_UNSET):
    job = _job_for(db, analysis)
    if not _is_embedding_job(crypto, job):
        return None
    snapshot = load_snapshot(crypto, job.snapshot_ciphertext)
    completed_at = job.completed_at.replace(tzinfo=timezone.utc) if job.completed_at else None
    base = {"status": job.status, "threshold": snapshot.threshold, "model": snapshot.model_name,
            "profile_name": snapshot.profile_name, "completed_at": completed_at,
            "duration_ms": (job.metadata_json or {}).get("duration_ms"), "merged_pairs": set(), "comparisons": []}
    if job.status not in {"completed", "skipped"}:
        return base
    if relations is _UNSET:
        from .evidence_display_access import read_evidence_relations
        relations = read_evidence_relations(db, crypto, analysis)
    plan, comparison = _read_plan(crypto, analysis, job, _embedding_relations(relations))
    indexed = {item["evidence_id"]: {origin["role"] for origin in item["origins"]}
               for item in analysis.result_json["evidence"]}
    merged = set()
    for group in plan["groups"]:
        if len(group["member_ids"]) == 2:
            left, right = group["member_ids"]
            merged.add((left, right) if indexed[left] == {"primary"} else (right, left))
    return {**base, **comparison, "merged_pairs": merged}


def qualification(db, run, crypto=None):
    if not run.display_editor_snapshot_ciphertext:
        return legacy.qualification(db, run, crypto)
    declared = (run.configuration_snapshot_json or {}).get("evidence_editor", {}).get("version")
    snapshot = load_snapshot(crypto, run.display_editor_snapshot_ciphertext) if crypto else None
    if (snapshot.version if snapshot else declared) != VERSION:
        return legacy.qualification(db, run, crypto)
    from .test_attempts import test_attempts
    _, current = test_attempts(run.id)
    rows = list(db.execute(select(Analysis, EvidenceDisplayJob).join(current,
        current.c.analysis_id == Analysis.id).outerjoin(EvidenceDisplayJob,
        EvidenceDisplayJob.analysis_id == Analysis.id)))
    pending, failed = False, 0
    for analysis, job in rows:
        if analysis.status != "completed":
            failed += int(analysis.status in {"failed", "canceled"})
            pending |= analysis.status in {"pending", "processing"}
        elif job is not None and job.status in {"pending", "running"}:
            pending = True
        elif (job is None or job.status not in {"completed", "skipped"}
              or (job.metadata_json or {}).get("projection_fallback") is not False):
            failed += 1
        elif crypto:
            try:
                if load_snapshot(crypto, job.snapshot_ciphertext) != snapshot:
                    raise ValueError()
                view = get_display_view(db, crypto, analysis, job=job)
                if view["status"] not in {"completed", "skipped"} or legacy._projection_metrics(
                        analysis.result_json, view["relations"], view["plan"], view["status"])["projection_fallback"]:
                    raise ValueError()
            except (ValueError, TypeError, KeyError):
                failed += 1
    return {"required": True, "ready": bool(rows) and not pending and failed == 0,
            "pending": pending, "failed": failed}


def _failure_code(exc):
    code = getattr(exc, "code", None) or (exc.args[0] if len(exc.args) == 1 else None)
    if not isinstance(code, str):
        return legacy._safe_failure_code(exc)
    if code in {"analysis_not_completed", "display_lease_expired"}:
        return code
    if code == "embedding_timeout":
        return "display_timeout"
    if code == "embedding_target_not_allowed":
        return "display_egress_blocked"
    if code.startswith("embedding_profile_"):
        return "display_profile_unavailable"
    if code in {"embedding_response_invalid", "embedding_response_model_mismatch", "evidence_embedding_vectors_invalid"}:
        return "display_output_invalid"
    if code in transport.EMBEDDING_PROVIDER_ERROR_CODES or code == "evidence_embedding_call_failed":
        return "display_call_failed"
    return legacy._safe_failure_code(exc)


claim_next = legacy.claim_next


def process_job(session_factory, crypto, identifier, owner, *, stop=None):
    with session_factory() as db:
        job = db.get(EvidenceDisplayJob, identifier)
        try:
            is_embedding = job is not None and job.status == "running" and job.lease_owner == owner and _is_embedding_job(crypto, job)
        except ValueError:
            is_embedding = False
    if not is_embedding:
        return legacy.process_job(session_factory, crypto, identifier, owner, stop=stop)
    _process_embedding_job(session_factory, crypto, identifier, owner, stop=stop)


def _process_embedding_job(session_factory, crypto, identifier, owner, *, stop=None):
    from .evidence_display_access import read_evidence_relations
    from .official_evaluations import finalize_for_analysis
    from .test_runs import analysis_test_run

    def owned_lease():
        return and_(EvidenceDisplayJob.id == identifier, EvidenceDisplayJob.status == "running",
                    EvidenceDisplayJob.lease_owner == owner, EvidenceDisplayJob.lease_expires_at > utcnow())

    def check(*, admission=False):
        if admission and stop is not None and stop.is_set():
            raise ValueError("display_worker_stopping")
        with session_factory() as db:
            current = db.scalar(select(EvidenceDisplayJob).where(owned_lease()))
            if current is None:
                raise ValueError("display_lease_lost")
            analysis = db.get(Analysis, current.analysis_id)
            if analysis is None or analysis.status != "completed":
                raise ValueError("display_source_unavailable")
            if analysis.analysis_purpose == "test":
                run = analysis_test_run(db, analysis)
                if run is not None and run.stopped_at is not None:
                    raise ValueError("display_test_stopped")
            return resolve_pinned_embedding(db, crypto, snapshot) if admission else None

    def update_job(db, **values):
        if db.execute(update(EvidenceDisplayJob).execution_options(synchronize_session=False)
                      .where(owned_lease()).values(**values)).rowcount != 1:
            raise ValueError("display_lease_lost")
        db.commit()

    started, model_called = monotonic(), False
    with session_factory() as db:
        job = db.scalar(select(EvidenceDisplayJob).where(owned_lease()))
        if job is None:
            return
        analysis_id = job.analysis_id
        try:
            snapshot = load_snapshot(crypto, job.snapshot_ciphertext)
            if job.input_ciphertext is not None:
                raise ValueError("display_input_already_dispatched")
            analysis = db.get(Analysis, analysis_id)
            if analysis is None or analysis.status != "completed":
                raise ValueError("display_source_unavailable")
            result = validate_new_result(analysis.result_json)
            relations = _embedding_relations(read_evidence_relations(db, crypto, analysis))
            binding = source_hash(result, relations)
            pairs = eligible_pairs(result, relations)
            encrypted_input = crypto.encrypt_text(json.dumps({"pairs": [
                {"primary_evidence_id": pair.primary_id, "verifier_evidence_id": pair.verifier_id,
                 "linked_context_differs": pair.linked_context_differs} for pair in pairs]}, separators=(",", ":")))
            update_job(db, input_ciphertext=encrypted_input, source_hash=binding)
            engine = db.get_bind()

            async def embed(texts):
                nonlocal model_called
                # Revalidate the verified endpoint and live egress immediately
                # before dispatch, including after waiting for a shared slot.
                try:
                    connection = check(admission=True)
                    async with call_slot(engine, connection, lambda: check(admission=True),
                                         timeout_seconds=transport.EMBEDDING_TIMEOUT_SECONDS + 2):
                        connection = check(admission=True)
                        update_job(db, metadata_json={"model_called": True})
                        model_called = True
                        return await transport.embed_texts(connection, texts)
                except (ValueError, TimeoutError) as exc:
                    raise EvidenceEmbeddingComparisonError(_failure_code(exc)) from None

            async def score():
                return await asyncio.wait_for(compare_evidence_embeddings(result, relations=relations,
                    threshold=snapshot.threshold, embed=embed), timeout=90)

            comparison = asyncio.run(score())
            status = comparison["status"]
            groups = group_scored_evidence(result["evidence"], comparison["comparisons"])
            plan = build_display_plan(result, relations, groups=groups, status=status)
            check()
            db.expire_all()
            live = db.get(Analysis, analysis_id)
            if binding != source_hash(live.result_json, _embedding_relations(read_evidence_relations(db, crypto, live))):
                raise ValueError("display_source_changed")
            output = crypto.encrypt_text(json.dumps({"plan": plan, "comparison": comparison},
                ensure_ascii=False, allow_nan=False, separators=(",", ":")))
            metadata = {"source_count": len(result["evidence"]), "group_count": len(groups),
                "model_called": model_called, "compared_pair_count": len(comparison["comparisons"]),
                "merged_pair_count": len(result["evidence"]) - len(groups),
                **legacy._projection_metrics(result, relations, plan, status),
                "duration_ms": round((monotonic() - started) * 1000)}
            update_job(db, output_ciphertext=output, status=status, error_code=None, metadata_json=metadata,
                       completed_at=utcnow(), lease_owner=None, lease_expires_at=None)
        except Exception as exc:
            db.rollback()
            db.execute(update(EvidenceDisplayJob).execution_options(synchronize_session=False).where(owned_lease()).values(
                status="failed", error_code=_failure_code(exc), completed_at=utcnow(),
                lease_owner=None, lease_expires_at=None,
                metadata_json={"model_called": model_called, "duration_ms": round((monotonic() - started) * 1000)}))
            db.commit()
    finalize_for_analysis(session_factory, analysis_id)
