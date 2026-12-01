"""Synthetic, static authoring checks; no provider or runtime rule changes."""
from copy import deepcopy

import pytest

from app.parser_rule_schemas_v3 import RuleProposalV3
from app.services.parser_authoring_semantics import (
    MATCH_CONTRADICTION_CODE, MATCH_SEMANTICS_POLICY, validate_match_conditions,
)
from app.services.parser_workbench_diagnostics import WorkbenchOutputError


def proposal(predicates, mode="all"):
    return RuleProposalV3.model_validate({
        "schema_version": "parser-rule-proposal-v3", "name": "Synthetic draft",
        "content_scope": "http_request", "framing": {"kind": "none"},
        "match": {mode: predicates}, "extract": {"kind": "raw_payload"},
        "capture": {"line_endings": "actual", "request_line_whitespace": "strict",
                    "skip_leading_blank_lines": False},
        "reason_ko": "합성 입력용 초안", "limitations_ko": "운영 승인 아님",
    }).model_dump(mode="json")


def prefixes(*values):
    return [{"kind": "starts_with", "value": value} for value in values]


@pytest.mark.parametrize("values", [
    ("GET", "POST"), ("GET /alpha", "GET /beta"), ("GET", "get"),
    ("GET ", " GET "), ("GET ", "GET\t"), (r"GET\n", "GET\n"),
    ("로그 가", "로그 나"), ("é", "e\u0301"), ("😀A", "😀B"),
])
def test_incompatible_literal_prefixes_are_rejected_without_rewriting(values):
    value = proposal(prefixes(*values))
    before = deepcopy(value)
    with pytest.raises(WorkbenchOutputError) as caught:
        validate_match_conditions(value)
    error = caught.value
    assert error.code == MATCH_CONTRADICTION_CODE
    assert error.stage == "rule_validation"
    assert error.issues == [{"field": "match.all", "type": MATCH_CONTRADICTION_CODE}]
    assert error.previous_rule is value
    assert value == before


@pytest.mark.parametrize("values", [
    ("GET",), ("GET", "GET"), ("GET", "GET "), ("GET /", "GET", "GET /x"),
    ("GET /x", "GET /", "GET"), (" ", " GET"), ("로그", "로그 요청"),
    ("😀", "😀A"), ("GET",) * 8,
])
def test_duplicate_or_nested_prefixes_are_compatible(values):
    value = proposal(prefixes(*values))
    before = deepcopy(value)
    assert validate_match_conditions(value) is None
    assert value == before


def test_incompatible_any_prefixes_are_valid_alternatives():
    value = proposal(prefixes("GET", "POST", " get "), mode="any")
    before = deepcopy(value)
    assert validate_match_conditions(value) is None
    assert value == before


def test_all_eight_schema_permitted_predicates_are_checked():
    value = proposal(prefixes(*(["GET"] * 7 + ["POST"])))
    with pytest.raises(WorkbenchOutputError):
        validate_match_conditions(value)


def test_other_predicate_kinds_are_not_inferred_or_executed():
    value = proposal([
        {"kind": "json_equals", "json_pointer": "/source", "value": "one"},
        {"kind": "json_equals", "json_pointer": "/source", "value": "two"},
        {"kind": "regex_match", "pattern": "["},
        {"kind": "json_string_exists", "json_pointer": "/request"},
    ])
    before = deepcopy(value)
    assert validate_match_conditions(value) is None
    assert value == before


def test_other_conditions_do_not_hide_a_prefix_contradiction():
    value = proposal([
        {"kind": "json_string_exists", "json_pointer": "/request"},
        *prefixes("GET", "POST"),
        {"kind": "regex_match", "pattern": "^HTTP"},
    ])
    with pytest.raises(WorkbenchOutputError):
        validate_match_conditions(value)


def test_exception_text_and_plain_diagnostics_never_contain_prefix_values():
    secret = "SYNTHETIC_PRIVATE_PREFIX_DO_NOT_PERSIST"
    value = proposal(prefixes(secret + "A", secret + "B"))
    with pytest.raises(WorkbenchOutputError) as caught:
        validate_match_conditions(value)
    error = caught.value
    assert error.args == (MATCH_CONTRADICTION_CODE,)
    assert secret not in repr(error)
    assert secret not in str(error)
    assert secret not in repr((error.code, error.stage, error.issues, error.failed_sample_ids))
    assert error.previous_rule == value


def test_policy_marker_is_fixed_and_independent_of_proposal_values():
    assert MATCH_SEMANTICS_POLICY == {"version": "parser-match-semantics-v1"}
