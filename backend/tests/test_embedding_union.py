"""Synthetic graph cases for source-bound cross-role grouping."""
import asyncio
from copy import deepcopy

import pytest

from app.services import embedding_union as union
from app.services.core_result_response import build_response_result
from test_core_evidence_v3 import dense_result, issue


def edge(role, key, *links):
    return {"role": role, "representative_evidence_id": key, "related_evidence_ids": list(links)}


def graph():
    result = dense_result(9, supports=["normal_request"] + ["context"] * 4
                          + ["normal_request", "context", "context", "attack_request"])
    # e1/e6 and e2/e7 are two separate pairs at different source locations.
    for i in range(2):
        primary, verifier = result["evidence"][i], result["evidence"][i + 5]
        verifier["excerpt"] = primary["excerpt"]
        verifier["source_spans"] = deepcopy(primary["source_spans"])
    # The policy uses the Verifier's explanation. The chosen text must keep its author.
    result["policy"]["decision_evidence_ids"] = ["e6"]
    links = {"version": "evidence-relations-v2", "groups": [
        edge("primary", "e1", "e2", "e3"), edge("primary", "e2", "e3"),
        edge("primary", "e3", "e1"), edge("verifier", "e6", "e7"),
        edge("verifier", "e7", "e8", "e9"),
    ]}
    return result, links


def view_for(result, links, threshold=0.85):
    calls = []

    async def embed(texts):
        calls.append(texts)
        return [[1.0, 0.0]] * len(texts)

    comparison = asyncio.run(union.compare_evidence_embeddings(result, relations=links,
                                                               embed=embed, threshold=threshold))
    assert len(calls) == 1
    plan = union.build_plan(result, links, comparison, threshold)
    return {"version": union.VIEW_VERSION, "status": "completed", "metadata": {"threshold": threshold},
            "relations": links, "plan": plan, "comparison": comparison}


def test_union_deduplicates_mapped_context_and_survives_cycles_and_counterevidence():
    result, links = graph()
    original = deepcopy(result)
    view = view_for(result, links, threshold=1.0)
    first, second = view["plan"]["groups"][:2]
    assert first["member_ids"] == ["e1", "e6"] and first["representative_id"] == "e6"
    assert second["member_ids"] == ["e2", "e7"]
    assert first["related_ids"] == ["e2", "e3", "e8", "e9"]
    assert second["related_ids"] == ["e3", "e6", "e8", "e9"]
    projected = build_response_result(result, view)
    assert projected["metadata"]["status"] == "completed"
    output = projected["result"].model_dump(mode="json")
    assert output["evidence"] == [original["evidence"][i] for i in (5, 1, 2, 7, 8)]
    assert output["policy"]["decision_evidence_ids"] == ["e6"]
    assert output["primary"]["evidence_ids"] == ["e2", "e3"]
    assert output["verifier"]["output"]["evidence_ids"] == ["e6", "e8", "e9"]
    assert result == original


def test_one_sided_dependency_and_below_threshold_are_independent():
    result, links = graph()
    links["groups"] = [edge("verifier", "e6", "e8")]
    view = view_for(result, links)
    assert view["plan"]["groups"][0]["related_ids"] == ["e8"]
    view["comparison"]["comparisons"][0].update(cosine_similarity=0.8499, possible_duplicate=False)
    plan = union.build_plan(result, links, view["comparison"], 0.85)
    assert plan["groups"][0]["member_ids"] == ["e1"]
    assert next(group for group in plan["groups"] if group["member_ids"] == ["e6"])["related_ids"] == ["e8"]


def test_shared_citation_appears_once_and_the_issue_follows_the_representative():
    result, links = graph()
    result["evidence"][2]["origins"].append({"role": "verifier", "index": 4, "source_id": "c3"})
    result["verifier"]["output"]["evidence_ids"].append("e3")
    result["decision_issues"] = [issue("e1", "e3")]
    links["groups"] = [edge("primary", "e1", "e3", "e4"), edge("verifier", "e6", "e3", "e8")]
    view = view_for(result, links)
    assert view["plan"]["groups"][0]["related_ids"] == ["e3", "e4", "e8"]
    projected = build_response_result(result, view)
    output = projected["result"].model_dump(mode="json")
    assert projected["metadata"]["status"] == "completed"
    assert output["decision_issues"][0]["evidence_ids"] == ["e6", "e3"]
    assert [item["evidence_id"] for item in output["evidence"]] == ["e6", "e3", "e4", "e8", "e9"]
    assert output["evidence"][1]["origins"] == result["evidence"][2]["origins"]


@pytest.mark.parametrize("invalid", ["score", "threshold", "id", "link", "support", "missing", "order"])
def test_inconsistent_scores_or_removed_citations_cannot_authorize_a_merge(invalid):
    result, links = graph()
    view = view_for(result, links)
    rows = view["comparison"]["comparisons"]
    if invalid == "score":
        rows[0]["cosine_similarity"] = 0.1
    elif invalid == "threshold":
        view["metadata"]["threshold"] = 0.9
    elif invalid == "id":
        rows[0]["verifier_evidence_id"] = "e9"
    elif invalid == "link":
        view["plan"]["groups"][0]["related_ids"].pop()
    elif invalid == "support":
        rows[0]["supports"] = "attack_request"
    elif invalid == "missing":
        rows.pop()
    else:
        rows.reverse()
    assert build_response_result(result, view)["metadata"]["status"] == "fallback"
