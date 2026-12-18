from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator, model_validator

from .time_display import ResponseTime
from .schemas import UTCResponse


ProfileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ProfileURL = Annotated[str, StringConstraints(min_length=1, max_length=500)]
ModelName = Annotated[str, StringConstraints(min_length=1, max_length=255, pattern=r"^[!-~]+$")]
SimilarityThreshold = Annotated[float, Field(ge=-1, le=1, allow_inf_nan=False)]
Revision = Annotated[int, Field(ge=1, le=2**63 - 1)]
VerificationStatus = Literal["unverified", "verified", "failed"]


class EmbeddingProfileRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class EmbeddingProfileConfig(EmbeddingProfileRequest):
    api_key: SecretStr | None = None
    threshold: SimilarityThreshold | None = None

    @field_validator("api_key")
    @classmethod
    def valid_key(cls, value):
        if value is not None:
            text = value.get_secret_value()
            if not 1 <= len(text) <= 4096 or any(not 33 <= ord(char) <= 126 for char in text):
                raise ValueError("embedding_configuration_invalid")
        return value


class EmbeddingProfileCreate(EmbeddingProfileConfig):
    name: ProfileName
    base_url: ProfileURL
    model_name: ModelName = "BAAI/bge-m3"


class EmbeddingProfileUpdate(EmbeddingProfileConfig):
    expected_revision: Revision
    name: ProfileName | None = None
    base_url: ProfileURL | None = None
    model_name: ModelName | None = None

    @model_validator(mode="after")
    def require_nonnull_fields(self):
        if any(name in self.model_fields_set and getattr(self, name) is None
               for name in ("name", "base_url", "model_name")):
            raise ValueError("embedding_configuration_invalid")
        return self


class EmbeddingProfileAction(EmbeddingProfileRequest):
    expected_revision: Revision


class EmbeddingProfileResponse(UTCResponse):
    id: str
    name: str
    base_url: str
    model_name: str
    threshold: float | None
    has_api_key: bool
    is_active: bool
    revision: int
    verification_status: VerificationStatus
    verification_error: str | None
    last_verified_at: ResponseTime | None
    created_at: ResponseTime
    updated_at: ResponseTime


class EmbeddingProfileListResponse(UTCResponse):
    items: list[EmbeddingProfileResponse]
    active_profile_id: str | None
