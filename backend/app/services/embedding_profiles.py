"""Manage verified internal endpoints for evidence embeddings."""

from dataclasses import replace
import hashlib
import json
import math
from urllib.parse import urlsplit

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..evidence_embedding_profile_schemas import EmbeddingProfileListResponse, EmbeddingProfileResponse
from ..models import AccessAudit, EvidenceEmbeddingProfile, InternalEgressTarget, TestConfigurationDefaults, utcnow
from . import bge_embedding_client as transport
from .change_events import metadata, record_change
from .concurrency import call_slot
from .internal_egress import lock_egress_mutation


_PROBE_TEXTS = ("테스트 문장입니다.", "This is a synthetic embedding check.")
ADMIN_EMBEDDING_SLOT_WAIT_SECONDS = 2
_AUDIT_FIELDS = ("name", "model_name", "threshold", "is_active", "revision", "verification_status")
_PROBE_ERRORS = transport.EMBEDDING_PROVIDER_ERROR_CODES | {
    "embedding_timeout", "embedding_response_invalid", "embedding_response_model_mismatch",
}


class EmbeddingProfileError(transport.EmbeddingConnectionError):
    def __init__(self, code: str, status_code: int = 409):
        super().__init__(code)
        self.status_code = status_code


def _profile(db, identifier, revision):
    row = db.get(EvidenceEmbeddingProfile, identifier, populate_existing=True)
    if row is None:
        raise EmbeddingProfileError("embedding_profile_not_found", 404)
    if row.revision != revision:
        raise EmbeddingProfileError("embedding_profile_changed")
    return row


def _secret(profile, crypto):
    if profile.api_key_ciphertext is None:
        return None
    try:
        return SecretStr(crypto.decrypt_text(profile.api_key_ciphertext))
    except (ValueError, TypeError):
        raise EmbeddingProfileError("embedding_profile_key_unavailable", 503) from None


def _fingerprint(db, profile, normalized_url):
    try:
        endpoint = urlsplit(normalized_url)
        host, port = endpoint.hostname, endpoint.port
    except ValueError:
        raise transport.EmbeddingConnectionError("embedding_target_not_allowed") from None
    target = db.execute(select(InternalEgressTarget.id, InternalEgressTarget.revision).where(
        InternalEgressTarget.ip_address == host, InternalEgressTarget.port == port,
    )).one_or_none()
    if target is None:
        raise transport.EmbeddingConnectionError("embedding_target_not_allowed")
    credential = hashlib.sha256((profile.api_key_ciphertext or "").encode()).hexdigest()
    document = [normalized_url, profile.model_name, credential, *target]
    return hashlib.sha256(json.dumps(document, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _bound_connection(db, profile, crypto):
    spec = transport.resolve_embedding_connection(
        db, base_url=profile.base_url, model=profile.model_name, threshold=profile.threshold,
        api_key=_secret(profile, crypto), profile_id=profile.id, profile_name=profile.name,
        profile_revision=profile.revision,
    )
    return spec, _fingerprint(db, profile, spec.base_url)


def _verified_connection(db, crypto, profile, *, expected_fingerprint=None):
    spec, fingerprint = _bound_connection(db, profile, crypto)
    if profile.verification_status != "verified" or profile.verification_fingerprint != fingerprint:
        raise transport.EmbeddingConnectionError("embedding_profile_not_verified")
    if expected_fingerprint is not None and fingerprint != expected_fingerprint:
        raise transport.EmbeddingConnectionError("embedding_profile_changed")
    return replace(spec, profile_fingerprint=fingerprint)


def resolve_embedding_profile(db, crypto, identifier, *, expected_fingerprint=None) -> transport.EmbeddingConnection:
    profile = db.get(EvidenceEmbeddingProfile, identifier, populate_existing=True)
    if profile is None:
        raise EmbeddingProfileError("embedding_profile_not_found", 404)
    return _verified_connection(db, crypto, profile, expected_fingerprint=expected_fingerprint)


def resolve_active_embedding_profile(db, crypto) -> transport.EmbeddingConnection:
    """The legacy Test comparison selection remains available for past runs."""
    profile = db.scalar(select(EvidenceEmbeddingProfile).where(EvidenceEmbeddingProfile.is_active.is_(True))
                        .execution_options(populate_existing=True))
    if profile is None:
        raise transport.EmbeddingConnectionError("embedding_not_configured")
    return _verified_connection(db, crypto, profile)


def _require_not_approved(db, profile):
    from .prompt_snapshots import approved_production_record

    record = approved_production_record(db)
    editor = record.snapshot_json.get("evidence_editor", {}) if record else {}
    if editor.get("method") == "embedding" and editor.get("profile_id") == profile.id:
        raise EmbeddingProfileError("embedding_profile_in_production")


def _response(db, row):
    status, error = row.verification_status, row.verification_error
    if status == "verified":
        try:
            if row.verification_fingerprint != _fingerprint(db, row, row.base_url):
                status, error = "unverified", "embedding_profile_not_verified"
        except transport.EmbeddingConnectionError as exc:
            status, error = "unverified", exc.code
    return EmbeddingProfileResponse(
        id=row.id, name=row.name, base_url=row.base_url, model_name=row.model_name,
        threshold=row.threshold, has_api_key=row.api_key_ciphertext is not None,
        is_active=row.is_active, revision=row.revision, verification_status=status,
        verification_error=error, last_verified_at=row.last_verified_at,
        created_at=row.created_at, updated_at=row.updated_at,
    )


def list_profiles(db):
    rows = db.scalars(select(EvidenceEmbeddingProfile).order_by(EvidenceEmbeddingProfile.name,
                                                              EvidenceEmbeddingProfile.id)).all()
    return EmbeddingProfileListResponse(items=[_response(db, row) for row in rows],
        active_profile_id=next((row.id for row in rows if row.is_active), None))


def _audit(db, actor, action, identifier, *, before=None, after=None):
    db.add(AccessAudit(actor_kind=actor.kind, actor_id=actor.username or "unknown",
        action=action, resource_type="evidence_embedding_profile", resource_id=identifier))
    record_change(db, category="configuration", actor=actor.username or "unknown", action=action,
        resource_type="evidence_embedding_profile", resource_id=identifier, before=before, after=after)


def _save(db, actor, action, row, before=None):
    db.flush()
    result = _response(db, row)
    _audit(db, actor, action, row.id, before=before, after=metadata(row, _AUDIT_FIELDS))
    db.commit()
    return result


def _store_key(row, key, crypto):
    row.api_key_ciphertext = crypto.encrypt_text(key.get_secret_value()) if key is not None else None
    row.encryption_key_version = crypto.key_version if key is not None else None


def _clear_verification(row):
    row.is_active = False
    row.verification_status = "unverified"
    row.verification_fingerprint = None
    row.verification_error = None
    row.last_verified_at = None


def create_profile(db, crypto, payload, actor):
    lock_egress_mutation(db)
    spec = transport.resolve_embedding_connection(db, base_url=payload.base_url, model=payload.model_name,
                                                   threshold=payload.threshold, api_key=payload.api_key)
    row = EvidenceEmbeddingProfile(name=payload.name, base_url=spec.base_url, model_name=spec.model,
                                   threshold=spec.threshold)
    _store_key(row, spec.api_key, crypto)
    db.add(row)
    return _save(db, actor, "create_evidence_embedding_profile", row)


def update_profile(db, crypto, identifier, payload, actor):
    lock_egress_mutation(db)
    row = _profile(db, identifier, payload.expected_revision)
    before = metadata(row, _AUDIT_FIELDS)
    fields = payload.model_fields_set
    model = payload.model_name if "model_name" in fields else row.model_name
    threshold = payload.threshold if "threshold" in fields else row.threshold
    endpoint = row.base_url
    if "base_url" in fields:
        endpoint = transport.resolve_embedding_connection(db, base_url=payload.base_url, model=model).base_url
        if endpoint != row.base_url and row.api_key_ciphertext is not None and "api_key" not in fields:
            raise EmbeddingProfileError("embedding_profile_secret_update_required", 422)
    key_changed = "api_key" in fields and (row.api_key_ciphertext is not None or payload.api_key is not None)
    changed = key_changed or (endpoint, model) != (row.base_url, row.model_name)
    if changed:
        _require_not_approved(db, row)
        row.base_url, row.model_name = endpoint, model
        if key_changed:
            _store_key(row, payload.api_key, crypto)
        _clear_verification(row)
    threshold_changed = row.threshold != threshold
    if threshold_changed:
        row.threshold = threshold
    name_changed = "name" in fields and row.name != payload.name
    if name_changed:
        row.name = payload.name
    if not changed and not name_changed and not threshold_changed:
        return _response(db, row)
    row.revision += 1
    return _save(db, actor, "update_evidence_embedding_profile", row, before)


def _check_probe_vectors(vectors):
    if not isinstance(vectors, list) or len(vectors) != len(_PROBE_TEXTS):
        raise transport.EmbeddingConnectionError("embedding_response_invalid")
    for vector in vectors:
        if (not isinstance(vector, list) or len(vector) != transport.EMBEDDING_DIMENSIONS
                or not any(vector) or not all(type(value) in {int, float} and math.isfinite(value) for value in vector)):
            raise transport.EmbeddingConnectionError("embedding_response_invalid")


async def verify_profile(db, crypto, identifier, revision, actor):
    lock_egress_mutation(db)
    row = _profile(db, identifier, revision)
    spec, fingerprint = _bound_connection(db, row, crypto)
    _audit(db, actor, "request_evidence_embedding_verification", identifier)
    db.commit()
    engine = db.get_bind()

    def check_connection():
        with Session(engine) as check_db:
            _, live_fingerprint = _bound_connection(check_db, _profile(check_db, identifier, revision), crypto)
            if live_fingerprint != fingerprint:
                raise EmbeddingProfileError("embedding_profile_changed")

    error = None
    try:
        async with call_slot(engine, spec, check_connection,
                             timeout_seconds=transport.EMBEDDING_TIMEOUT_SECONDS + 2,
                             wait_timeout_seconds=ADMIN_EMBEDDING_SLOT_WAIT_SECONDS):
            _check_probe_vectors(await transport.embed_texts(spec, list(_PROBE_TEXTS)))
    except TimeoutError:
        raise EmbeddingProfileError("embedding_profile_busy") from None
    except EmbeddingProfileError:
        raise
    except transport.EmbeddingConnectionError as exc:
        error = exc.code if exc.code in _PROBE_ERRORS else "embedding_call_failed"
    except OverflowError:
        error = "embedding_response_invalid"

    lock_egress_mutation(db)
    row = _profile(db, identifier, revision)
    _, current = _bound_connection(db, row, crypto)
    if current != fingerprint:
        raise EmbeddingProfileError("embedding_profile_changed")
    before = metadata(row, _AUDIT_FIELDS)
    row.is_active = row.is_active and error is None and row.verification_fingerprint == fingerprint
    row.verification_status = "verified" if error is None else "failed"
    row.verification_fingerprint = fingerprint if error is None else None
    row.verification_error = error
    row.last_verified_at = utcnow() if error is None else None
    row.revision += 1
    return _save(db, actor, "verify_evidence_embedding_profile", row, before)


def set_profile_active(db, crypto, identifier, revision, actor, *, active):
    lock_egress_mutation(db)
    row = _profile(db, identifier, revision)
    if active:
        if row.verification_status != "verified":
            raise EmbeddingProfileError("embedding_profile_not_verified")
        _, fingerprint = _bound_connection(db, row, crypto)
        if row.verification_fingerprint != fingerprint:
            raise EmbeddingProfileError("embedding_profile_not_verified")
        previous = db.scalar(select(EvidenceEmbeddingProfile).where(
            EvidenceEmbeddingProfile.is_active.is_(True), EvidenceEmbeddingProfile.id != identifier,
        ))
        if previous is not None:
            before = metadata(previous, _AUDIT_FIELDS)
            previous.is_active = False
            previous.revision += 1
            _audit(db, actor, "deactivate_evidence_embedding_profile", previous.id, before=before,
                   after=metadata(previous, _AUDIT_FIELDS))
            db.flush()  # Release the partial unique slot before assigning the new profile.
    if row.is_active == active:
        return _response(db, row)
    before = metadata(row, _AUDIT_FIELDS)
    row.is_active = active
    row.revision += 1
    action = "activate_evidence_embedding_profile" if active else "deactivate_evidence_embedding_profile"
    return _save(db, actor, action, row, before)


def delete_profile(db, identifier, revision, actor):
    lock_egress_mutation(db)
    row = _profile(db, identifier, revision)
    _require_not_approved(db, row)
    defaults = db.get(TestConfigurationDefaults, 1)
    if defaults is not None and defaults.evidence_embedding_profile_id == identifier:
        raise EmbeddingProfileError("embedding_profile_in_test_defaults")
    _audit(db, actor, "delete_evidence_embedding_profile", identifier, before=metadata(row, _AUDIT_FIELDS))
    db.delete(row)
    db.commit()
