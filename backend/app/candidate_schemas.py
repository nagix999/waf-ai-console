"""Execution configuration is admin metadata, never a WAF event field."""
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(min_length=1, max_length=36)]
EmbeddingThreshold = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
DEFAULT_EMBEDDING_THRESHOLD = 0.85


class CandidateConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    primary_profile_id: Identifier
    verifier_profile_id: Identifier | None = None
    evidence_editor_enabled: bool = False
    evidence_editor_profile_id: Identifier | None = None
    evidence_embedding_profile_id: Identifier | None = None
    evidence_embedding_threshold: EmbeddingThreshold | None = None
    prompt_policy_version_id: Identifier
    input_schema_version_id: Identifier
    # Missing in pre-parser clients means the immutable original parser, not
    # whichever version was most recently saved or applied to Production.
    parser_version_id: Identifier | None = None
    signature_explanation_version_id: Identifier | None = None

    @model_validator(mode="after")
    def editor_requires_enable(self):
        if not self.evidence_editor_enabled and self.evidence_editor_profile_id is not None:
            raise ValueError("candidate_editor_disabled")
        if self.evidence_embedding_profile_id is None and self.evidence_embedding_threshold is not None:
            raise ValueError("candidate_embedding_profile_required")
        if self.evidence_embedding_profile_id is not None and self.evidence_editor_enabled:
            raise ValueError("candidate_evidence_organization_conflict")
        if self.evidence_embedding_profile_id is not None and self.evidence_embedding_threshold is None:
            self.evidence_embedding_threshold = DEFAULT_EMBEDDING_THRESHOLD
        return self

    def request_document(self):
        """Preserve request hashes for clients that omit newer optional settings."""
        optional = {"parser_version_id", "signature_explanation_version_id",
                    "evidence_embedding_profile_id", "evidence_embedding_threshold"}
        return self.model_dump(mode="json", exclude={key for key in optional if getattr(self, key) is None})
