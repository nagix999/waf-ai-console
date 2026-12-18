"""Synthetic HTTP v7 cases. No captured customer data or model calls."""
from copy import deepcopy
import json

import pytest

from app.agent import input_builder_v249 as inputs
from app.agent.evidence import EvidenceSourceResolver
from app.services.http_parser_v6 import parse_http_payload as v6
from app.services.http_parser_v7 import parse_http_payload as v7
from app.services.parser_engine import (
    DEFAULT_OPTIONS, ENVELOPE_HTTP_ENGINE, parse_capture_payload, valid_source_spans,
)
from app.services.request_integrity import INTEGRITY_V3_VERSION


SEPARATORS = ["\r\n", "\n", r"\r\n", r"\n", "#015#12", "#015#012", " /@/ ", "/@/"]
PREFIXES = [
    "sample|장비😀|2025-01-01 10:12:13|192.0.2.1|기록|[표본 &amp;]|관찰||",
    "[2025-11-01 10:12:30] trace=qa detail=", "opaque::", "source^unknown^",
    "AUDIT|QA|TLS|", "기록\t", "gateway,edge,raw,", "node=alpha action=test ",
    "<14>Jan  1 00:00:00 demo.test export ", "[WAF] ", "origin=demo request=",
    "source: demo\n", "unknown-format|", "device=foo /@/ ", "device=foo#015#012",
    r"unknown\r\n", "WAF#015#12", "WAF /@/ ", "\r\n",
]


def request(sep, body="note=한글"):
    return sep.join(["POST /orders?region=west HTTP/1.1", "Host: example.test",
                     "X-Item: one", "X-Item: two", "", body])


@pytest.mark.parametrize("separator", SEPARATORS)
@pytest.mark.parametrize("prefix", PREFIXES)
def test_v7_reads_one_request_preserving_all_raw_offsets(prefix, separator):
    http = request(separator)
    raw = prefix + http
    parsed = parse_capture_payload(raw, ENVELOPE_HTTP_ENGINE, DEFAULT_OPTIONS)
    assert parsed["request_partition"] == {"status": "separated", "metadata_span": [0, len(prefix)],
                                           "request_span": [len(prefix), len(raw)]}
    assert valid_source_spans(raw, parsed)
    expected = v6(http)
    assert parsed["parse_status"] == "success"
    for key in ("request_line", "method", "uri", "protocol", "headers", "query", "body", "body_status", "warnings"):
        assert parsed[key] == expected[key]
    for name, spans in expected["raw_source_spans"].items():
        assert parsed["raw_source_spans"][name] == [[a + len(prefix), b + len(prefix)] for a, b in spans]
    if "capture_boundaries" in expected:
        assert parsed["capture_boundaries"]["spans"] == [
            [a + len(prefix), b + len(prefix)] for a, b in expected["capture_boundaries"]["spans"]]


@pytest.mark.parametrize("separator", SEPARATORS)
@pytest.mark.parametrize("body", ["", " /@/", "name=value/@/", 'note="GET /inside HTTP/1.1\r\nHost: demo.test"'])
def test_direct_v7_uses_unchanged_http_semantics(separator, body):
    raw = request(separator, body)
    assert v7(raw) == v6(raw)
    assert v7("device=sample|" + raw)["method"] == ("POST" if "GET " not in body else None)


@pytest.mark.parametrize("line", [
    "GET /server-info/@/ HTTP/1.1", "PUT /cart HTTP/2", "OPTIONS * HTTP/1.1",
    "CONNECT example.test:443 HTTP/1.1", "PATCH https://example.test/foo HTTP/1.1",
    "DELETE /records/1 HTTP/1.1", "TRACE / HTTP/1.0", "HEAD /docs HTTP/1.1",
])
def test_detect_standard_methods_in_different_envelopes(line):
    parsed = v7("example|test||" + line + "\r\nHost: example.test\r\n\r\n")
    assert parsed["request_line"] == line
    assert parsed["method"] == line.split()[0]
    assert parsed["body_status"] == "absent"


@pytest.mark.parametrize("raw", [
    "GET /partial\r\nHost: example.test\r\n\r\n" + request("\r\n"),
    "GET /partial", "device=foo|GET /missing-version", "device=test|GET not-a-path HTTP/1.1",
    "device=test|GET /not-an-http-version HTTP/abc", "device=sample log mentions POST today",
    "note=GET /example HTTP/1.1\r\nHost: example.test\r\n\r\n", "text with GET /demo HTTP/1.1",
    '{"name":"GET /sample HTTP/1.1\\r\\nHost: example.test\\r\\n\\r\\n"}',
    "Content-Type: application/http\r\n\r\n" + request("\r\n"),
    "--boundary\r\nContent-Disposition: form-data; name=example\r\n\r\n" + request("\r\n"),
    "<html>\n" + request("\n"), "HTTP/1.1 200 OK\r\n\r\n" + request("\r\n"),
    "foo=1&request=GET /item HTTP/1.1", "device=abc action=D body=hello", "abc" * 12000 + "|" + request("\n"),
    "device=demo|POST /one HTTP/1.1\r\nHost: ambiguous.test\r\n\r\n" + request("\n"),
])
def test_uncertain_or_embedded_request_does_not_remove_source(raw):
    parsed = v7(raw)
    assert parsed.pop("request_partition", {}).get("status") in {None, "ambiguous"}
    assert parsed == v6(raw)


def fit(raw, context=32768):
    parsed = v7(raw)
    before = deepcopy(parsed)
    offset = inputs.verified_offset(raw, parsed)
    decoding = inputs.decode_request(raw, offset)
    assessment = inputs.request_integrity(raw, parsed, offset, version=INTEGRITY_V3_VERSION)
    result = inputs.build_agent_input({"payload": raw, "signature": "separate signal"}, raw, parsed, context,
        3072, decoding=decoding, request_integrity=assessment, evidence_selection=True,
        fixed_rules_version=inputs.FIXED_RULES_VERSION)
    assert parsed == before
    document = json.loads(result.text)
    assert result.original_payload_chars == len(raw)
    assert len(result.text) <= result.estimated_input_token_budget * 3
    assert document["capture_context"]["received_payload_bytes"] == len(raw.encode())
    assert document["event"]["signature"] == "separate signal"
    for item in document["evidence_candidates"]["items"]:
        if item["field"] == "payload":
            assert item["start"] >= offset
            assert raw[item["start"]:item["end"]] == item["excerpt"]
    return result, document


@pytest.mark.parametrize("separator", SEPARATORS)
def test_prefix_does_not_leak_through_hints_quoted_sources_or_terminal_marker(separator):
    prefix = "demo|장비😀|not-for-inference%20token||"
    http = request(separator, "name=blue%20hat /@/").replace("/orders", "/orders/@/list")
    raw = prefix + http
    result, document = fit(raw)
    assert "not-for-inference" not in result.text
    assert "name=blue%20hat" in result.text and "/orders/@/list" in result.text
    assert not result.input_truncated and result.retained_payload_spans[-1][1] == len(raw) - 4
    assert result.retained_payload_spans[0][0] == len(prefix)
    assert result.body_evidence_layout["terminal_marker"] == "excluded"
    assert document["decoded_payload_hints"]["items"]
    for item in document["decoded_payload_hints"]["items"]:
        assert item["start"] >= len(prefix) and raw[item["start"]:item["end"]] == item["original"]
    resolver = EvidenceSourceResolver(raw, {}, submitted_payload_spans=result.retained_payload_spans)
    assert resolver.matches("payload", "/orders/@/list")
    assert not resolver.matches("payload", "not-for-inference")


def test_long_metadata_does_not_consume_request_budget_or_shift_integrity_proof():
    prefix = "device=" + "x" * 24000 + " action=allow|"
    http = "POST /orders HTTP/1.1\r\nContent-Length: 40\r\n\r\nsmall"
    result, doc = fit(prefix + http, context=9000)
    assert not result.input_truncated
    assert result.retained_payload_spans == ((len(prefix), len(prefix + http)),)
    assert doc["request_integrity"] == result.request_integrity
    issue = result.request_integrity["issues"][0]
    assert issue["code"] == "body_shorter_than_content_length"
    assert issue["source_spans"] == [[len(prefix), len(prefix + http)]]
    assert all(a >= len(prefix) for a, _ in issue["affected_spans"])


def test_budget_clipping_keeps_request_head_and_tail_not_metadata():
    prefix = "demo|" + "private" * 3000 + "||"
    raw = prefix + request("\r\n", "body-" * 12600 + "end-value /@/")
    result, _ = fit(raw, context=9000)
    assert result.input_truncated and result.retained_payload_spans[0][0] == len(prefix)
    assert "private" not in result.text and "/orders" in result.text and "end-value" in result.text


def test_confirmed_device_fields_without_request_do_not_become_request_evidence():
    raw = "device=demo severity=critical signature=observed"
    assert v7(raw)["request_partition"]["status"] == "metadata_only"
    result, doc = fit(raw)
    assert not result.retained_payload_spans and "severity=critical" not in result.text
    assert all(item["field"] != "payload" for item in doc["evidence_candidates"]["items"])


def test_forged_offset_cannot_hide_original_request():
    raw = request("\r\n")
    parsed = v7(raw)
    parsed["request_partition"] = {"status": "separated", "metadata_span": [0, 5], "request_span": [5, len(raw)]}
    with pytest.raises(ValueError, match="invalid_request_partition"):
        inputs.verified_offset(raw, parsed)


@pytest.mark.parametrize("separator", SEPARATORS)
def test_direct_request_keeps_exact_previous_model_input_except_policy_id(separator):
    raw = request(separator, "field=two%20parts /@/")
    fitted, current = fit(raw)
    parsed = v6(raw)
    before = inputs.previous.build_agent_input(
        {"payload": raw, "signature": "separate signal"}, raw, parsed, 32768, 3072,
        decoding=inputs.decode_payload(raw),
        request_integrity=inputs.assess_request_integrity(raw, parsed, version=INTEGRITY_V3_VERSION),
        evidence_selection=True, fixed_rules_version=inputs.previous.FIXED_RULES_VERSION)
    assert current == {**json.loads(before.text), "input_policy_version": "agent-input-v12"}
    assert fitted.retained_payload_spans == before.retained_payload_spans


def test_identical_text_in_preamble_and_request_keeps_the_request_occurrence():
    prefix = "opaque|note=record%20one||"
    raw = prefix + request("\r\n", "note=record%20one")
    fitted, doc = fit(raw)
    assert fitted.retained_payload_spans == ((len(prefix), len(raw)),)
    assert len(doc["decoded_payload_hints"]["items"]) == 1
    assert doc["decoded_payload_hints"]["items"][0]["start"] == raw.rindex("record%20one")


def test_multiple_lines_are_flagged_and_keep_original_for_review():
    raw = "opaque|entry||" + request("\r\n", "") + request("\r\n")
    assert v7(raw)["request_partition"] == {"status": "ambiguous"}
    fitted, _ = fit(raw)
    assert fitted.retained_payload_spans == ((0, len(raw)),)
