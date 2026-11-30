"""Synthetic capture-layout boundaries; no model, service or operational data."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agent.evidence import EvidenceSourceResolver
from app.parser_rule_schemas_v3 import CaptureLayout, RuleProposalV3, VendorRuleBundleV3
from app.services import parser_rule_engine_v3 as historical
from app.services import parser_rule_engine_v4 as engine
from app.services.http_parser import parse_http_payload
from app.services.parser_engine_v1 import DEFAULT_OPTIONS, valid_source_spans


def proposal(*, separator="#015#012", terminal="/@/", scope="http_request", **changes):
    return {"schema_version": "parser-rule-proposal-v3", "name": "합성 수집 형식", "content_scope": scope,
        "framing": {"kind": "capture_layout", "line_separator": separator, "terminal_marker": terminal},
        "match": {"all": [{"kind": "starts_with", "value": "POST "}]},
        "extract": {"kind": "raw_payload"}, "capture": dict(DEFAULT_OPTIONS),
        "reason_ko": "사람이 확인할 수집 경계 초안", "limitations_ko": "HTTP 수집 완전성은 확인하지 않습니다.", **changes}


def rule(identifier="r1", *, confirmed=True, definition=None, **changes):
    return {"rule_id": identifier, "rule_version": 1, "waf_vendor": "SyntheticVendor",
        "definition": definition or proposal(**changes), "format_confirmation": {"scope": confirmed, "framing": confirmed}}


def bundle(*rules):
    return {"schema_version": "vendor-parser-bundle-v3", "selection_policy_version": "vendor-rule-selection-v3",
        "rules": list(rules) or [rule()]}


def parse(raw, *rules):
    return engine.parse_rule_bundle(raw, bundle(*rules), waf_vendor="SyntheticVendor")


def assert_fallback(raw, result, reason="parser_no_qualified_rule"):
    assert result["capture_selection"]["status"] == "generic_fallback"
    assert result["capture_selection"]["reason_code"] == reason
    assert {k: v for k, v in result.items() if k != "capture_selection"} == parse_http_payload(raw)


def test_closed_layout_contract_and_shared_token_roles():
    value = CaptureLayout(kind="capture_layout", line_separator="/@/", terminal_marker="/@/")
    assert value.model_dump() == {"kind": "capture_layout", "line_separator": "/@/", "terminal_marker": "/@/"}
    assert RuleProposalV3.model_json_schema()["additionalProperties"] is False
    assert VendorRuleBundleV3.model_json_schema()["additionalProperties"] is False
    canonical = engine.validate_bundle(bundle())
    assert canonical == engine.validate_bundle(canonical)
    for key in ("format_confirmation", "raw_source_spans", "code", "approval"):
        with pytest.raises(ValidationError):
            RuleProposalV3.model_validate(proposal(**{key: True}))


@pytest.mark.parametrize("changes", [
    {"line_separator": None, "terminal_marker": None}, {"line_separator": ""}, {"terminal_marker": ""},
    {"line_separator": " "}, {"terminal_marker": "\t"}, {"line_separator": "\r\n"},
    {"line_separator": "x\x00y"}, {"terminal_marker": "\x85"}, {"line_separator": "\u2028"},
    {"line_separator": "x" * 65}, {"terminal_marker": "x" * 257},
    {"line_separator": "/@/", "terminal_marker": "/@/end"},
    {"line_separator": "end/@/", "terminal_marker": "/@/"}, {"unknown": True},
])
def test_invalid_layout_tokens_are_rejected_without_echoing_input(changes):
    with pytest.raises(ValidationError):
        CaptureLayout.model_validate({"kind": "capture_layout", "line_separator": "#015#012", "terminal_marker": "/@/", **changes})


@pytest.mark.parametrize("separator", ["#015#012", "#012", "\\r\\n", "/@/"])
def test_confirmed_serialized_head_and_optional_terminal_preserve_body_and_offsets(separator):
    body = f"한글 😀 body {separator} literal /@/ middle"
    raw = f"POST /api?q=one&q=two HTTP/1.1{separator}Host: fixture.invalid{separator}X-Test: one{separator}X-Test: two{separator}{separator}{body}/@/"
    result = parse(raw, rule(separator=separator))
    assert result["capture_selection"]["status"] == "matched"
    assert result["method"] == "POST" and result["uri"] == "/api" and result["protocol"] == "HTTP/1.1"
    assert result["query"] == [("q", "one"), ("q", "two")]
    assert result["headers"] == {"host": ["fixture.invalid"], "x-test": ["one", "two"]}
    assert result["body"] == body
    assert result["normalization"]["field_states"]["body"] == "extracted"
    spans = result["raw_source_spans"]
    assert spans["body"] == [[raw.index(body), len(raw) - 3]]
    assert all(raw[a:b] == separator for a, b in result["normalization"]["framing"]["excluded_spans"][:-1])
    assert raw[slice(*result["normalization"]["framing"]["excluded_spans"][-1])] == "/@/"
    assert len(result["normalization"]["framing"]["excluded_spans"]) == 6
    assert valid_source_spans(raw, result)
    resolver = EvidenceSourceResolver(raw, {}, result)
    assert resolver.matches("payload.body", body)
    assert not resolver.matches("payload.body", body + "/@/")
    assert resolver.matches("payload.headers.x-test", "X-Test: two")


@pytest.mark.parametrize("separator", ["#015#012", "/@/"])
def test_terminal_marker_is_optional_but_removes_only_one_exact_suffix(separator):
    prefix = f"POST /api HTTP/1.1{separator}Host: fixture{separator}{separator}"
    for body, suffix, expected in (("body", "", "body"), ("body/@/inside", "/@/", "body/@/inside"),
            ("body", "/@//@/", "body/@/")):
        raw = prefix + body + suffix
        result = parse(raw, rule(separator=separator))
        assert result["capture_selection"]["status"] == "matched"
        assert result["body"] == expected
    raw = prefix + "body/@/ "
    assert parse(raw, rule(separator=separator))["body"] == "body/@/ "


@pytest.mark.parametrize("separator", ["\r\n", "\n", "#015#012", "/@/"])
def test_confirmed_terminal_after_empty_http_body_is_absent_not_a_fake_body(separator):
    raw = f"POST /api HTTP/1.1{separator}Host: fixture{separator}{separator}/@/"
    layout_separator = None if separator in {"\r\n", "\n"} else separator
    result = parse(raw, rule(separator=layout_separator))
    assert result["capture_selection"]["status"] == "matched"
    assert result["body"] == ""
    assert result["normalization"]["field_states"]["body"] == "absent"
    assert result["raw_source_spans"]["body"] == [[len(raw) - 3, len(raw) - 3]]
    assert result["normalization"]["framing"]["excluded_spans"][-1] == [len(raw) - 3, len(raw)]
    assert valid_source_spans(raw, result)


def test_actual_http_head_does_not_interpret_literal_layout_tokens_in_header_or_body():
    raw = "POST /a/@/b HTTP/1.1\r\nX-Text: #015#012 remains\r\n\r\nbody#015#012inside/@/"
    result = parse(raw)
    assert result["capture_selection"]["status"] == "matched"
    assert result["uri"] == "/a/@/b"
    assert result["headers"] == {"x-text": ["#015#012 remains"]}
    assert result["body"] == "body#015#012inside"
    assert result["normalization"]["framing"]["excluded_spans"] == [[len(raw) - 3, len(raw)]]


def test_identical_line_and_terminal_token_keeps_target_and_internal_body_occurrences():
    raw = "POST /a/@/b HTTP/1.1/@/Host: fixture/@//@/body/@/inside/@/"
    result = parse(raw, rule(separator="/@/", terminal="/@/"))
    assert result["uri"] == "/a/@/b" and result["body"] == "body/@/inside"
    assert result["normalization"]["field_states"]["body"] == "extracted"


@pytest.mark.parametrize("body,tail", [("", ""), ("", "/@/"), ("body", ""),
    ("body", "/@/"), ("body/@/inside", ""), ("body/@/inside/@/", "/@/")])
def test_identical_optional_terminal_never_consumes_an_established_head_boundary(body, tail):
    prefix = "POST /a/@/b HTTP/1.1/@/Host: fixture/@//@/"
    raw = prefix + body + tail
    result = parse(raw, rule(separator="/@/", terminal="/@/"))
    assert result["capture_selection"]["status"] == "matched"
    assert result["uri"] == "/a/@/b" and result["headers"] == {"host": ["fixture"]}
    assert result["body"] == body
    assert "headers_terminator_missing" not in result["warnings"]
    assert result["raw_source_spans"]["body"] == [[len(prefix), len(prefix) + len(body)]]
    assert result["normalization"]["field_states"]["body"] == ("extracted" if body else "absent")
    excluded = result["normalization"]["framing"]["excluded_spans"]
    assert len(excluded) == 3 + bool(tail)
    assert all(raw[start:end] == "/@/" for start, end in excluded)
    assert all(end <= len(prefix) or start == len(raw) - 3 and bool(tail) for start, end in excluded)
    assert valid_source_spans(raw, result)


def test_identical_optional_terminal_does_not_invent_a_missing_header_terminator():
    raw = "POST /api HTTP/1.1/@/Host: fixture/@/"
    result = parse(raw, rule(separator="/@/", terminal="/@/"))
    assert result["capture_selection"]["status"] == "matched"
    assert "headers_terminator_missing" in result["warnings"]
    assert "body" not in result["raw_source_spans"]
    assert result["normalization"]["field_states"]["body"] == "needs_confirmation"


@pytest.mark.parametrize("scope", ["http_request", "http_partial", "body_only"])
def test_unconfirmed_layout_is_preview_only_and_never_runtime_approval(scope):
    raw = "POST /api HTTP/1.1#015#012Host: fixture#015#012#015#012body/@/"
    item = rule(scope=scope, confirmed=False, separator=None if scope == "body_only" else "#015#012")
    diagnostic = engine.inspect_rule(raw, item, waf_vendor="SyntheticVendor")
    assert diagnostic["recognition"]["status"] == "qualified" and diagnostic["source"]["valid"]
    assert diagnostic["preview_only"] and not diagnostic["runtime_eligible"]
    assert diagnostic["confirmation_required"] == (["scope", "framing"] if scope == "body_only" else ["framing"])
    assert_fallback(raw, parse(raw, item))


def test_bare_layout_proposal_and_wrong_vendor_preview_cannot_grant_eligibility():
    raw = "POST /api HTTP/1.1#015#012#015#012body/@/"
    assert not engine.inspect_rule(raw, proposal(), waf_vendor="SyntheticVendor")["runtime_eligible"]
    assert not engine.inspect_rule(raw, rule(), waf_vendor="OtherVendor")["runtime_eligible"]
    assert_fallback(raw, engine.parse_rule_bundle(raw, bundle(), waf_vendor="OtherVendor"), "parser_vendor_unmatched")


def test_body_only_keeps_multipart_plain_text_and_literal_tokens_except_confirmed_suffix():
    raw = '------WebKitFormBoundaryrandom#015#012Content-Disposition: form-data; name="junk"#015#012#015#012' + "A" * 200 + "😀/@/inside/@/"
    item = rule(scope="body_only", separator=None, match={"all": [{"kind": "starts_with", "value": "------WebKitFormBoundary"}]})
    result = parse(raw, item)
    assert result["capture_selection"]["status"] == "matched" and result["body"] == raw[:-3]
    assert result["headers"] == {} and result["method"] is None and result["uri"] is None
    assert result["raw_source_spans"] == {"body": [[0, len(raw) - 3]]}
    assert result["normalization"]["field_states"]["method"] == "not_collected"
    assert result["normalization"]["framing"]["excluded_spans"] == [[len(raw) - 3, len(raw)]]
    assert_fallback("/@/", parse("/@/", rule(scope="body_only", separator=None,
        match={"all": [{"kind": "starts_with", "value": "/@/"}]})))


@pytest.mark.parametrize("changes", [
    {"scope": "body_only"}, {"capture": {**DEFAULT_OPTIONS, "line_endings": "escaped_crlf"}},
    {"capture": {**DEFAULT_OPTIONS, "request_line_whitespace": "flexible"}},
    {"capture": {**DEFAULT_OPTIONS, "skip_leading_blank_lines": True}},
])
def test_unsupported_layout_scope_or_capture_options_rejected(changes):
    with pytest.raises(engine.ParserRuleError, match="^parser_framing_capture_unsupported$"):
        engine.validate_bundle(bundle(rule(**changes)))


def test_json_escaped_capture_maps_every_excluded_boundary_to_original_unicode_tokens():
    request = "POST /api?q=한글 HTTP/1.1#015#012X-Text: 😀#015#012#015#012본문😀#015#012literal/@/"
    raw = json.dumps({"request": request, "other": "never part of body"}, ensure_ascii=True)
    item = rule(match={"all": [{"kind": "json_string_exists", "json_pointer": "/request"}]},
        extract={"kind": "json_string", "json_pointer": "/request"})
    result = parse(raw, item)
    assert result["capture_selection"]["status"] == "matched"
    start, end = result["raw_source_spans"]["body"][0]
    assert result["body"] == raw[start:end]
    assert "\\ubcf8\\ubb38\\ud83d\\ude00" in result["body"]
    assert result["body"].endswith("#015#012literal")
    assert "never part of body" not in result["body"]
    assert all(raw[a:b] in {"#015#012", "/@/"} for a, b in result["normalization"]["framing"]["excluded_spans"])
    assert valid_source_spans(raw, result)
    resolver = EvidenceSourceResolver(raw, {}, result)
    assert resolver.matches("payload.body", "\\ud83d\\ude00") and not resolver.matches("payload.body", "😀")


def test_http_partial_supports_observed_method_target_without_inventing_protocol():
    raw = "POST /api#015#012Host: fixture#015#012#015#012body/@/"
    result = parse(raw, rule(scope="http_partial"))
    assert result["capture_selection"]["status"] == "matched"
    assert result["method"] == "POST" and result["uri"] == "/api" and result["protocol"] is None
    assert result["body"] == "body" and result["parse_status"] == "partial"
    assert result["normalization"]["field_states"]["protocol"] == "needs_confirmation"


@pytest.mark.parametrize("raw", [
    "POST /api HTTP/1.1#015#012bad field#015#012#015#012body/@/",
    "POST /api HTTP/1.1#015#012X-Text: \"value#015#012rest\"#015#012#015#012body/@/",
    "POST /api HTTP/1.1#015#012X: value\r\nHost: mixed#015#012#015#012body/@/",
    "text only#015#012arbitrary#015#012#015#012body/@/",
])
def test_ambiguous_structure_never_strips_partial_matches_or_exposes_payload_in_diagnostics(raw):
    item = rule(match={"all": [{"kind": "regex_match", "pattern": ".+"}]})
    result = parse(raw, item)
    assert_fallback(raw, result)
    assert all("body" not in json.dumps(row) and "value" not in json.dumps(row) for row in result["capture_selection"]["candidates"])


def test_different_interpretations_fallback_and_equivalent_rules_choose_stable_id():
    raw = "POST /api HTTP/1.1#015#012#015#012body/@/"
    result = parse(raw, rule("z"), rule("a"))
    assert result["capture_selection"]["status"] == "equivalent" and result["capture_selection"]["rule_id"] == "a"
    assert_fallback(raw, parse(raw, rule("strip"), rule("keep", terminal=None)), "parser_rule_ambiguous")


@pytest.mark.parametrize("schema_version", ["parser-rule-proposal-v1", "parser-rule-proposal-v2"])
def test_historical_proposals_delegate_with_identical_inspection_and_parsed_data(schema_version):
    original = proposal(separator=None)
    original.update(schema_version=schema_version, framing={"kind": "terminal_marker", "value": "/@/"})
    if schema_version.endswith("v1"):
        original.pop("content_scope"); original.pop("framing")
    item = rule(definition=original)
    old_bundle = {"schema_version": "vendor-parser-bundle-v2", "selection_policy_version": "vendor-rule-selection-v2", "rules": [deepcopy(item)]}
    for raw in ("POST /api HTTP/1.1\r\nHost: fixture\r\n\r\nbody/@/", "POST /api HTTP/1.1\r\n\r\nbody"):
        assert engine.inspect_rule(raw, item, waf_vendor="SyntheticVendor") == historical.inspect_rule(raw, item, waf_vendor="SyntheticVendor")
        before = historical.parse_rule_bundle(raw, old_bundle, waf_vendor="SyntheticVendor")
        after = parse(raw, item)
        assert {k: v for k, v in before.items() if k != "capture_selection"} == {k: v for k, v in after.items() if k != "capture_selection"}
        assert before["capture_selection"]["reason_code"] == after["capture_selection"]["reason_code"]


def test_new_proposal_legacy_terminal_framing_keeps_strict_missing_marker_behavior():
    item = rule(framing={"kind": "terminal_marker", "value": "/@/"})
    raw = "POST /api HTTP/1.1\r\n\r\nbody"
    result = parse(raw, item)
    assert_fallback(raw, result)
    assert result["capture_selection"]["candidates"][0]["reason_code"] == "parser_terminal_marker_missing"


def test_source_and_header_limits_and_invalid_unicode_remain_bounded():
    raw = "POST /api HTTP/1.1#015#012#015#012" + "A" * engine.MAX_SOURCE_BYTES
    assert_fallback(raw, parse(raw), "parser_rule_source_limit")
    raw = "POST /api HTTP/1.1#015#012" + "X-A: one#015#012" * 258 + "#015#012body/@/"
    result = parse(raw)
    # Scheduling/GC can exhaust the existing 100ms wall-clock budget before
    # the structural cap. Both paths retain the exact generic interpretation.
    reason = result["capture_selection"]["reason_code"]
    assert reason in {"parser_no_qualified_rule", "parser_rule_time_limit"}
    assert_fallback(raw, result, reason)
    if reason == "parser_no_qualified_rule":
        assert result["capture_selection"]["candidates"][0]["reason_code"] == "parser_capture_layout_limit"
    # Check the independent field-count cap without a timing race.
    with pytest.raises(engine.ParserRuleError, match="^parser_capture_layout_limit$"):
        engine._head_boundaries(raw, "#015#012", "http_request", SimpleNamespace(check=lambda: None))
    with pytest.raises(engine.ParserRuleError, match="^parser_source_encoding_invalid$"):
        engine.inspect_rule("POST /\ud800 HTTP/1.1", rule())
    raw = "POST /api HTTP/1.1#015#012#015#012" + "한😀#015#012" * 1000 + "/@/"
    result = parse(raw)
    assert result["capture_selection"]["status"] == "matched" and result["body"] == raw[raw.index("한"): -3]


def test_historical_engine_and_schema_files_are_byte_identical():
    root = Path(__file__).resolve().parents[1] / "app"
    expected = {
        # These are immutable inputs to both historical replay and this engine.
        "parser_rule_schemas.py": "868587153a0d272a8e1e0c84c9df531cb48b4eab04e7abdedba5e11c9aabab63",
        "parser_rule_schemas_v2.py": "3cf6993f9e4a7eafa46d050f519317758dc0eb550a554fe300eec1a1d53a2c2e",
        "services/parser_rule_engine.py": "d482166ad3a6ff844d381384dd9a77f782c1050d55d51cfcb2544cadf66e2d12",
        "services/parser_rule_engine_v3.py": "9f0b41d1aa193f6c64f91dd812b6bd136f4ad060152e03539fcfa999ca3a6c21",
        "services/parser_engine_v1.py": "3a112a075a3fb716c4a9edea33b29740a869ee3343f41b5d3e2f2d80e13e862c",
        "services/http_parser.py": "7599ecc078722962536b029c4f065c00af67108cffb4acb5d449a10c592e0cca",
    }
    assert expected, "Pin reviewed historical file hashes before accepting this test"
    for relative, digest in expected.items():
        assert hashlib.sha256((root / relative).read_bytes()).hexdigest() == digest
