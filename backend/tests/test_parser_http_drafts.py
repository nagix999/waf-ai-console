"""Synthetic compiler proof; no model, service, database or operational input."""
from copy import deepcopy
import json

import pytest

from app.services import parser_authoring_guidance, parser_rule_engine
from app.services import parser_http_drafts as compiler
from app.services.parser_rule_engine_v4 import inspect_rule


@pytest.fixture(autouse=True)
def deterministic_inspection(monkeypatch):
    class Budget:
        def check(self):
            pass
    # Correctness does not depend on a paused CI host. The pinned engine's
    # deadline and regex limits have their own existing regression tests.
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


def request(index=1, separator="\r\n", method="GET", body="synthetic body /@/"):
    return separator.join([f"{method} /synthetic/resource-{index}?q=value HTTP/1.1",
        "Host: fixture.invalid", "user-agent: synthetic-client", "X-Custom: first", "X-Custom: second", "", body])


def samples(values):
    return [{"case_id": f"c{index:03d}", "raw_payload": value, "waf_vendor": "SyntheticVendor"}
            for index, value in enumerate(values, 1)]


def group(values, **extra):
    return {"group_id": "synthetic", "name": "Synthetic HTTP", "waf_vendor": "SyntheticVendor",
        "content_scope": "http_request", "framing": {"kind": "none"},
        "format_confirmation": {"scope": False, "framing": False},
        "case_ids": [value["case_id"] for value in values], **extra}


def inspect(value, proposal):
    return inspect_rule(value["raw_payload"], {"rule_id": "synthetic", "rule_version": 1,
        "waf_vendor": "SyntheticVendor", "definition": proposal,
        "format_confirmation": {"scope": False, "framing": False}}, waf_vendor=value["waf_vendor"])


@pytest.mark.parametrize("separator", ["\r\n", "\n", r"\r\n", r"\n", "#015#012", "#012", " /@/ ", "/@/"])
@pytest.mark.parametrize("wrapper", ["raw", "object", "root"])
def test_regular_http_generates_one_shared_rule_with_original_protocol_spans(separator, wrapper):
    def wrap(text):
        return text if wrapper == "raw" else json.dumps({"request": text} if wrapper == "object" else text)
    values = samples([wrap(request(1, separator, "GET")), wrap(request(2, separator, "POST"))])
    declaration = group(values)
    before = deepcopy((values, declaration))
    result = compiler.compile_http_draft(values, declaration)
    assert result is not None
    proposal = result["proposal"]
    assert proposal["schema_version"] == "parser-rule-proposal-v3"
    assert proposal["capture"] == {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False}
    assert result["summary"] == {"schema_version": compiler.VERSION, "source": "code", "checked_sample_count": 2, "candidate_count": 1}
    if wrapper == "raw":
        predicate = proposal["match"]["all"][0]
        assert predicate["kind"] == "regex_match"
        assert "resource" not in predicate["pattern"] and "fixture.invalid" not in predicate["pattern"]
        assert proposal["extract"] == {"kind": "raw_payload"}
    else:
        pointer = "/request" if wrapper == "object" else ""
        assert proposal["match"] == {"all": [{"kind": "json_string_exists", "json_pointer": pointer}]}
        assert proposal["extract"] == {"kind": "json_string", "json_pointer": pointer}
    assert proposal["framing"] == ({"kind": "none"} if separator in ("\r\n", "\n") else {
        "kind": "capture_layout", "line_separator": separator, "terminal_marker": None})
    for value in values:
        diagnostic = inspect(value, proposal)
        assert diagnostic["recognition"]["status"] == "qualified"
        assert diagnostic["parsed"]["protocol"] == "HTTP/1.1" and diagnostic["source"]["valid"]
        for start, end in diagnostic["parsed"]["raw_source_spans"]["protocol"]:
            assert value["raw_payload"][start:end] == "HTTP/1.1"
        if separator not in ("\r\n", "\n"):
            assert diagnostic["confirmation_required"] == ["framing"]
            assert not diagnostic["runtime_eligible"]
    assert (values, declaration) == before, "Compiler never mutates source or review declarations"


def test_more_than_sixteen_inputs_are_all_checked_and_a_late_failure_is_not_dropped():
    values = samples([request(index, r"\r\n") for index in range(1, 25)])
    result = compiler.compile_http_draft(values, group(values))
    assert result and result["summary"]["checked_sample_count"] == 24
    values[-1]["raw_payload"] = "arbitrary non-HTTP input"
    assert compiler.compile_http_draft(values, group(values)) is None


@pytest.mark.parametrize("wrapped", [False, True])
def test_omitted_long_request_target_hint_is_verified_against_the_whole_original(wrapped):
    target = "/synthetic/resource?token=" + "a" * 650
    text = request().replace("/synthetic/resource-1?q=value", target)
    values = samples([json.dumps({"request": text}) if wrapped else text])
    hint = compiler.authoring_preanalysis(values)["request_candidates"][0]["fields"]["request_target"]
    assert hint["value_omitted"] is True and "value" not in hint
    result = compiler.compile_http_draft(values, group(values))
    assert result
    diagnostic = inspect(values[0], result["proposal"])
    assert diagnostic["parsed"]["protocol"] == "HTTP/1.1"
    start, end = diagnostic["parsed"]["raw_source_spans"]["request_target"][0]
    assert values[0]["raw_payload"][start:end] == target
    assert "a" * 650 not in json.dumps(result["proposal"]["match"])


@pytest.mark.parametrize("modifier", [
    lambda values: values[1].update(role="holdout"),
    lambda values: values[1].update(heldout_hidden=True),
    lambda values: values[1].update(expected_verdict="true_positive"),
    lambda values: values[1].update(waf_vendor="OtherVendor"),
    lambda values: values[1].update(case_id="c001"),
    lambda values: values[1].update(raw_payload=None),
])
def test_invalid_or_non_authoring_coverage_has_no_draft(modifier):
    values = samples([request(1), request(2)])
    modifier(values)
    assert compiler.compile_http_draft(values, group(values)) is None


def test_mixed_wrappers_and_literal_line_formats_require_model_review():
    for texts in ([request(), json.dumps({"request": request(2)})],
                  [request(1, r"\r\n"), request(2, r"\n")],
                  [json.dumps({"request": request()}), json.dumps({"other": request(2)})]):
        values = samples(texts)
        assert compiler.compile_http_draft(values, group(values)) is None


def test_actual_crlf_and_lf_share_one_actual_http_rule():
    values = samples([request(1, "\r\n"), request(2, "\n")])
    assert compiler.compile_http_draft(values, group(values)) is not None


def test_multiple_embedded_requests_are_ambiguous_even_if_one_is_incomplete():
    for second in (request(2), "GET /synthetic/partial\nHost: fixture.invalid"):
        values = samples([json.dumps({"first": request(), "second": second})])
        assert compiler.compile_http_draft(values, group(values)) is None


@pytest.mark.parametrize("raw", [
    "plain text\n" + request(),
    "------SyntheticBoundary\r\nContent-Disposition: form-data; name=body\r\n\r\n" + request(),
    "GET /synthetic HTTP/1.1\r\nHost: fixture.invalid",  # No observed head/body boundary.
    "GET /synthetic HTTP/1.1 \r\nHost: fixture.invalid\r\n\r\n",
    "GET /synthetic HTTP/1.1\r\nmalformed header\r\n\r\n",
])
def test_non_regular_or_incomplete_requests_have_no_code_draft(raw):
    values = samples([raw])
    assert compiler.compile_http_draft(values, group(values)) is None


def test_body_only_never_promotes_an_http_looking_body():
    values = samples([request()])
    assert compiler.compile_http_draft(values, group(values, content_scope="body_only")) is None


def test_body_markers_and_fake_requests_are_preserved_under_the_outer_request():
    body = "본문 😀 /@/ before\r\nGET /fake HTTP/1.1\r\nHost: fake.invalid\r\n\r\nend /@/"
    values = samples([request(body=body)])
    result = compiler.compile_http_draft(values, group(values))
    assert result
    diagnostic = inspect(values[0], result["proposal"])
    assert diagnostic["parsed"]["body"] == body
    assert diagnostic["extraction"]["excluded_spans"] == []
    assert result["proposal"]["framing"] == {"kind": "none"}


def test_literal_escape_inside_an_actual_header_value_is_not_reinterpreted():
    text = request().replace("user-agent: synthetic-client", r"X-Literal: before\r\nafter")
    values = samples([text])
    result = compiler.compile_http_draft(values, group(values))
    assert result and result["proposal"]["framing"] == {"kind": "none"}
    diagnostic = inspect(values[0], result["proposal"])
    assert diagnostic["parsed"]["headers"]["x-literal"] == [r"before\r\nafter"]
    assert diagnostic["parsed"]["protocol"] == "HTTP/1.1"


@pytest.mark.parametrize("ascii_json", [False, True])
def test_unicode_before_protocol_keeps_original_character_positions(ascii_json):
    text = request().replace("resource-1", "한글😀")
    values = samples([json.dumps({"request": text}, ensure_ascii=ascii_json)])
    result = compiler.compile_http_draft(values, group(values))
    assert result
    diagnostic = inspect(values[0], result["proposal"])
    assert diagnostic["source"]["valid"]
    assert diagnostic["parsed"]["uri"] == "/synthetic/한글😀"
    for start, end in diagnostic["parsed"]["raw_source_spans"]["protocol"]:
        assert values[0]["raw_payload"][start:end] == "HTTP/1.1"


def test_declared_optional_terminal_is_retained_but_not_approved_or_inferred():
    values = samples([request(1, r"\r\n", body="body /@/"), request(2, r"\r\n", body="body")])
    declaration = group(values, framing={"kind": "capture_layout", "line_separator": r"\n", "terminal_marker": " /@/"})
    result = compiler.compile_http_draft(values, declaration)
    assert result
    assert result["proposal"]["framing"] == {"kind": "capture_layout", "line_separator": r"\r\n", "terminal_marker": " /@/"}
    assert all(inspect(value, result["proposal"])["runtime_eligible"] is False for value in values)
    assert declaration["format_confirmation"] == {"scope": False, "framing": False}


def test_declared_strict_terminal_keeps_its_original_requirement():
    values = samples([request(body="body /@/")])
    declaration = group(values, framing={"kind": "terminal_marker", "value": " /@/"})
    result = compiler.compile_http_draft(values, declaration)
    assert result and result["proposal"]["framing"] == declaration["framing"]
    values[0]["raw_payload"] = request(body="body without marker")
    assert compiler.compile_http_draft(values, declaration) is None


def test_declared_marker_after_empty_collected_body_keeps_a_zero_width_body_span():
    values = samples([request(separator=r"\r\n", body=" /@/")])
    declaration = group(values, framing={"kind": "capture_layout", "line_separator": r"\r\n", "terminal_marker": " /@/"})
    result = compiler.compile_http_draft(values, declaration)
    assert result
    diagnostic = inspect(values[0], result["proposal"])
    assert diagnostic["parsed"]["body"] == ""
    assert diagnostic["parsed"]["protocol"] == "HTTP/1.1"
    start, end = diagnostic["parsed"]["raw_source_spans"]["body"][0]
    assert start == end
    assert values[0]["raw_payload"].endswith(" /@/")


@pytest.mark.parametrize("field", ["truncated", "code_truncated"])
def test_partial_observations_cannot_establish_a_complete_draft(monkeypatch, field):
    values = samples([request()])
    original = compiler.authoring_preanalysis
    def partial(items):
        result = original(items)
        assert result is not None
        result[field] = True
        return result
    monkeypatch.setattr(compiler, "authoring_preanalysis", partial)
    assert compiler.compile_http_draft(values, group(values)) is None


def test_exceptions_and_source_limits_fall_back_without_exposing_input(monkeypatch):
    values = samples([request()])
    def unavailable(_):
        raise ValueError("synthetic private source must not escape")
    monkeypatch.setattr(compiler, "authoring_preanalysis", unavailable)
    assert compiler.compile_http_draft(values, group(values)) is None


def test_malformed_group_and_over_limit_input_have_no_draft():
    values = samples([request()])
    for declaration in (None, {}, group(values, case_ids=[]), group(values, framing={"kind": "unknown"})):
        assert compiler.compile_http_draft(values, declaration) is None
    large = samples(["x" * (parser_rule_engine.MAX_SOURCE_BYTES + 1)])
    assert compiler.compile_http_draft(large, group(large)) is None
    many = samples([request(index) for index in range(101)])
    assert compiler.compile_http_draft(many, group(many)) is None


def test_duplicate_json_keys_remain_outside_the_compiler():
    raw = '{"request":' + json.dumps(request()) + ',"request":' + json.dumps(request(2)) + '}'
    values = samples([raw])
    assert compiler.compile_http_draft(values, group(values)) is None


def test_one_late_failed_verification_does_not_return_a_partial_rule(monkeypatch):
    values = samples([request(index) for index in range(1, 5)])
    original, calls = compiler.inspect_rule, []
    def inspect_late(raw, rule, **kwargs):
        diagnostic = original(raw, rule, **kwargs)
        calls.append(True)
        if len(calls) == len(values):
            diagnostic["source"]["valid"] = False
        return diagnostic
    monkeypatch.setattr(compiler, "inspect_rule", inspect_late)
    assert compiler.compile_http_draft(values, group(values)) is None
    assert len(calls) == len(values)
