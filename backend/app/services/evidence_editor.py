"""Pin optional editor independently from the mandatory decision roles."""
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..agent.evidence_editor import (instructions_hash, CANONICAL_INSTRUCTIONS as INSTRUCTIONS,
                                     CANONICAL_VERSION as VERSION)
from ..models import AgentConfiguration, VLLMProfile
from .agent_configuration import profile_metadata, validate_role_profile
from .prompt_snapshots import PromptSnapshotError


class ApprovedEditorImplementationMismatch(PromptSnapshotError):
    warning = "production_evidence_editor_implementation_mismatch"


class EditorSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(min_length=1, max_length=80)
    instructions: str = Field(min_length=1, max_length=4000)
    instructions_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile_id: str = Field(min_length=1, max_length=36)
    profile_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def verify(self):
        if instructions_hash(self.instructions) != self.instructions_hash:
            raise ValueError("editor_instructions_invalid")
        return self


def capture_editor(db, purpose, primary):
    from .evidence_display_jobs_v4 import SUPPORTED_VERSIONS, has_job_for_active_run
    from .prompt_snapshots import approved_production_record
    if has_job_for_active_run(db):
        return None  # New independently pinned display never runs in the core.
    if purpose == "production":
        approved = approved_production_record(db)
        editor = approved.snapshot_json.get("evidence_editor", {}) if approved else {}
        if editor.get("method") == "embedding" or editor.get("version") in SUPPORTED_VERSIONS:
            return None
    config = db.get(AgentConfiguration, 1)
    if not config or not getattr(config, purpose + "_evidence_editor_enabled", False):
        return None
    identifier = getattr(config, purpose + "_evidence_editor_profile_id") or primary.id
    profile = db.get(VLLMProfile, identifier)
    # Assignment API prevents missing profiles. Do not silently select a new one.
    if profile is None:
        return None
    return capture_editor_profile(profile, db=db if purpose == "production" else None)


def capture_editor_profile(profile, *, db=None):
    version, instructions = VERSION, INSTRUCTIONS
    if db is not None:
        from .prompt_snapshots import approved_production_record
        from ..agent import evidence_editor, result_editor
        approved = approved_production_record(db)
        if approved is not None:
            try:
                expected = approved.snapshot_json["evidence_editor"]
                from .evidence_display_jobs_v4 import SUPPORTED_VERSIONS, capture_display_profile, editor_metadata
                if expected.get("version") in SUPPORTED_VERSIONS:
                    selected = capture_display_profile(profile, version=expected["version"])
                    actual = editor_metadata(selected)
                    if actual != expected:
                        if "implementation_hash" in expected and actual == {
                            **expected, "implementation_hash": actual["implementation_hash"]
                        }:
                            raise ApprovedEditorImplementationMismatch()
                        raise ValueError()
                    return selected
                if not expected["enabled"]:
                    raise ValueError()
                version = expected["version"]
                instructions = {evidence_editor.VERSION: evidence_editor.INSTRUCTIONS,
                    result_editor.LEGACY_VERSION: result_editor.LEGACY_INSTRUCTIONS,
                    result_editor.VERSION: result_editor.INSTRUCTIONS,
                    VERSION: INSTRUCTIONS}[version]
                if instructions_hash(instructions) != expected["instructions_hash"]:
                    raise ValueError()
            except ApprovedEditorImplementationMismatch:
                raise
            except (ValueError, TypeError, KeyError):
                raise PromptSnapshotError() from None
    meta = profile_metadata(profile)
    return EditorSnapshot(version=version, instructions=instructions, instructions_hash=instructions_hash(instructions),
                          profile_id=profile.id, profile_fingerprint=meta["profile_fingerprint"])


def editor_profile(db, snapshot):
    return validate_role_profile(db, db.get(VLLMProfile, snapshot.profile_id, populate_existing=True), snapshot.profile_fingerprint)
