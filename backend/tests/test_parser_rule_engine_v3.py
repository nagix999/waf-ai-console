"""Synthetic-only normalization, confirmation and source-provenance checks."""
from copy import deepcopy
import json

import pytest
from pydantic import ValidationError

from app.agent.evidence import EvidenceSourceResolver
from app.parser_rule_schemas_v2 import RuleProposalV2, VendorRuleBundleV2
from app.services import parser_rule_engine as old_engine
from app.services import parser_rule_engine_v3 as engine
from app.services.http_parser import parse_http_payload
from app.services.parser_engine_v1 import DEFAULT_OPTIONS, valid_source_spans


REQUEST = "POST /api?q=one HTTP/1.1\r\nHost: fixture\r\n\r\nabc"


def proposal(*, scope="http_request", framing=None, match=None, extract=None, capture=None):
    return {"schema_version": "parser-rule-proposal-v2", "name": "합성 형식",
        "content_scope": scope, "framing": framing or {"kind": "none"},
        "match": match or {"all": [{"kind": "starts_with", "value": "POST "}]},
        "extract": extract or {"kind": "raw_payload"}, "capture": capture or dict(DEFAULT_OPTIONS),
        "reason_ko": "합성 입력 구조", "limitations_ko": "운영 검증 전 초안"}


def rule(identifier="r1", *, definition=None, confirmations=None, **kwargs):
    return {"rule_id": identifier, "rule_version": 1, "waf_vendor": "Vendor A",
        "definition": definition or proposal(**kwargs),
        **({"format_confirmation": confirmations} if confirmations is not None else {})}


def bundle(*rules):
    return {"schema_version": "vendor-parser-bundle-v2",
        "selection_policy_version": "vendor-rule-selection-v2", "rules": list(rules) or [rule()]}


def parse(raw, definition=None, vendor="Vendor A"):
    return engine.parse_rule_bundle(raw, definition or bundle(), waf_vendor=vendor)


def body_rule(identifier="r-body", *, framing=None, confirmations=None, extract=None, match=None):
    return rule(identifier, scope="body_only", framing=framing, extract=extract,
        match=match or {"all": [{"kind": "starts_with", "value": "{"}]},
        confirmations=confirmations)


def assert_fallback(raw, result, reason=None):
    assert result["capture_selection"]["status"] == "generic_fallback"
    if reason:
        assert result["capture_selection"]["reason_code"] == reason
    assert {key: value for key, value in result.items() if key != "capture_selection"} == parse_http_payload(raw)


def test_schema_closed_server_confirmations_not_model_assignable():
    assert RuleProposalV2.model_json_schema()["additionalProperties"] is False
    for field in ("format_confirmation", "rule_id", "waf_vendor", "raw_source_spans", "code", "priority"):
        value = proposal()
        value[field] = True
        with pytest.raises(ValidationError):
            RuleProposalV2.model_validate(value)
    value = bundle(body_rule())
    canonical = engine.validate_bundle(value)
    assert canonical["rules"][0]["format_confirmation"] == {"scope": False, "framing": False}
    assert engine.validate_bundle(canonical) == canonical


@pytest.mark.parametrize("change", [
    {"content_scope": "unknown"}, {"framing": {"kind": "replace_all", "value": "/@/"}},
    {"framing": {"kind": "terminal_marker", "value": ""}},
    {"framing": {"kind": "terminal_marker", "value": "x" * 257}},
    {"framing": {"kind": "terminal_marker", "value": "\x00"}},
    {"framing": {"kind": "reserved_separator", "value": "not-reserved"}},
])
def test_no_free_transform_or_unknown_scope(change):
    with pytest.raises(ValidationError):
        RuleProposalV2.model_validate({**proposal(), **change})


def test_body_only_draft_preview_is_not_runtime_approval():
    raw = '{"message":"hello"}'
    item = body_rule()
    preview = engine.inspect_rule(raw, item, waf_vendor="Vendor A")
    assert preview["match"]["status"] == "matched"
    assert preview["extraction"]["status"] == "success"
    assert preview["recognition"]["status"] == "qualified"
    assert preview["preview_only"] is True
    assert preview["confirmation_required"] == ["scope"]
    assert preview["runtime_eligible"] is False
    assert preview["parsed"]["normalization"]["field_states"]["method"] == "needs_confirmation"
    result = parse(raw, bundle(item))
    assert_fallback(raw, result, "parser_no_qualified_rule")
    assert result["capture_selection"]["candidates"][0]["reason_code"] == "parser_format_confirmation_required"


@pytest.mark.parametrize("raw", ['{"message":"hello"}', '{"message":"/@/"}/@/', '{"a":"x/@/y","b":"/@/"}'])
def test_confirmed_body_only_keeps_every_literal_marker(raw):
    result = parse(raw, bundle(body_rule(confirmations={"scope": True, "framing": False})))
    assert result["capture_selection"]["status"] == "matched"
    assert result["parse_status"] == "partial"
    assert result["body"] == raw
    assert result["method"] is None and result["uri"] is None and result["protocol"] is None
    assert result["headers"] == {} and result["query"] == [] and result["request_line"] == ""
    assert result["raw_source_spans"] == {"body": [[0, len(raw)]]}
    assert result["normalization"]["field_states"] == {
        "method": "not_collected", "request_target": "not_collected", "protocol": "not_collected",
        "headers": "not_collected", "query": "not_collected", "body": "extracted"}
    assert result["normalization"]["framing"]["excluded_spans"] == []
    assert valid_source_spans(raw, result)
    assert EvidenceSourceResolver(raw, {}, result).matches("payload.body", raw)


NON_JSON_BODIES = [
    ("plain text with 한글 😀\r\nsecond line", "plain text"),
    ("/@/plain text with literal framing", "/@/plain text"),
    ("plain text /@/ in the middle /@/", "plain text"),
    ("------WebKitFormBoundaryalpha\r\nContent-Disposition: form-data; name=\"junk\"\r\n\r\n" + "A" * 257,
     "------WebKitFormBoundary"),
    ("------WebKitFormBoundarybeta\r\nContent-Disposition: form-data; name=\"message\"\r\n\r\n한글 😀/@/\r\n"
     "------WebKitFormBoundarybeta--", "------WebKitFormBoundary"),
    ("------WebKitFormBoundrygamma\r\nContent-Disposition: form-data; name=\"junk\"\r\n\r\n" + "A" * 129 + "/@/",
     "------WebKitFormBoundry"),
]


@pytest.mark.parametrize("raw,prefix", NON_JSON_BODIES)
def test_confirmed_non_json_body_preserves_full_text_without_invented_http(raw, prefix):
    item = body_rule(match={"all": [{"kind": "starts_with", "value": prefix}]},
        confirmations={"scope": True, "framing": False})
    result = parse(raw, bundle(item))
    assert result["capture_selection"]["status"] == "matched"
    assert result["body"] == raw
    assert result["raw_source_spans"] == {"body": [[0, len(raw)]]}
    assert result["method"] is None and result["uri"] is None and result["protocol"] is None
    assert result["headers"] == {} and result["query"] == [] and result["request_line"] == ""
    assert result["normalization"]["field_states"] == {
        "method": "not_collected", "request_target": "not_collected", "protocol": "not_collected",
        "headers": "not_collected", "query": "not_collected", "body": "extracted"}
    # Body recognition neither validates multipart completeness nor diagnoses
    # truncation or maliciousness. Part headers remain inside the original body.
    assert result["parse_status"] == "partial" and result["warnings"] == ["capture_body_only"]
    assert result["normalization"]["framing"]["excluded_spans"] == []
    assert valid_source_spans(raw, result)
    assert EvidenceSourceResolver(raw, {}, result).matches("payload.body", raw)


@pytest.mark.parametrize("raw,prefix", NON_JSON_BODIES)
def test_non_json_body_preview_never_grants_missing_human_scope_confirmation(raw, prefix):
    item = body_rule(match={"all": [{"kind": "starts_with", "value": prefix}]})
    diagnostic = engine.inspect_rule(raw, item, waf_vendor="Vendor A")
    assert diagnostic["parsed"]["body"] == raw
    assert diagnostic["source"]["valid"] and diagnostic["recognition"]["status"] == "qualified"
    assert diagnostic["confirmation_required"] == ["scope"] and not diagnostic["runtime_eligible"]
    assert diagnostic["parsed"]["normalization"]["field_states"]["method"] == "needs_confirmation"
    assert_fallback(raw, parse(raw, bundle(item)), "parser_no_qualified_rule")


def test_body_only_does_not_upgrade_http_looking_body_content():
    raw = "POST /looks-like HTTP/1.1\r\nHost: body-text\r\n\r\ncontent"
    item = body_rule(match={"all": [{"kind": "starts_with", "value": "POST "}]},
                     confirmations={"scope": True, "framing": False})
    result = parse(raw, bundle(item))
    assert result["method"] is None and result["body"] == raw
    assert "request_line" not in result["raw_source_spans"]


def test_json_body_unicode_escapes_keep_original_source_tokens():
    raw = json.dumps({"body": '{"값":"😀/@/"}'}, ensure_ascii=True)
    item = body_rule(match={"all": [{"kind": "json_string_exists", "json_pointer": "/body"}]},
        extract={"kind": "json_string", "json_pointer": "/body"},
        confirmations={"scope": True, "framing": False})
    result = parse(raw, bundle(item))
    start, end = result["raw_source_spans"]["body"][0]
    assert result["body"] == raw[start:end]
    assert "\\ud83d\\ude00" in result["body"]
    assert result["capture_extraction"]["transformed"] is True
    assert valid_source_spans(raw, result)
    resolver = EvidenceSourceResolver(raw, {}, result)
    assert resolver.matches("payload.body", "\\ud83d\\ude00")
    assert not resolver.matches("payload.body", "😀")


def test_terminal_marker_requires_separate_framing_confirmation():
    raw = '{"v":"a/@/b"}/@/'
    item = body_rule(framing={"kind": "terminal_marker", "value": "/@/"},
                     confirmations={"scope": True, "framing": False})
    preview = engine.inspect_rule(raw, item, waf_vendor="Vendor A")
    assert preview["parsed"]["body"] == '{"v":"a/@/b"}'
    assert preview["confirmation_required"] == ["framing"]
    assert preview["runtime_eligible"] is False
    assert_fallback(raw, parse(raw, bundle(item)), "parser_no_qualified_rule")
    item["format_confirmation"]["framing"] = True
    result = parse(raw, bundle(item))
    assert result["body"] == '{"v":"a/@/b"}'
    assert result["normalization"]["framing"]["excluded_spans"] == [[len(raw) - 3, len(raw)]]
    assert result["raw_source_spans"]["body"] == [[0, len(raw) - 3]]


def test_terminal_marker_never_removes_an_internal_occurrence_or_multiple_suffixes():
    framing = {"kind": "terminal_marker", "value": "/@/"}
    item = body_rule(framing=framing, confirmations={"scope": True, "framing": True})
    raw = '{"v":"/@/"}'
    result = parse(raw, bundle(item))
    assert_fallback(raw, result, "parser_no_qualified_rule")
    assert result["capture_selection"]["candidates"][0]["reason_code"] == "parser_terminal_marker_missing"
    raw = '{"v":1}/@//@/'
    result = parse(raw, bundle(item))
    assert result["body"] == '{"v":1}/@/'


def test_terminal_only_source_is_not_accepted_as_empty_body():
    item = body_rule(match={"all": [{"kind": "starts_with", "value": "/@/"}]},
        framing={"kind": "terminal_marker", "value": "/@/"},
        confirmations={"scope": True, "framing": True})
    result = parse("/@/", bundle(item))
    assert result["capture_selection"]["candidates"][0]["reason_code"] == "parser_extraction_empty"


def test_ordinary_http_preserves_literal_markers_in_target_headers_and_body():
    raw = "POST /a/@/b HTTP/1.1\r\nHost: fixture\r\nX-Value: /@/\r\n\r\ntext/@/"
    result = parse(raw)
    for key, value in parse_http_payload(raw).items():
        assert result[key] == value
    assert result["normalization"]["framing"]["kind"] == "none"


def test_explicit_reserved_separator_only_changes_proven_head_boundaries():
    raw = "POST /a/@/b HTTP/1.1/@/Host: fixture/@/X-Value: yes/@//@/body/@/literal/@/"
    item = rule(framing={"kind": "reserved_separator", "value": "/@/"},
                confirmations={"scope": True, "framing": True})
    result = parse(raw, bundle(item))
    assert result["capture_selection"]["status"] == "matched"
    assert result["uri"] == "/a/@/b"
    assert result["headers"] == {"host": ["fixture"], "x-value": ["yes"]}
    assert result["body"] == "body/@/literal/@/"
    excluded = result["normalization"]["framing"]["excluded_spans"]
    assert len(excluded) == 4
    assert all(raw[start:end] == "/@/" for start, end in excluded)
    assert result["raw_source_spans"]["body"] == [[raw.index("body"), len(raw)]]
    assert valid_source_spans(raw, result)


@pytest.mark.parametrize("raw", ["POST / HTTP/1.1/@/Host: fixture", "POST / HTTP/1.1/@/bad field/@//@/x",
                                    "POST / HTTP/1.1\r\nHost: fixture\r\n\r\n/@/"])
def test_reserved_separator_cannot_guess_an_unrecognized_structure(raw):
    item = rule(framing={"kind": "reserved_separator", "value": "/@/"},
                confirmations={"scope": True, "framing": True})
    result = parse(raw, bundle(item))
    assert_fallback(raw, result, "parser_no_qualified_rule")
    assert result["capture_selection"]["candidates"][0]["reason_code"] == "parser_separator_structure_unconfirmed"


def test_body_only_cannot_apply_http_separator_or_implicit_body_decoding():
    for item in (body_rule(framing={"kind": "reserved_separator", "value": "/@/"}),
        rule(scope="body_only", capture={**DEFAULT_OPTIONS, "line_endings": "escaped_lf"})):
        with pytest.raises(engine.ParserRuleError, match="^parser_framing_capture_unsupported$"):
            engine.validate_bundle(bundle(item))


def test_full_http_quality_not_weakened_by_partial_scope():
    raw = "POST /api"
    full = parse(raw)
    assert_fallback(raw, full, "parser_no_qualified_rule")
    partial = parse(raw, bundle(rule(scope="http_partial")))
    assert partial["capture_selection"]["status"] == "matched"
    assert partial["method"] == "POST" and partial["uri"] == "/api"
    assert partial["protocol"] is None
    assert partial["normalization"]["field_states"]["body"] == "needs_confirmation"
    assert partial["normalization"]["field_states"]["headers"] == "needs_confirmation"
    raw = "POST meaningless"
    assert_fallback(raw, parse(raw, bundle(rule(scope="http_partial"))), "parser_no_qualified_rule")


def test_match_failure_and_successful_extraction_are_independently_visible():
    raw = json.dumps({"request": REQUEST})
    item = rule(extract={"kind": "json_string", "json_pointer": "/request"})
    preview = engine.inspect_rule(raw, item, waf_vendor="Vendor A")
    assert preview["match"]["status"] == "not_matched"
    assert preview["extraction"]["status"] == "success"
    assert preview["recognition"]["status"] == "qualified"
    assert preview["runtime_eligible"] is False
    assert preview["parsed"]["method"] == "POST"
    assert_fallback(raw, parse(raw, bundle(item)), "parser_no_qualified_rule")


def test_match_success_does_not_hide_extraction_failure_or_leak_values():
    raw = '{"secret":"never-echo-this"}'
    item = rule(match={"all": [{"kind": "starts_with", "value": "{"}]},
                extract={"kind": "json_string", "json_pointer": "/request"})
    preview = engine.inspect_rule(raw, item, waf_vendor="Vendor A")
    assert preview["match"]["status"] == "matched"
    assert preview["extraction"]["code"] == "parser_json_pointer_missing"
    assert preview["parsed"] is None
    assert "never-echo-this" not in json.dumps(preview)


def test_condition_any_coverage_is_not_confused_with_individual_matching():
    item = rule(match={"any": [{"kind": "starts_with", "value": "GET "},
                               {"kind": "starts_with", "value": "POST "}]})
    preview = engine.inspect_rule(REQUEST, item, waf_vendor="Vendor A")
    assert preview["match"]["status"] == "matched"
    assert [check["matched"] for check in preview["match"]["checks"]] == [False, True]


def test_bare_proposal_and_wrong_vendor_preview_do_not_grant_eligibility():
    preview = engine.inspect_rule(REQUEST, proposal(), waf_vendor="Vendor A")
    assert preview["recognition"]["status"] == "qualified"
    assert preview["runtime_eligible"] is False
    preview = engine.inspect_rule(REQUEST, rule(), waf_vendor="Vendor B")
    assert preview["runtime_eligible"] is False
    assert_fallback(REQUEST, parse(REQUEST, vendor="Vendor B"), "parser_vendor_unmatched")


def test_different_qualified_scopes_fallback_instead_of_ranking_by_fields():
    body = body_rule(match={"all": [{"kind": "starts_with", "value": "POST "}]},
                     confirmations={"scope": True, "framing": False})
    assert_fallback(REQUEST, parse(REQUEST, bundle(rule(), body)), "parser_rule_ambiguous")


def test_equivalent_rules_select_stable_id_without_duplicating_parsed_values():
    result = parse(REQUEST, bundle(rule("z"), rule("a")))
    assert result["capture_selection"]["status"] == "equivalent"
    assert result["capture_selection"]["rule_id"] == "a"


def test_ambiguous_different_original_occurrences_do_not_collapse():
    raw = json.dumps({"a": REQUEST, "b": REQUEST})
    rules = [rule(key, match={"all": [{"kind": "json_string_exists", "json_pointer": "/" + key}]},
                  extract={"kind": "json_string", "json_pointer": "/" + key}) for key in ("a", "b")]
    assert_fallback(raw, parse(raw, bundle(*rules)), "parser_rule_ambiguous")


@pytest.mark.parametrize("raw", ['{"body":"a","body":"b"}', '{"body":"\\ud800"}'])
def test_duplicate_json_keys_or_invalid_unicode_never_become_body_provenance(raw):
    item = body_rule(match={"all": [{"kind": "starts_with", "value": "{"}]},
        extract={"kind": "json_string", "json_pointer": "/body"},
        confirmations={"scope": True, "framing": False})
    result = parse(raw, bundle(item))
    assert_fallback(raw, result, "parser_no_qualified_rule")


def test_v1_in_v2_bundle_preserves_legacy_output_fields():
    old = proposal()
    old["schema_version"] = "parser-rule-proposal-v1"
    del old["content_scope"], old["framing"]
    item = rule(definition=old)
    old_bundle = {"schema_version": "vendor-parser-bundle-v1",
                  "selection_policy_version": "vendor-rule-selection-v1", "rules": [deepcopy(item)]}
    before = old_engine.parse_rule_bundle(REQUEST, old_bundle, waf_vendor="Vendor A")
    after = parse(REQUEST, bundle(item))
    for key, value in before.items():
        if key != "capture_selection":
            assert after[key] == value


def test_irrelevant_confirmation_flags_do_not_make_identical_http_rules_ambiguous():
    old = proposal()
    old["schema_version"] = "parser-rule-proposal-v1"
    del old["content_scope"], old["framing"]
    result = parse(REQUEST, bundle(rule("legacy", definition=old),
        rule("new", confirmations={"scope": True, "framing": True})))
    assert result["capture_selection"]["status"] == "equivalent"


def test_unknown_field_is_not_failure_but_observed_invalid_header_is():
    partial = parse("POST /api", bundle(rule(scope="http_partial")))
    assert partial["normalization"]["field_states"]["protocol"] == "needs_confirmation"
    raw = "POST /api HTTP/1.1\r\ninvalid-header-line\r\n\r\n"
    result = parse(raw)
    assert result["normalization"]["field_states"]["headers"] == "extraction_failed"


def test_sources_and_schema_limits_are_enforced_before_extraction():
    raw = "{" + "a" * MAX_SOURCE_CHARS
    assert_fallback(raw, parse(raw, bundle(body_rule())), "parser_rule_source_limit")
    for value in (bundle(*[rule(str(index)) for index in range(21)]), bundle(rule(), rule())):
        with pytest.raises(engine.ParserRuleError, match="^parser_rule_bundle_invalid$"):
            engine.validate_bundle(value)


MAX_SOURCE_CHARS = engine.MAX_SOURCE_BYTES
