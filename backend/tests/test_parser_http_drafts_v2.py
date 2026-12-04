"""Code drafts recognize explicit partial HTTP without inventing completeness."""
from copy import deepcopy
import json

import pytest

from app.services import parser_authoring_guidance, parser_rule_engine
from app.services import parser_http_drafts as old
from app.services import parser_http_drafts_v2 as current
from app.services.parser_rule_engine_v4 import inspect_rule, validate_bundle


@pytest.fixture(autouse=True)
def deterministic_budget(monkeypatch):
    class Budget:
        def check(self):
            pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


def inputs(separator="\r\n", wrapped=False):
    values = []
    for index, method in enumerate(("GET", "POST")):
        raw = separator.join([f"{method} /synthetic/{index} HTTP/1.1", "Host: fixture.invalid"])
        values.append({"case_id": f"c{index:03d}", "waf_vendor": "SyntheticVendor",
            "raw_payload": json.dumps({"capture": raw}) if wrapped else raw})
    return values, {"case_ids": ["original-a", "original-b"], "waf_vendor": "SyntheticVendor",
        "content_scope": "http_partial", "framing": {"kind": "none"}}


@pytest.mark.parametrize("separator", ["\r\n", r"\r\n"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_partial_head_uses_existing_reader_and_preserves_missing_boundary(separator, wrapped):
    samples, group = inputs(separator, wrapped)
    before = deepcopy((samples, group))
    assert old.compile_http_draft(samples, group) is None
    result = current.compile_http_draft_v2(samples, group)
    assert result is not None
    assert result["proposal"]["content_scope"] == "http_partial"
    rule = validate_bundle({"schema_version": "vendor-parser-bundle-v3", "selection_policy_version": "vendor-rule-selection-v3",
        "rules": [{"rule_id": "synthetic", "rule_version": 1, "waf_vendor": "SyntheticVendor",
            "definition": result["proposal"], "format_confirmation": {"scope": False, "framing": False}}]})["rules"][0]
    for sample in samples:
        row = inspect_rule(sample["raw_payload"], rule, waf_vendor="SyntheticVendor")
        assert row["match"]["status"] == "matched" and row["recognition"]["status"] == "qualified"
        assert row["source"]["valid"] is True and row["parsed"]["protocol"] == "HTTP/1.1"
        assert "headers_terminator_missing" in row["parsed"]["warnings"]
        assert row["parsed"]["normalization"]["field_states"]["body"] == "needs_confirmation"
    assert (samples, group) == before


@pytest.mark.parametrize("scope", ["http_request", "body_only"])
def test_partial_observations_do_not_change_a_different_declared_scope(scope):
    samples, group = inputs()
    group["content_scope"] = scope
    assert current.compile_http_draft_v2(samples, group) is None


@pytest.mark.parametrize("bad", ["no_protocol", "body", "two_json_requests", "mixed_layout", "unknown_vendor", "unobserved_stored_layout"])
def test_unsupported_or_ambiguous_member_keeps_the_entire_group_out_of_code_adoption(bad):
    samples, group = inputs()
    if bad == "no_protocol":
        samples[1]["raw_payload"] = "POST /synthetic\r\nHost: fixture.invalid"
    elif bad == "body":
        samples[1]["raw_payload"] = "------SyntheticBoundary\r\nAAAA"
    elif bad == "two_json_requests":
        samples[1]["raw_payload"] = json.dumps({"first": samples[1]["raw_payload"], "second": samples[0]["raw_payload"]})
    elif bad == "mixed_layout":
        samples[1]["raw_payload"] = samples[1]["raw_payload"].replace("\r\n", "#015#012")
    elif bad == "unobserved_stored_layout":
        for sample in samples:
            sample["raw_payload"] = sample["raw_payload"].replace("\r\n", "#099#099")
    else:
        samples[1]["waf_vendor"] = "AnotherVendor"
    before = deepcopy((samples, group))
    assert current.compile_http_draft_v2(samples, group) is None
    assert (samples, group) == before


def test_matching_hint_distinguishes_observed_syntax_from_whole_rule_qualification():
    samples, group = inputs()
    group["content_scope"] = "http_request"
    assert current.compile_http_draft_v2(samples, group) is None
    hint = current.common_http_match_hint(samples, group)
    assert hint and hint["validation_scope"] == "matching_only" and hint["checked_sample_count"] == 2
    assert hint["source_spans_verified"] is True
    assert "starts_with" not in json.dumps(hint["match"])


@pytest.mark.parametrize("wrapped", [False, True])
def test_sparse_stored_header_keeps_version_and_original_positions(wrapped):
    samples, group = inputs("#015#012", wrapped)
    for sample in samples:
        sample["raw_payload"] = sample["raw_payload"].replace("Host: fixture.invalid", "X-Forwarded-For: 192.0.2.10")
    before = deepcopy(samples)
    assert old.compile_http_draft(samples, group) is None
    result = current.compile_http_draft_v2(samples, group)
    assert result["proposal"]["framing"]["line_separator"] == "#015#012"
    rule = {"rule_id": "synthetic", "rule_version": 1, "waf_vendor": "SyntheticVendor",
            "definition": result["proposal"], "format_confirmation": {"scope": False, "framing": True}}
    for sample in samples:
        raw = sample["raw_payload"]
        row = inspect_rule(raw, rule, waf_vendor="SyntheticVendor")
        assert row["runtime_eligible"] and row["source"]["valid"]
        parsed = row["parsed"]
        start, end = parsed["raw_source_spans"]["protocol"][0]
        assert parsed["protocol"] == raw[start:end] == "HTTP/1.1"
        assert parsed["headers"]["x-forwarded-for"] == ["192.0.2.10"]
        assert parsed["parse_status"] == "partial" and "headers_terminator_missing" in parsed["warnings"]
        assert parsed["normalization"]["field_states"]["body"] == "needs_confirmation"
    assert samples == before
