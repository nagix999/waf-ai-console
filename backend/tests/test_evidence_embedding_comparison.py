import asyncio
from copy import deepcopy
import json

import pytest

from app.services.evidence_embedding_comparison import (
    EvidenceEmbeddingComparisonError,
    compare_evidence_embeddings,
)


def evidence(identifier, role, text, *, offset=5, supports="attack_request", excerpt="example request content"):
    return {
        "evidence_id": f"e{identifier}",
        "field": "payload",
        "excerpt": excerpt,
        "interpretation_ko": text,
        "supports": supports,
        "origins": [{"role": role, "source_id": f"c{identifier}", "index": identifier - 1}],
        "source_spans": [] if offset is None else [{"start": offset, "end": offset + len(excerpt)}],
    }


def result(*items):
    return {"schema_version": "waf-analysis-v3", "verdict": "inconclusive", "evidence": list(items)}


async def unexpected_call(_):
    pytest.fail("No embedding call is expected")


@pytest.mark.parametrize("role, text, options", [
    ("verifier", "same interpretation", {}),
    ("verifier", "  ", {}),
    ("primary", "other interpretation", {}),
    ("verifier", "other interpretation", {"supports": "normal_request"}),
    ("verifier", "other interpretation", {"offset": 25}),
    ("verifier", "other interpretation", {"offset": None}),
    ("verifier", "other interpretation", {"excerpt": "different request content"}),
])
def test_ineligible_pairs_do_not_call_embedding(role, text, options):
    value = result(evidence(1, "primary", "same interpretation"), evidence(2, role, text, **options))
    comparison = asyncio.run(compare_evidence_embeddings(value, embed=unexpected_call))
    assert comparison["status"] == "skipped"
    assert comparison["comparisons"] == []


def test_one_batch_of_interpretations_returns_only_existing_ids_and_scores():
    value = result(evidence(1, "primary", "primary interpretation"),
                   evidence(2, "verifier", "equivalent verifier interpretation"),
                   evidence(3, "verifier", "different verifier interpretation"))
    original = deepcopy(value)
    calls = []

    async def embed(texts):
        calls.append(texts)
        return [[3.0, 0.0], [6.0, 0.0], [0.0, 4.0]]

    comparison = asyncio.run(compare_evidence_embeddings(value, embed=embed, threshold=0.9))
    assert calls == [["primary interpretation", "equivalent verifier interpretation", "different verifier interpretation"]]
    assert value == original
    assert comparison["status"] == "completed"
    assert comparison["comparisons"] == [
        {"primary_evidence_id": "e1", "verifier_evidence_id": "e2", "supports": "attack_request",
         "cosine_similarity": 1.0, "possible_duplicate": True},
        {"primary_evidence_id": "e1", "verifier_evidence_id": "e3", "supports": "attack_request",
         "cosine_similarity": 0.0, "possible_duplicate": False},
    ]
    encoded = json.dumps(comparison)
    assert all(text not in encoded for text in ("example request content", "interpretation", "source_spans", "vectors"))
    uncalibrated = asyncio.run(compare_evidence_embeddings(value, embed=embed))
    assert all("possible_duplicate" not in pair for pair in uncalibrated["comparisons"])


def test_required_links_gate_duplicate_suggestions_without_blocking_similarity_scores():
    primary = evidence(1, "primary", "first interpretation")
    verifier = evidence(2, "verifier", "second interpretation")
    linked_primary = evidence(3, "primary", "related context", offset=40, supports="context")
    linked_verifier = evidence(4, "verifier", "related context", offset=70, supports="context")
    value = result(primary, verifier, linked_primary, linked_verifier)
    relations = {"version": "evidence-relations-v2", "groups": [
        {"role": "primary", "representative_evidence_id": "e1", "related_evidence_ids": ["e3"]},
        {"role": "verifier", "representative_evidence_id": "e2", "related_evidence_ids": ["e4"]},
    ]}
    async def embed(texts):
        assert texts == ["first interpretation", "second interpretation"]
        return [[1.0], [1.0]]

    comparison = asyncio.run(compare_evidence_embeddings(value, relations=relations, embed=embed, threshold=0.9))
    assert comparison["status"] == "completed"
    assert comparison["comparisons"] == [
        {"primary_evidence_id": "e1", "verifier_evidence_id": "e2", "supports": "attack_request",
         "cosine_similarity": 1.0},
    ]

    linked_verifier["source_spans"] = deepcopy(linked_primary["source_spans"])
    comparison = asyncio.run(compare_evidence_embeddings(value, relations=relations, embed=embed, threshold=0.9))
    assert comparison["comparisons"] == [
        {"primary_evidence_id": "e1", "verifier_evidence_id": "e2", "supports": "attack_request",
         "cosine_similarity": 1.0, "possible_duplicate": True},
    ]


@pytest.mark.parametrize("response", [None, [[1]], [[1], [1, 2]], [[0], [1]], [[float("inf")], [1]], [[True], [1]]])
def test_invalid_provider_vectors_report_a_fixed_error(response):
    value = result(evidence(1, "primary", "first interpretation"), evidence(2, "verifier", "second interpretation"))

    async def embed(_):
        return response

    with pytest.raises(EvidenceEmbeddingComparisonError, match="^evidence_embedding_vectors_invalid$"):
        asyncio.run(compare_evidence_embeddings(value, embed=embed))


def test_provider_failures_do_not_expose_the_response_detail():
    value = result(evidence(1, "primary", "first interpretation"), evidence(2, "verifier", "second interpretation"))

    async def embed(_):
        raise RuntimeError("private provider response")

    with pytest.raises(EvidenceEmbeddingComparisonError, match="^evidence_embedding_call_failed$"):
        asyncio.run(compare_evidence_embeddings(value, embed=embed))

    async def timed_out(_):
        raise EvidenceEmbeddingComparisonError("evidence_embedding_timeout")

    with pytest.raises(EvidenceEmbeddingComparisonError, match="^evidence_embedding_timeout$"):
        asyncio.run(compare_evidence_embeddings(value, embed=timed_out))
