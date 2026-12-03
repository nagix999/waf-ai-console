"""Authoring guards use original source positions and harmless synthetic probes."""
from copy import deepcopy
import json

import pytest

from app.services import parser_authoring_guidance, parser_rule_engine
from app.services.parser_engine_v1 import DEFAULT_OPTIONS
from app.services.parser_http_authoring_quality import (
    FIELD_ISSUE, MATCH_ISSUE, build_http_authoring_quality, check_http_field_quality, check_regex_match_quality,
)
from app.services.parser_rule_engine_v4 import inspect_rule


@pytest.fixture(autouse=True)
def deterministic_budget(monkeypatch):
    class Budget:
        def check(self):
            pass

    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


def inputs(separator="\r\n", *, wrapped=False, tail=""):
    samples = []
    for index, (method, protocol) in enumerate((("GET", "HTTP/1.1"), ("POST", "HTTP/2"))):
        raw = separator.join([f"{method} /sample-{index}?q=x&q=y {protocol}", "Host: fixture.invalid",
            "X-Sample: first", "X-Sample: second", "", f"fixture-본문{tail}"])
        samples.append({"case_id": f"c{index:03d}", "waf_vendor": "SyntheticVendor",
            "raw_payload": json.dumps({"request": raw}) if wrapped else raw})
    group = {"case_ids": ["original-a", "original-b"], "waf_vendor": "SyntheticVendor",
        "content_scope": "http_request", "framing": {"kind": "none"}}
    return samples, group


def proposal(*, pattern=r"^(?:GET|POST)", separator=None, terminal=None, scope="http_request", wrapped=False):
    return {"schema_version": "parser-rule-proposal-v3", "name": "Fixture rule", "content_scope": scope,
        "match": {"all": [{"kind": "json_string_exists", "json_pointer": "/request"} if wrapped else
            {"kind": "regex_match", "pattern": pattern}]},
        "extract": {"kind": "json_string", "json_pointer": "/request"} if wrapped else {"kind": "raw_payload"},
        "framing": {"kind": "capture_layout", "line_separator": separator, "terminal_marker": terminal}
            if separator or terminal else {"kind": "none"},
        "capture": dict(DEFAULT_OPTIONS), "reason_ko": "", "limitations_ko": ""}


@pytest.mark.parametrize("separator", ["\r\n", "\n", r"\r\n", r"\n", "#015#012", " /@/ "])
def test_check_rejects_method_only_or_boundary_omitting_patterns(separator):
    samples, group = inputs(separator)
    original = deepcopy((samples, group))
    checks = build_http_authoring_quality(samples, group)
    assert checks.match_hint is not None and checks.match_hint["checked_sample_count"] == 2
    broad = {"field": "match", "type": MATCH_ISSUE}
    for pattern in (r"^(?:GET|POST)", r"^[A-Z]+ /[^ ]+", r"^[A-Z]+ /[^ ]+ HTTP/[0-9](?:\.[0-9])?"):
        assert check_regex_match_quality(proposal(pattern=pattern), checks) == [broad]
    assert check_regex_match_quality({"match": checks.match_hint["match"]}, checks) == []
    assert (samples, group) == original


def test_version_dot_and_start_line_must_not_match_malformed_values():
    samples, group = inputs("#015#012")
    checks = build_http_authoring_quality(samples, group)
    careless = r"(?s)^[A-Z]+ .+ HTTP/1.1#015#012.*$"
    assert check_regex_match_quality(proposal(pattern=careless), checks) == [
        {"field": "match", "type": MATCH_ISSUE}]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("separator", ["\r\n", r"\r\n", "#015#012", "/@/"])
def test_field_values_and_source_ranges_are_checked_independently_of_match(separator, wrapped):
    samples, group = inputs(separator, wrapped=wrapped)
    checks = build_http_authoring_quality(samples, group)
    sample = samples[0]
    rule = proposal(separator=None if separator == "\r\n" else separator, wrapped=wrapped)
    row = inspect_rule(sample["raw_payload"], rule)
    assert check_http_field_quality(sample["case_id"], row, checks) == []
    row["parsed"]["protocol"] = None
    row["parsed"]["query"].reverse()
    row["parsed"]["headers"]["x-sample"].pop()
    row["parsed"]["raw_source_spans"]["body"] = [[0, 1]]
    assert check_http_field_quality(sample["case_id"], row, checks) == [
        {"field": field, "type": FIELD_ISSUE} for field in ("protocol", "query", "body", "headers")]
    if wrapped:
        assert check_regex_match_quality(proposal(), checks) == []


def test_independently_observed_request_cannot_be_reclassified_as_body_only():
    samples, group = inputs()
    checks = build_http_authoring_quality(samples, group)
    sample = samples[0]
    row = inspect_rule(sample["raw_payload"], proposal(scope="body_only"))
    issues = check_http_field_quality(sample["case_id"], row, checks)
    assert {item["field"] for item in issues} == {"method", "uri", "protocol", "query", "headers", "body"}
    assert all(item["type"] == FIELD_ISSUE for item in issues)


def test_true_partial_keeps_observed_header_without_requiring_protocol_or_body():
    samples, group = inputs()
    group["content_scope"] = "http_partial"
    for sample in samples:
        sample["raw_payload"] = "GET /partial\r\nHost: fixture.invalid"
    checks = build_http_authoring_quality(samples, group)
    assert checks.match_hint is None
    sample = samples[0]
    row = inspect_rule(sample["raw_payload"], proposal(scope="http_partial"))
    assert check_http_field_quality(sample["case_id"], row, checks) == []
    row["parsed"]["headers"].clear()
    assert check_http_field_quality(sample["case_id"], row, checks) == [{"field": "headers", "type": FIELD_ISSUE}]


def test_possible_end_marker_is_not_imposed_before_confirmation():
    samples, group = inputs("/@/", tail="/@/")
    sample = samples[0]
    rule = proposal(separator="/@/", terminal="/@/")
    row = inspect_rule(sample["raw_payload"], rule)
    assert check_http_field_quality(sample["case_id"], row, build_http_authoring_quality(samples, group)) == []
    group.update(framing=rule["framing"], format_confirmation={"scope": True, "framing": True})
    checks = build_http_authoring_quality(samples, group)
    assert check_http_field_quality(sample["case_id"], row, checks) == []
    untrimmed = inspect_rule(sample["raw_payload"], proposal(separator="/@/"))
    assert check_http_field_quality(sample["case_id"], untrimmed, checks) == [{"field": "body", "type": FIELD_ISSUE}]


@pytest.mark.parametrize("invalid_source", ["holdout", "verdict", "foreign_vendor", "incomplete_membership", "body_only"])
def test_only_the_original_authoring_group_is_examined(invalid_source):
    samples, group = inputs()
    if invalid_source == "holdout":
        samples[0]["role"] = "holdout"
    elif invalid_source == "verdict":
        samples[0]["expected_verdict"] = "false_positive"
    elif invalid_source == "foreign_vendor":
        samples[0]["waf_vendor"] = "other"
    elif invalid_source == "incomplete_membership":
        samples.pop()
    else:
        group["content_scope"] = "body_only"
    assert build_http_authoring_quality(samples, group) is None


def test_mixed_layout_does_not_supply_a_common_match():
    samples, group = inputs()
    samples[1]["raw_payload"] = samples[1]["raw_payload"].replace("\r\n", "#015#012")
    checks = build_http_authoring_quality(samples, group)
    assert checks.match_hint is None and check_regex_match_quality(proposal(), checks) == []
