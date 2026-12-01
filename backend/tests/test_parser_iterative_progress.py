"""Global progress counts only unique authoring cases and safe diagnostics."""
from copy import deepcopy
import json

import pytest

from app.services.parser_iterative_progress import project_global, project_history


def progress():
    return {"schema_version": "parser-iterative-progress-v1", "scope": "authoring", "total": 3, "target_total": 2,
        "passed": 1, "failed": 1, "unchecked": 1, "remaining": 2, "round": 1, "max_rounds": 2,
        "call_count": 3, "call_limit": 20, "stop_reason": None, "cases": [
            {"case_id": "source-a", "status": "passed", "match_status": "matched", "extraction_status": "success",
                "recognition_status": "qualified", "source_valid": True, "code": "parser_rule_qualified"},
            {"case_id": "source-b", "status": "failed", "match_status": "not_matched", "extraction_status": "success",
                "recognition_status": "qualified", "source_valid": True, "code": "parser_prefix_mismatch"},
            {"case_id": "source-c", "status": "pending"}]}


def test_global_progress_preserves_authoritative_full_denominator_and_strips_source_values():
    value = progress()
    value["raw_payload"] = "SYNTHETIC_PRIVATE_VALUE"
    value["cases"][1].update(raw_payload="SYNTHETIC_PRIVATE_VALUE", issues=["SYNTHETIC_PRIVATE_VALUE"])
    value["cases"][1]["warning_codes"] = ["headers_terminator_missing", "SYNTHETIC_PRIVATE_VALUE"]
    result = project_global(value, {"source-a", "source-b", "source-c"})
    assert result["total"] == 3 and result["target_total"] == 2
    assert result["remaining"] == 2 and result["cases"][1]["warning_codes"] == ["headers_terminator_missing"]
    assert "SYNTHETIC_PRIVATE_VALUE" not in json.dumps(result)


@pytest.mark.parametrize("change", ["total", "sum", "remaining", "duplicate", "heldout", "source", "round", "budget", "stop"])
def test_invalid_global_claim_is_not_projected(change):
    value = progress()
    if change == "total": value["total"] = 4
    elif change == "sum": value["unchecked"] = 0
    elif change == "remaining": value["remaining"] = 1
    elif change == "duplicate": value["cases"][2]["case_id"] = "source-a"
    elif change == "heldout": value["cases"][2]["case_id"] = "hidden-holdout"
    elif change == "source": value["cases"][0]["source_valid"] = False
    elif change == "round": value["round"] = 3
    elif change == "budget": value["call_limit"] = 1000
    else: value["stop_reason"] = {"raw": "SYNTHETIC_PRIVATE_VALUE"}
    assert project_global(value, {"source-a", "source-b", "source-c"}) is None


def test_multiple_parent_two_round_history_is_bounded_and_does_not_sum_duplicate_logs():
    value = {"schema_version": "parser-iterative-authoring-v1", "job_id": "job-a", "round_count": 2,
        "lineage": [{"round": 1, "parent_group_ids": ["a", "b"], "child_group_ids": ["merged"], "moved_count": 3},
            {"round": 2, "parent_group_ids": ["merged"], "child_group_ids": ["final"], "moved_count": 2}],
        "stops": [{"round": 2, "code": "completed"}]}
    assert project_history(value)["round_count"] == 2
    value["stops"][0]["code"] = {"raw": "SYNTHETIC_PRIVATE_VALUE"}
    assert project_history(value) is None
