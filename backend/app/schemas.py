from datetime import UTC, datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .time_display import ResponseTime
from .agent.contracts import ThreatSeverity, WAFAnalysisOutput
from .evaluation_schemas import EvaluationMetadata, EvaluationSummary
from .services.label_fields import LABEL_FIELDS
from .services.input_field_policy import SERVER_CONTROL_FIELDS
from .initial_assessment_schemas import InitialAssessmentInput
from .result_contracts import AnalysisResultV3
from .core_result_contracts import CoreAnalysisResultV3, revalidate_core_result
from .models import AnalysisPurpose, AnalysisStatus, IngestChannel, ModelProfileStatus, ModelProvider, ModelTestMode, ModelTestStatus, Verdict


class UTCResponse(BaseModel):
    @field_validator("*", mode="after")
    @classmethod
    def utc_datetimes(cls, value: Any) -> Any:
        if isinstance(value, datetime):
            return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return value


class AnalysisInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    event_id: str = Field(min_length=1, max_length=255)
    company_name: str = Field(min_length=1, max_length=255)
    src_ip: str = Field(min_length=1, max_length=64)
    dest_ip: str = Field(min_length=1, max_length=64)
    src_port: int | None = Field(default=None, ge=0, le=65535)
    dest_port: int | None = Field(default=None, ge=0, le=65535)
    payload: str = Field(min_length=1)
    signature: str | None = None
    event_name: str | None = Field(default=None, max_length=500)
    waf_vendor: str = Field(min_length=1, max_length=120)
    waf_action: Literal["D", "A"]

    @model_validator(mode="before")
    @classmethod
    def reject_server_fields(cls, value: Any) -> Any:
        if isinstance(value, dict) and isinstance(value.get("extra_fields"), dict) and {
            "signature_explanation", "signature_explanation_version_id", "signature_explanation_snapshot_ciphertext",
            "production_configuration_id",
        }.intersection(value["extra_fields"]):
            raise ValueError("server_control_fields_not_allowed")
        if isinstance(value, dict) and isinstance(value.get("extra_fields"), dict) and {
            "initial_verdict", "initial_probability", "initial_model_version"
        }.intersection(value["extra_fields"]):
            raise ValueError("initial_assessment_not_allowed")
        if isinstance(value, dict) and LABEL_FIELDS.intersection(value):
            raise ValueError("evaluation_labels_require_separate_attachment")
        if isinstance(value, dict) and SERVER_CONTROL_FIELDS.intersection(value):
            raise ValueError("server_control_fields_not_allowed")
        return value

    @field_validator("waf_action", mode="before")
    @classmethod
    def normalize_action(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value

    def extra_values(self) -> dict[str, Any]:
        return self.model_extra or {}


class AnalysisRequest(AnalysisInput, InitialAssessmentInput):
    """HTTP admission metadata, never an agent/event input."""
    expected_verdict: Literal["true_positive", "false_positive", "inconclusive"] | None = Field(
        default=None, description="Optional reference answer. Stored separately; never sent to the LLM.")

    @model_validator(mode="before")
    @classmethod
    def reject_server_fields(cls, value: Any) -> Any:
        event = {key: item for key, item in value.items() if key not in {"expected_verdict", "initial_verdict", "initial_probability", "initial_model_version"}} if isinstance(value, dict) else value
        AnalysisInput.reject_server_fields(event)
        return value

    def event_input(self) -> AnalysisInput:
        return AnalysisInput.model_validate(self.model_dump(mode="json", exclude={"expected_verdict", "initial_verdict", "initial_probability", "initial_model_version"}, exclude_unset=True))


class AnalysisSummary(UTCResponse):
    initial_assessment: dict[str, Any] | None = None
    id: str
    source_system: str
    analysis_purpose: AnalysisPurpose
    ingest_channel: IngestChannel
    event_id: str
    company_name: str
    src_ip: str
    dest_ip: str
    src_port: int | None
    dest_port: int | None
    waf_vendor: str
    waf_action: str
    signature: str | None
    event_name: str | None
    status: AnalysisStatus
    verdict: Verdict | None
    severity: ThreatSeverity | None
    threat_category: str | None
    confidence_score: float | None
    summary_ko: str | None
    input_truncated: bool
    created_at: ResponseTime
    started_at: ResponseTime | None
    completed_at: ResponseTime | None
    total_elapsed_ms: int | None
    queue_wait_ms: int | None
    processing_duration_ms: int | None
    model_profile: str | None
    review_state: Literal["unreviewed", "confirmed", "deferred"] = "unreviewed"
    evaluation: EvaluationMetadata = Field(default_factory=EvaluationMetadata)
    test_run_id: str | None = None
    service_api_key_id: str | None = None
    retry_of_analysis_id: str | None = None
    retry_analysis_id: str | None = None


class AnalysisResultV2(WAFAnalysisOutput):
    """Typed current result; server metadata and future additions remain intact."""
    model_config = ConfigDict(extra="allow")
    schema_version: Literal["waf-analysis-v2"]


class AnalysisDetail(AnalysisSummary):
    result: AnalysisResultV3 | AnalysisResultV2 | dict[str, Any] | None = Field(
        description="Closed waf-analysis-v3 result, explicit v2 compatibility response, or unchanged historical result.",
        union_mode="left_to_right",
    )
    prompt_version: str | None
    prompt_policy_version_id: str | None = None
    input_schema_metadata: dict[str, Any] | None = None
    error_code: str | None
    error_message: str | None

    @field_validator("result", mode="before")
    @classmethod
    def validate_current_result_without_legacy_fallback(cls, value):
        if isinstance(value, dict) and value.get("schema_version") == "waf-analysis-v3":
            # A malformed current result must not be accepted by the dict
            # branch reserved for immutable historical records.
            return AnalysisResultV3.model_validate(value)
        return value


class CoreAnalysisDetail(AnalysisDetail):
    """Public read projection; untrusted/raw v3 records remain strictly validated.

    A cross-role representative is admitted only as a source-validated, sealed
    response object. A plain dictionary cannot opt in to the relaxed response
    reference rule and the canonical AnalysisDetail contract stays unchanged.
    """
    model_config = ConfigDict(revalidate_instances="always")
    result: CoreAnalysisResultV3 | AnalysisResultV3 | AnalysisResultV2 | dict[str, Any] | None = Field(
        description="Source-validated core evidence response, unchanged strict v3, explicit v2 compatibility response, or historical result.",
        union_mode="left_to_right",
    )

    @field_validator("result", mode="before")
    @classmethod
    def validate_current_result_without_legacy_fallback(cls, value):
        if isinstance(value, CoreAnalysisResultV3):
            # Fail before union selection: a broken core seal must not fall
            # through to the ordinary strict-v3 or historical dictionary arm.
            return revalidate_core_result(value)
        return super().validate_current_result_without_legacy_fallback(value)


class RawEventResponse(BaseModel):
    analysis_id: str
    event_id: str
    payload: str
    extra_fields: dict[str, Any]
    encryption_key_version: str
    decoding: dict[str, Any] | None = None


class SingleTestTemplateResponse(BaseModel):
    """Audited administrator copy; reference metadata is never event input."""
    model_config = ConfigDict(extra="forbid")
    source_analysis_id: str
    source_analysis_purpose: AnalysisPurpose
    internal_only: bool
    event: dict[str, Any]
    initial_assessment: InitialAssessmentInput
    expected_verdict: Literal["true_positive", "false_positive", "inconclusive"] | None
    name: str | None = None
    difficulty: str | None = None
    test_category: str | None = None
    case_name: str | None = None
    source_test_run_id: str | None = None


class AnalysisListResponse(BaseModel):
    items: list[AnalysisSummary]
    total: int
    limit: int
    offset: int
    evaluation_summary: EvaluationSummary = Field(default_factory=EvaluationSummary)


FeedbackCategory = Literal[
    "insufficient_evidence",
    "evidence_mismatch",
    "explanation_error",
    "exaggerated_impact",
    "inappropriate_severity",
    "other",
]


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_review_id: str = Field(min_length=1, max_length=255)
    event_id: str = Field(min_length=1, max_length=255)
    feedback_categories: list[FeedbackCategory] = Field(
        default_factory=list,
        max_length=6,
        json_schema_extra={"uniqueItems": True, "default": []},
        description="피드백 항목 복수 선택. 생략 또는 빈 배열은 선택하지 않음. 중복·null은 허용하지 않으며 판정·참고 답안과 별개입니다.",
    )
    analyst_id: str | None = Field(default=None, max_length=255)
    comment: str | None = None
    ai_visible: bool = False

    @field_validator("feedback_categories")
    @classmethod
    def normalize_feedback_categories(cls, value: list[FeedbackCategory]) -> list[FeedbackCategory]:
        if len(value) != len(set(value)):
            raise ValueError("duplicate_feedback_category")
        # Checkbox selection order is not meaningful for append-only retries.
        return sorted(value, key=get_args(FeedbackCategory).index)


class ReviewResponse(UTCResponse):
    id: str
    analysis_id: str
    source_system: str
    external_review_id: str
    event_id: str
    feedback_categories: list[FeedbackCategory]
    analyst_id: str | None
    comment: str | None
    ai_visible: bool
    created_at: ResponseTime


class AgentStepResponse(UTCResponse):
    id: str
    sequence: int
    step_type: str
    name: str
    status: str
    input: str | None
    output: str | None
    metadata: dict[str, Any]
    tool_calls: list[dict[str, Any]]
    started_at: ResponseTime
    completed_at: ResponseTime | None
    duration_ms: int | None


class AgentRunResponse(UTCResponse):
    id: str
    analysis_id: str
    framework_run_id: str | None
    fingerprint: str | None
    status: str
    failure_id: str | None
    started_at: ResponseTime
    completed_at: ResponseTime | None
    duration_ms: int | None
    steps: list[AgentStepResponse]


class LoginRequest(BaseModel):
    username: str
    password: str


class PrincipalResponse(BaseModel):
    kind: str
    username: str | None = None
    source_system: str | None = None
    scopes: list[str]
    purpose: Literal["production", "test"] | None = None


class UploadResponse(BaseModel):
    accepted: int
    duplicates: int
    rejected: int
    analysis_ids: list[str]
    errors: list[dict[str, Any]]
    label_attached: int = 0
    label_unchanged: int = 0
    test_run_id: str | None = None


class AccessAuditResponse(BaseModel):
    id: str
    actor_kind: str
    actor_id: str
    action: str
    resource_type: str
    resource_id: str
    created_at: ResponseTime


class VLLMProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    provider: ModelProvider = ModelProvider.vllm
    external_data_approved: bool = Field(default=False, strict=True)
    base_url: str = Field(min_length=1, max_length=500)
    model_name: str = Field(default="google/gemma-4-26B-A4B-it", min_length=1, max_length=255)
    api_key: str | None = Field(default=None, max_length=4096)
    timeout_seconds: int = Field(default=120, ge=5, le=600)
    context_window: int = Field(default=32768, ge=4096, le=131072)
    max_output_tokens: int = Field(default=3072, ge=256, le=16384)
    test_concurrency: int = Field(default=3, ge=1, le=10)
    tls_verify: bool = True

    @field_validator("model_name")
    @classmethod
    def model_name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("model_name_must_not_be_blank")
        return value

    @model_validator(mode="after")
    def output_fits_context(self):
        if self.max_output_tokens >= self.context_window:
            raise ValueError("max_output_tokens_must_be_less_than_context_window")
        return self


class VLLMProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    provider: ModelProvider | None = None
    external_data_approved: bool | None = Field(default=None, strict=True)
    base_url: str | None = Field(default=None, min_length=1, max_length=500)
    model_name: str | None = Field(default=None, min_length=1, max_length=255)
    api_key: str | None = Field(default=None, max_length=4096)
    timeout_seconds: int | None = Field(default=None, ge=5, le=600)
    context_window: int | None = Field(default=None, ge=4096, le=131072)
    max_output_tokens: int | None = Field(default=None, ge=256, le=16384)
    test_concurrency: int | None = Field(default=None, ge=1, le=10)
    tls_verify: bool | None = None

    @field_validator("model_name")
    @classmethod
    def model_name_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("model_name_must_not_be_blank")
        return value

    @model_validator(mode="after")
    def reject_null_configuration(self):
        nullable = {"api_key"}
        for field in self.model_fields_set - nullable:
            if getattr(self, field) is None:
                raise ValueError(f"{field}_cannot_be_null")
        return self


class VLLMProfileResponse(BaseModel):
    agent_roles: list[str] = Field(default_factory=list)
    id: str
    profile_fingerprint: str
    name: str
    provider: ModelProvider
    external_data_approved: bool
    base_url: str
    model_name: str
    has_api_key: bool
    timeout_seconds: int
    context_window: int
    max_output_tokens: int
    test_concurrency: int
    tls_verify: bool
    thinking_enabled: Literal[False] | None = False
    status: ModelProfileStatus
    is_test: bool = False
    can_assign: bool = False
    assignment_block_reason: Literal["profile_not_verified", "matching_full_test_required"] | None = None
    last_verified_at: ResponseTime | None
    created_at: ResponseTime
    updated_at: ResponseTime


class ModelProfileAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_profile_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$", max_length=64)


class VLLMTestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ModelTestMode
    include_dataset: bool = Field(default=False, strict=True)
    expected_profile_fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$", max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=120, pattern=r"^[A-Za-z0-9_.:-]+$")

    @model_validator(mode="after")
    def full_dataset_only(self):
        if self.include_dataset and self.mode != ModelTestMode.full:
            raise ValueError("dataset_requires_full_test")
        if self.name is not None:
            if not self.name.strip() or not self.name.isprintable():
                raise ValueError("test_name_required")
            self.name = self.name.strip()
        if self.include_dataset and not self.name:
            raise ValueError("test_name_required")
        if self.include_dataset and not self.idempotency_key:
            raise ValueError("test_idempotency_key_required")
        return self


class ModelDatasetEvaluation(BaseModel):
    dataset_version: str
    dataset_hash: str
    source_system: str
    total: int
    pending: int
    processing: int
    completed: int
    failed: int
    status: Literal["waiting", "running", "completed", "failed", "skipped"]
    summary: EvaluationSummary


class VLLMTestRunResponse(BaseModel):
    id: str
    profile_id: str
    mode: ModelTestMode
    status: ModelTestStatus
    profile_fingerprint: str
    include_dataset: bool = False
    dataset_evaluation: ModelDatasetEvaluation | None = None
    name: str | None = None
    test_run_id: str | None = None
    checks: list[dict[str, Any]]
    metrics: dict[str, Any]
    error_code: str | None
    error_message: str | None
    started_at: ResponseTime | None
    completed_at: ResponseTime | None
    created_at: ResponseTime
