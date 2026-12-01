"""Closed authoring diagnoses and draft provenance, using synthetic records."""
from copy import deepcopy
import json

import pytest

from app.services.parser_workbench_progress import project_progress


def progress():
    return {"schema_version": "parser-authoring-progress-v1", "sequence": 2,
        "phase": "checking", "attempt": 0, "checked": 1, "total": 1,
        "passed": 0, "failed": 1, "cases": [{"case_id": "author1", "status": "failed",
            "match_status": "not_matched", "extraction_status": "success",
            "recognition_status": "failed", "source_valid": True,
            "code": "parser_rule_not_matched"}]}


def test_independent_failure_codes_and_known_warnings_survive_projection():
    record = progress()
    record["cases"][0].update(match_code="parser_prefix_mismatch", extraction_code="ok",
        recognition_code="parser_request_not_qualified", warning_codes=[
            "request_protocol_not_recognized", "headers_terminator_missing", "escaped_line_endings_not_decoded"])
    record["proposal_source"] = "code"
    before = deepcopy(record)
    actual = project_progress(record, {"author1"})
    assert actual == before
    assert actual["attempt"] == 0 and actual["proposal_source"] == "code"
    assert actual["cases"][0]["match_code"] != actual["cases"][0]["recognition_code"]
    assert record == before, "Reading diagnoses must not rewrite encrypted history"


def test_old_records_keep_their_missing_diagnoses_and_source():
    original = progress()
    assert project_progress(original, {"author1"}) == original
    for field in ("match_code", "extraction_code", "recognition_code", "warning_codes"):
        assert field not in project_progress(original, {"author1"})["cases"][0]
    assert "proposal_source" not in project_progress(original, {"author1"})


@pytest.mark.parametrize("field", ["match_code", "extraction_code", "recognition_code"])
def test_stage_fields_never_copy_free_text_or_structures(field):
    record = progress()
    record["cases"][0][field] = {"message": "PRIVATE SOURCE"}
    assert project_progress(record, {"author1"})["cases"][0][field] == "unrecorded_error"
    record["cases"][0][field] = "PRIVATE MODEL OUTPUT"
    result = project_progress(record, {"author1"})
    assert result["cases"][0][field] == "unrecorded_error"
    assert "PRIVATE" not in json.dumps(result)


def test_warning_projection_is_bounded_deduplicated_and_contains_only_fixed_codes():
    record = progress()
    record["cases"][0]["warning_codes"] = ["PRIVATE BODY", "escaped_line_endings_not_decoded",
        "escaped_line_endings_not_decoded", {"secret": "PRIVATE COOKIE"}, "headers_terminator_missing"]
    result = project_progress(record, {"author1"})
    assert result["cases"][0]["warning_codes"] == ["escaped_line_endings_not_decoded", "headers_terminator_missing"]
    assert "PRIVATE" not in json.dumps(result)
    record["cases"][0]["warning_codes"] = ["PRIVATE BODY"] * 12 + ["request_line_not_recognized"]
    assert project_progress(record, {"author1"})["cases"][0]["warning_codes"] == []
    record["cases"][0]["warning_codes"] = "PRIVATE BODY"
    assert "warning_codes" not in project_progress(record, {"author1"})["cases"][0]


@pytest.mark.parametrize("value", ["PRIVATE MODEL", {"secret": "PRIVATE"}, [], 1, None])
def test_unknown_draft_source_is_omitted_without_guessing_model(value):
    record = progress()
    record["proposal_source"] = value
    projected = project_progress(record, {"author1"})
    assert "proposal_source" not in projected
    assert "PRIVATE" not in json.dumps(projected)


def test_model_source_and_advisory_warnings_do_not_change_passed_qualification():
    record = progress()
    record.update(proposal_source="model", passed=1, failed=0)
    record["cases"][0].update(status="passed", match_status="matched", recognition_status="qualified",
        code="parser_rule_qualified", match_code="ok", extraction_code="ok", recognition_code="parser_rule_qualified",
        warning_codes=["capture_extracted_not_wire_format", "capture_http_partial"])
    result = project_progress(record, {"author1"})
    assert result["cases"][0]["status"] == "passed"
    assert result["cases"][0]["warning_codes"] == ["capture_extracted_not_wire_format", "capture_http_partial"]
