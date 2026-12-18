"""Embedding v2. Match explanations independently of their cited context.

Old plans remain subject to the old equal-dependencies contract. This plan is
derived from every eligible score, and keeps the union of both citation graphs.
"""
from copy import deepcopy

from ..agent.evidence_relations_v238 import validate_evidence_relations
from ..core_result_contracts import (
    VERSION as CORE_VERSION, CoreAnalysisResultV3, _CONTEXT_KEY, _ProjectionProof, _closed_references, _digest,
)
from ..result_contracts import validate_new_result
from . import core_evidence_v4 as core
from . import evidence_embedding_comparison as scoring
from .evidence_display_plan_v3 import _canonical, _constraints, _encoded, source_hash
from .evidence_embedding_grouping import group_scored_evidence


VIEW_VERSION = "evidence-display-view-v4"
PLAN_VERSION = "evidence-display-plan-v4"


async def compare_evidence_embeddings(result, *, relations=None, embed, threshold=None):
    """Keep the existing candidate set and the single batched embedding call."""
    comparison = await scoring.compare_evidence_embeddings(result, relations=relations, embed=embed, threshold=threshold)
    if threshold is not None:
        for pair in comparison["comparisons"]:
            pair["possible_duplicate"] = pair["cosine_similarity"] >= threshold
    return comparison


def _checked_groups(result, relations, comparison, threshold):
    # Neither a stored duplicate flag nor an arbitrary list of IDs authorizes a
    # merge. Re-establish source, support, role, threshold and best-first order.
    eligible = scoring.eligible_pairs(result, relations)
    expected_status = "completed" if eligible else "skipped"
    if (not isinstance(comparison, dict) or set(comparison) != {"version", "status", "threshold", "comparisons"}
            or comparison["version"] != scoring.VERSION or comparison["status"] != expected_status
            or type(threshold) not in (float, int) or not 0 <= threshold <= 1
            or type(comparison["threshold"]) not in (float, int) or comparison["threshold"] != threshold
            or not isinstance(comparison["comparisons"], list)):
        raise ValueError("display_output_invalid")
    fields = {"cosine_similarity", "primary_evidence_id", "verifier_evidence_id", "supports", "possible_duplicate"}
    for pair, row in zip(eligible, comparison["comparisons"], strict=True):
        if not isinstance(row, dict) or set(row) != fields:
            raise ValueError("display_output_invalid")
        score = row["cosine_similarity"]
        if (type(score) not in (int, float) or not -1 <= score <= 1
                or row["primary_evidence_id"] != pair.primary_id or row["verifier_evidence_id"] != pair.verifier_id
                or row["supports"] != pair.supports or row["possible_duplicate"] is not (score >= threshold)):
            raise ValueError("display_output_invalid")
    return group_scored_evidence(result["evidence"], comparison["comparisons"])


def build_plan(result, relations, comparison, threshold):
    evidence, issues, anchors, links = _canonical(result, relations)
    indexed, dependencies, _, _ = _constraints(evidence, issues, links)
    groups = _checked_groups(result, links, comparison, threshold)
    # The chosen explanation must remain an actual decision anchor when one of
    # the members was used by the policy. Authorship is never reassigned.
    aliases = {}
    for group in groups:
        members = group["member_ids"]
        representative = group["representative_id"]
        if representative not in anchors:
            representative = next((key for key in anchors if key in members), representative)
        group["representative_id"] = representative
        aliases.update(dict.fromkeys(members, representative))
    # Union first, then follow aliases to include dependencies inherited when
    # a referenced item was itself paired. Do not introduce self-references.
    required = {group["representative_id"]: {aliases[other] for key in group["member_ids"]
                for other in dependencies[key]} for group in groups}
    for group in groups:
        representative = group["representative_id"]
        pending, seen = list(required[representative]), {representative}
        while pending:
            key = pending.pop()
            if key not in seen:
                seen.add(key)
                pending.extend(required[key] - seen)
        seen.remove(representative)
        group["related_ids"] = [key for key in indexed if key in seen]
        group["supports"] = indexed[representative]["supports"]
    return {"version": PLAN_VERSION, "source_hash": source_hash(result, links), "status": comparison["status"],
            "groups": groups, "metrics": {"original_evidence_count": len(evidence), "group_count": len(groups),
                                         "merged_count": len(evidence) - len(groups)}}


def validate_plan(result, relations, plan, comparison, threshold):
    expected = build_plan(result, relations, comparison, threshold)
    if _encoded(plan) != _encoded(expected):
        raise ValueError("display_plan_invalid")
    return expected


def _project(canonical, relations, plan):
    # Reuse the source-checked selector, including all issues, counters and the
    # transitive dependencies of every selected member, even beyond the target.
    mapping, identifiers, metrics = core._select(canonical, relations, plan)
    selected = set(identifiers)
    indexed = {item["evidence_id"]: item for item in canonical["evidence"]}
    for group in plan["groups"]:
        key = group["representative_id"]
        if any(mapping[member] != key for member in group["member_ids"]):
            raise ValueError("core_response_mapping_invalid")
        if key in selected and not set(group["related_ids"]) <= selected:
            raise ValueError("core_response_dependency_missing")
    directions = {item["supports"] for item in indexed.values()} - {"context"}
    if not directions <= {indexed[key]["supports"] for key in selected}:
        raise ValueError("core_response_counter_evidence_missing")
    projected = deepcopy(canonical)
    projected["evidence"] = [deepcopy(indexed[key]) for key in identifiers]
    policy = projected["policy"]
    policy["decision_evidence_ids"] = [key for key in policy["decision_evidence_ids"] if key in selected]
    for item in (projected, projected["primary"], projected["verifier"].get("output")):
        if item is None:
            continue
        if item is not projected:
            item["evidence_ids"] = [key for key in item["evidence_ids"] if key in selected]
        for issue in item["decision_issues"]:
            issue["evidence_ids"] = list(dict.fromkeys(mapping[key] for key in issue["evidence_ids"]))
    projected.pop("evidence_presentation", None)
    _closed_references(projected)
    proof = _ProjectionProof(_digest(projected))
    response = CoreAnalysisResultV3.model_validate(projected, context={_CONTEXT_KEY: proof})
    return {"result": response, "metadata": {"version": CORE_VERSION, "status": plan["status"],
            "original_count": len(indexed), "returned_count": len(selected), **metrics}}


def build_core_result(result, *, relations, display_view):
    canonical = validate_new_result(deepcopy(result))
    links = validate_evidence_relations(relations, canonical["evidence"])
    try:
        plan = validate_plan(canonical, links, display_view["plan"], display_view["comparison"],
                             display_view["metadata"]["threshold"])
        if display_view["version"] != VIEW_VERSION or display_view["status"] != plan["status"]:
            raise ValueError("display_plan_invalid")
        return _project(canonical, links, plan)
    except (ValueError, KeyError, TypeError):
        return core._fallback(canonical, links, "representative_projection_unavailable")


def projection_metrics(result, relations, plan, comparison, threshold):
    canonical = validate_new_result(deepcopy(result))
    checked = validate_plan(canonical, relations, plan, comparison, threshold)
    metrics = _project(canonical, relations, checked)["metadata"]
    return {"projection_fallback": False, **{key: metrics[key] for key in (
        "returned_count", "aliased_count", "issue_reference_reduction", "required_dependency_count")}}
