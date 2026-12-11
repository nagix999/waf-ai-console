"""Advisory same-source similarity scoring without editing evidence or results."""

import math

from .evidence_display_plan_v3 import DisplayPlanError, _allowed_groups, _canonical, _constraints, _roles


VERSION = "evidence-embedding-comparison-v1"
MAX_VECTOR_DIMENSIONS = 8192


class EvidenceEmbeddingComparisonError(ValueError):
    """Fixed diagnostics that do not expose source texts or provider responses."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _eligible_pairs(result, relations):
    try:
        evidence, issues, _, validated = _canonical(result, relations)
    except DisplayPlanError:
        raise EvidenceEmbeddingComparisonError("evidence_embedding_source_invalid") from None

    indexed, _, memberships, dependencies = _constraints(evidence, issues, validated)
    pairs = []
    for ids in _allowed_groups(evidence, memberships, dependencies):
        primary = []
        verifier = []
        for identifier in ids:
            item = indexed[identifier]
            roles = _roles(item)
            if roles == {"primary"}:
                primary.append(item)
            elif roles == {"verifier"}:
                verifier.append(item)
        for left in primary:
            for right in verifier:
                left_text, right_text = left["interpretation_ko"], right["interpretation_ko"]
                if left_text != right_text and left_text.strip() and right_text.strip():
                    pairs.append((left["evidence_id"], right["evidence_id"], left["supports"], left_text, right_text))
    return pairs


def _unit_vectors(response, expected_count):
    invalid = "evidence_embedding_vectors_invalid"
    if not isinstance(response, (list, tuple)) or len(response) != expected_count:
        raise EvidenceEmbeddingComparisonError(invalid)
    first = response[0]
    if not isinstance(first, (list, tuple)) or not 1 <= len(first) <= MAX_VECTOR_DIMENSIONS:
        raise EvidenceEmbeddingComparisonError(invalid)

    dimensions = len(first)
    vectors = []
    for vector in response:
        if (not isinstance(vector, (list, tuple)) or len(vector) != dimensions
                or any(type(value) not in (float, int) for value in vector)):
            raise EvidenceEmbeddingComparisonError(invalid)
        try:
            numbers = [float(value) for value in vector]
        except OverflowError:
            raise EvidenceEmbeddingComparisonError(invalid) from None
        if not all(math.isfinite(value) for value in numbers):
            raise EvidenceEmbeddingComparisonError(invalid)
        scale = max(abs(value) for value in numbers)
        if scale == 0:
            raise EvidenceEmbeddingComparisonError(invalid)
        # Scale first so very small or large finite coordinates can be normalized.
        scaled = [value / scale for value in numbers]
        norm = math.hypot(*scaled)
        vectors.append(tuple(value / norm for value in scaled))
    return vectors


async def compare_evidence_embeddings(result, *, relations=None, embed, threshold=None) -> dict:
    """Score distinct Primary/Verifier interpretations via one supplied embedding call.

    The caller is responsible for selecting the approved provider for `embed`.
    A calibrated threshold adds a review hint without generating a grouping.
    """
    if threshold is not None:
        if type(threshold) not in (float, int) or not -1 <= threshold <= 1:
            raise EvidenceEmbeddingComparisonError("evidence_embedding_threshold_invalid")
        threshold = float(threshold)
    pairs = _eligible_pairs(result, relations)
    if not pairs:
        return {"version": VERSION, "status": "skipped", "threshold": threshold, "comparisons": []}

    texts = list(dict.fromkeys(text for pair in pairs for text in pair[3:]))
    try:
        response = await embed(texts)
    except EvidenceEmbeddingComparisonError:
        raise
    except Exception:
        raise EvidenceEmbeddingComparisonError("evidence_embedding_call_failed") from None
    vectors = dict(zip(texts, _unit_vectors(response, len(texts)), strict=True))

    comparisons = []
    for primary_id, verifier_id, supports, left_text, right_text in pairs:
        score = math.fsum(a * b for a, b in zip(vectors[left_text], vectors[right_text], strict=True))
        score = min(1.0, max(-1.0, score))
        comparison = {"primary_evidence_id": primary_id, "verifier_evidence_id": verifier_id,
                      "supports": supports, "cosine_similarity": score}
        if threshold is not None:
            comparison["possible_duplicate"] = score >= threshold
        comparisons.append(comparison)
    return {"version": VERSION, "status": "completed", "threshold": threshold, "comparisons": comparisons}
