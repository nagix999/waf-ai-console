"""Explicit test candidates and content-free fingerprints of frozen settings."""
import hashlib
import hmac
import json

from ..candidate_schemas import DEFAULT_EMBEDDING_THRESHOLD
from ..models import TestConfigurationDefaults, TestRun, VLLMProfile
from .agent_configuration import has_input_budget, validate_role_profile
from .analysis import AnalysisIngestError
from .bge_embedding_client import EmbeddingConnectionError
from .evidence_editor import EditorSnapshot
from .input_schemas import read_schema_snapshot
from .prompt_policies import get_policy_version, read_policy_text
from .prompt_snapshots import SIGNATURE_SNAPSHOT_RULES, load_analysis_prompt
from .parser_versions import parser_metadata, read_parser_snapshot
from .signature_explanations import read_snapshot as read_explanations, metadata as explanation_metadata, event_snapshot


def resolve_profiles(db, crypto, candidate):
    if candidate.evidence_editor_enabled:
        require_legacy_editor_admission()
    primary = validate_role_profile(db, db.get(VLLMProfile, candidate.primary_profile_id))
    verifier = validate_role_profile(db, db.get(VLLMProfile, candidate.verifier_profile_id or primary.id))
    editor = validate_role_profile(db, db.get(VLLMProfile, candidate.evidence_editor_profile_id or primary.id)) if candidate.evidence_editor_enabled else None
    policy = read_policy_text(get_policy_version(db, candidate.prompt_policy_version_id), crypto)
    # The editor uses its own small, separately captured instructions.
    if any(not has_input_budget(profile, policy) for profile in (primary, verifier)):
        raise AnalysisIngestError("agent_context_budget_too_small", 422)
    if candidate.evidence_embedding_profile_id is not None:
        display = capture_candidate_embedding(db, crypto, candidate.evidence_embedding_profile_id,
                                              candidate.evidence_embedding_threshold)
        return primary, verifier, display
    from .evidence_display_jobs_v4 import capture_display_profile
    return primary, verifier, capture_display_profile(editor) if editor else None


def require_legacy_editor_admission():
    raise AnalysisIngestError("candidate_llm_editor_retired", 422)


def capture_candidate_embedding(db, crypto, profile_id, threshold, *, version=None):
    from .evidence_embedding_display_jobs_v2 import capture_embedding_profile

    try:
        return capture_embedding_profile(db, crypto, profile_id,
            DEFAULT_EMBEDDING_THRESHOLD if threshold is None else threshold, version=version)
    except EmbeddingConnectionError as exc:
        raise AnalysisIngestError(exc.code, getattr(exc, "status_code", 422)) from None


def select_display_for_purpose(db, crypto, purpose):
    if purpose == "test":
        defaults = db.get(TestConfigurationDefaults, 1, populate_existing=True)
        if defaults is not None and defaults.evidence_embedding_profile_id is not None:
            return capture_candidate_embedding(db, crypto, defaults.evidence_embedding_profile_id,
                                               defaults.evidence_embedding_threshold)
        return None

    from .evidence_display_jobs_v4 import capture_for_purpose as capture_legacy
    from .evidence_embedding_display_jobs_v2 import EmbeddingDisplaySnapshot, editor_metadata, load_snapshot
    from .prompt_snapshots import approved_production_record

    record = approved_production_record(db)
    expected = record.snapshot_json.get("evidence_editor", {}) if record else {}
    if expected.get("method") != "embedding":
        return capture_legacy(db, crypto, purpose)
    if record.configuration_hash != configuration_digest(record.snapshot_json):
        raise ValueError("display_editor_approval_invalid")
    run = db.get(TestRun, record.source_test_run_id) if record.source_test_run_id else None
    if run is None or not run.display_editor_snapshot_ciphertext:
        raise ValueError("display_editor_approval_invalid")
    selected = load_snapshot(crypto, run.display_editor_snapshot_ciphertext)
    if not isinstance(selected, EmbeddingDisplaySnapshot) or editor_metadata(selected) != expected:
        raise ValueError("display_editor_approval_invalid")
    return selected


def configuration_digest(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def snapshot_from_run(run, crypto, *, include_parser=None):
    """Use the queued instructions, never the currently deployed prompt code."""
    prompt = load_analysis_prompt(run, crypto)
    schema = read_schema_snapshot(crypto, run)
    editor = EditorSnapshot.model_validate_json(crypto.decrypt_text(run.evidence_editor_snapshot_ciphertext)) if run.evidence_editor_snapshot_ciphertext else None
    from .evidence_embedding_display_jobs_v2 import load_snapshot, editor_metadata
    display_ciphertext = getattr(run, "display_editor_snapshot_ciphertext", None)
    display = load_snapshot(crypto, display_ciphertext) if display_ciphertext else None
    if editor and display:
        raise ValueError("candidate_editor_snapshot_ambiguous")
    verifier = run.profile_metadata["verifier_profile"]
    if include_parser is None:
        stored = run.configuration_snapshot_json
        include_parser = not (isinstance(stored, dict) and stored.get("schema_version") == 1)
    if prompt.evidence_pipeline is not None:
        include_parser = True
    snapshot = {
        "schema_version": 2 if include_parser else 1,
        "primary": {"profile_id": run.profile_id, "profile_fingerprint": run.profile_fingerprint},
        "verifier": {"profile_id": verifier["model_profile_id"], "profile_fingerprint": verifier["profile_fingerprint"]},
        "evidence_editor": {"enabled": editor is not None, "profile_id": editor.profile_id if editor else None,
            "profile_fingerprint": editor.profile_fingerprint if editor else None,
            "version": editor.version if editor else None, "instructions_hash": editor.instructions_hash if editor else None},
        "prompt": {"policy_version_id": prompt.policy_version_id, "policy_hash": prompt.policy_hash,
            "prompt_version": prompt.prompt_version, "fixed_rules_version": prompt.fixed_rules_version,
            "fixed_rules_hash": prompt.fixed_rules_hash, "instructions_hash": prompt.instructions_hash,
            "reserved_tokens": prompt.reserved_tokens},
        "input_schema": {"version_id": schema["version_id"], "content_hash": schema["content_hash"]},
        "verifier_confidence_threshold": run.profile_metadata["verifier_confidence_threshold"],
    }
    if include_parser:
        snapshot["parser"] = parser_metadata(read_parser_snapshot(crypto, run))
    if prompt.evidence_pipeline is not None:
        snapshot["schema_version"] = 3
        snapshot["evidence_pipeline"] = prompt.evidence_pipeline
    if display:
        snapshot["evidence_editor"] = editor_metadata(display)
    explanations = read_explanations(crypto, run,
        allow_legacy=prompt.fixed_rules_version not in SIGNATURE_SNAPSHOT_RULES)
    if prompt.fixed_rules_version in SIGNATURE_SNAPSHOT_RULES:
        snapshot["schema_version"] = 4
        snapshot["signature_explanations"] = explanation_metadata(explanations)
    elif explanations["version_id"] is not None:
        raise ValueError("signature_explanation_requires_current_instructions")
    return snapshot


def pin_configuration(run, crypto):
    if run.execution_mode != "moduagent":
        return  # Stub runs must never look like a tested model configuration.
    run.configuration_snapshot_json = snapshot_from_run(run, crypto)
    run.configuration_hash = configuration_digest(run.configuration_snapshot_json)


def verify_configuration(run, crypto, analysis=None):
    """Used before execution and later by promotion; no incomplete snapshots."""
    try:
        if run.execution_mode != "moduagent" or not run.configuration_hash or not isinstance(run.configuration_snapshot_json, dict):
            raise ValueError()
        actual = snapshot_from_run(run, crypto)
        if actual["schema_version"] == 1 and read_parser_snapshot(crypto, run)["version_id"] != "generic-http-v3":
            raise ValueError()
        if actual != run.configuration_snapshot_json or not hmac.compare_digest(configuration_digest(actual), run.configuration_hash):
            raise ValueError()
        if analysis is not None:
            # Check membership's actual queued snapshots too, not only the run
            # header. A valid but different saved policy must not be attributed
            # to this candidate during a later official evaluation.
            queued_prompt = load_analysis_prompt(analysis, crypto)
            run_prompt = load_analysis_prompt(run, crypto)
            if queued_prompt.model_dump(exclude={"selection_origin"}) != run_prompt.model_dump(exclude={"selection_origin"}):
                raise ValueError()
            queued_schema = read_schema_snapshot(crypto, analysis)
            if any(queued_schema[key] != actual["input_schema"][key] for key in ("version_id", "content_hash")):
                raise ValueError()
            queued_parser = parser_metadata(read_parser_snapshot(crypto, analysis))
            run_parser = parser_metadata(read_parser_snapshot(crypto, run))
            if queued_parser != run_parser:
                raise ValueError()
            run_explanations = read_explanations(crypto, run,
                allow_legacy=run_prompt.fixed_rules_version not in SIGNATURE_SNAPSHOT_RULES)
            queued_explanations = read_explanations(crypto, analysis,
                allow_legacy=run_prompt.fixed_rules_version not in SIGNATURE_SNAPSHOT_RULES)
            expected_explanations = event_snapshot(run_explanations, analysis.waf_vendor, analysis.signature)
            if run_prompt.fixed_rules_version in SIGNATURE_SNAPSHOT_RULES:
                if queued_explanations != expected_explanations:
                    raise ValueError()
            elif queued_explanations["version_id"] is not None:
                raise ValueError()
            if run.display_editor_snapshot_ciphertext:
                from .evidence_embedding_display_jobs_v2 import load_snapshot
                from ..models import EvidenceDisplayJob
                display_job = analysis.__dict__.get("_display_admission_job")
                if display_job is None:
                    from sqlalchemy import select
                    from sqlalchemy.orm import object_session
                    display_job = object_session(analysis).scalar(select(EvidenceDisplayJob).where(
                        EvidenceDisplayJob.analysis_id == analysis.id))
                if display_job is None or load_snapshot(crypto, display_job.snapshot_ciphertext) != load_snapshot(crypto, run.display_editor_snapshot_ciphertext):
                    raise ValueError()
        return actual
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise AnalysisIngestError("candidate_configuration_invalid", 409) from None
