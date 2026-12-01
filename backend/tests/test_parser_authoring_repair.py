"""Bounded correction data does not rewrite a rejected rule."""
from copy import deepcopy

from app.services.parser_authoring_repair import MATCH_REPAIR_INSTRUCTIONS, MATCH_REPAIR_POLICY, match_repair_context
from app.services.parser_workbench_jobs_v2 import SEMANTIC_RULE_INSTRUCTIONS
from test_parser_authoring_match_contract import proposal


def test_repair_identifies_original_condition_indexes_and_preserves_non_match_fields():
    value = proposal(conflicting=True)
    value["match"]["all"].insert(0, {"kind": "json_string_exists", "json_pointer": "/capture"})
    before = deepcopy(value)
    result = match_repair_context(value)
    assert result["schema_version"] == MATCH_REPAIR_POLICY["version"]
    assert result["conflicting_condition_indexes"] == [[1, 2]]
    assert result["condition_index_base"] == 0 and result["allowed_change"] == "match"
    assert set(result["preserved_fields"]) == {"extract", "capture", "content_scope", "framing"}
    result["preserved_fields"]["extract"]["kind"] = "synthetic-mutated-copy"
    assert value == before


def test_repair_plan_contains_all_bounded_conflicts_without_prefix_values():
    value = proposal()
    value["match"] = {"all": [{"kind": "starts_with", "value": f"SYNTHETIC_PRIVATE_PREFIX_{index} "} for index in range(8)]}
    result = match_repair_context(value)
    assert len(result["conflicting_condition_indexes"]) == 28
    assert all(0 <= left < right < 8 for left, right in result["conflicting_condition_indexes"])
    assert "SYNTHETIC_PRIVATE_PREFIX_" not in repr(result)


def test_source_checked_candidate_is_optional_and_labeled_only_matching():
    value = proposal(conflicting=True)
    candidate = {"match": proposal()["match"], "validation_scope": "matching_only",
        "checked_sample_count": 5, "source_spans_verified": True}
    result = match_repair_context(value, candidate)
    assert result["observed_match_candidate"] == candidate
    result["observed_match_candidate"]["match"]["all"].clear()
    assert candidate["match"] == proposal()["match"]
    assert "observed_match_candidate" not in match_repair_context(value)
    assert len(MATCH_REPAIR_INSTRUCTIONS) < len(SEMANTIC_RULE_INSTRUCTIONS)
