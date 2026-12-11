"""Bounded transport for the internal evidence embedding model."""

import asyncio
import json
import math
from dataclasses import dataclass, field

import httpx
from pydantic import SecretStr

from .internal_egress import allowed_targets_from_db
from .vllm_profiles import normalize_and_validate_base_url


EMBEDDING_DIMENSIONS = 1024
MAX_EMBEDDING_TEXTS = 10
MAX_EMBEDDING_TEXT_CHARS = 2000
MAX_EMBEDDING_RESPONSE_BYTES = 512 * 1024
EMBEDDING_TIMEOUT_SECONDS = 8
_PROVIDER_STATUS_ERRORS = {
    400: "embedding_upstream_input",
    401: "embedding_upstream_auth",
    403: "embedding_upstream_auth",
    404: "embedding_upstream_endpoint",
    405: "embedding_upstream_endpoint",
    422: "embedding_upstream_input",
    429: "embedding_upstream_rate_limit",
}
EMBEDDING_PROVIDER_ERROR_CODES = frozenset(_PROVIDER_STATUS_ERRORS.values()) | {
    "embedding_call_failed", "embedding_connection_unavailable",
    "embedding_upstream_unavailable", "embedding_upstream_redirect",
}


class EmbeddingConnectionError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class EmbeddingConnection:
    base_url: str
    model: str
    threshold: float | None
    api_key: SecretStr | None = field(default=None, repr=False)
    profile_id: str | None = None
    profile_revision: int | None = None
    profile_name: str | None = None
    profile_fingerprint: str | None = None


def resolve_embedding_connection(db, *, base_url, model, threshold=None, api_key=None,
                                 profile_id=None, profile_revision=None, profile_name=None) -> EmbeddingConnection:
    """Validate a registered embedding connection against the live DB allowlist."""
    if not model or len(model) > 256 or any(not 33 <= ord(char) <= 126 for char in model):
        raise EmbeddingConnectionError("embedding_configuration_invalid")
    if api_key is not None:
        secret = api_key.get_secret_value()
        if len(secret) > 4096 or any(not 33 <= ord(char) <= 126 for char in secret):
            raise EmbeddingConnectionError("embedding_configuration_invalid")
        if not secret:
            api_key = None
    try:
        base_url = normalize_and_validate_base_url(base_url, allowed_targets_from_db(db))
    except ValueError:
        raise EmbeddingConnectionError("embedding_target_not_allowed") from None
    return EmbeddingConnection(base_url=base_url, model=model, threshold=threshold, api_key=api_key,
        profile_id=profile_id, profile_revision=profile_revision, profile_name=profile_name)


def _validate_texts(texts):
    if not isinstance(texts, (list, tuple)) or not 1 <= len(texts) <= MAX_EMBEDDING_TEXTS:
        raise EmbeddingConnectionError("embedding_input_invalid")
    for text in texts:
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_EMBEDDING_TEXT_CHARS or not text.strip():
            raise EmbeddingConnectionError("embedding_input_invalid")
        try:
            text.encode("utf-8")
        except UnicodeError:
            raise EmbeddingConnectionError("embedding_input_invalid") from None


def _validated_vectors(body, model, count):
    try:
        document = json.loads(body)
        if not isinstance(document, dict) or not isinstance(document.get("model"), str):
            raise ValueError
        if document["model"] != model:
            raise EmbeddingConnectionError("embedding_response_model_mismatch")
        rows = document.get("data")
        if not isinstance(rows, list) or len(rows) != count:
            raise ValueError
        vectors = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError
            index, values = row.get("index"), row.get("embedding")
            if type(index) is not int or not 0 <= index < count or index in vectors:
                raise ValueError
            if not isinstance(values, list) or len(values) != EMBEDDING_DIMENSIONS:
                raise ValueError
            if any(type(value) not in {int, float} or not math.isfinite(value) for value in values):
                raise ValueError
            vectors[index] = [float(value) for value in values]
        return [vectors[index] for index in range(count)]
    except EmbeddingConnectionError:
        raise
    except (ValueError, OverflowError, RecursionError):
        raise EmbeddingConnectionError("embedding_response_invalid") from None


def _provider_error_code(status_code):
    # Keep only a known classification. Provider messages can echo supplied evidence or credentials.
    if 300 <= status_code < 400:
        return "embedding_upstream_redirect"
    if 500 <= status_code < 600:
        return "embedding_upstream_unavailable"
    return _PROVIDER_STATUS_ERRORS.get(status_code, "embedding_call_failed")


async def embed_texts(spec: EmbeddingConnection, texts) -> list[list[float]]:
    _validate_texts(texts)
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    if spec.api_key is not None:
        headers["Authorization"] = "Bearer " + spec.api_key.get_secret_value()
    body = bytearray()
    try:
        async with asyncio.timeout(EMBEDDING_TIMEOUT_SECONDS):
            async with httpx.AsyncClient(
                verify=True, trust_env=False, follow_redirects=False, timeout=EMBEDDING_TIMEOUT_SECONDS,
            ) as client:
                async with client.stream("POST", spec.base_url + "/embeddings", headers=headers, json={
                    "model": spec.model, "input": texts, "encoding_format": "float",
                }) as response:
                    if not response.is_success:
                        raise EmbeddingConnectionError(_provider_error_code(response.status_code))
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise EmbeddingConnectionError("embedding_response_invalid")
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_EMBEDDING_RESPONSE_BYTES:
                            raise EmbeddingConnectionError("embedding_response_invalid")
                        body.extend(chunk)
    except (TimeoutError, httpx.TimeoutException):
        raise EmbeddingConnectionError("embedding_timeout") from None
    except httpx.ConnectError:
        raise EmbeddingConnectionError("embedding_connection_unavailable") from None
    except httpx.HTTPError:
        raise EmbeddingConnectionError("embedding_call_failed") from None
    return _validated_vectors(body, spec.model, len(texts))
