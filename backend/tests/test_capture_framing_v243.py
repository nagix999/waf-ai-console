"""Source-bound capture framing checks using synthetic HTTP requests."""

import json

import pytest

from app.agent.capture_framing_v243 import confirmed_capture_framing
from app.agent.capture_separator_v1 import MAX_CAPTURE_CHARS
from app.services.http_parser_v5 import parse_http_payload as parse_v5
from app.services.http_parser_v6 import parse_http_payload as parse_v6
from app.services.parser_engine_v1 import DEFAULT_OPTIONS
from app.services.parser_engine_v2 import parse_capture_payload
from test_parser_rule_engine_v4 import parse as parse_rule, rule


@pytest.mark.parametrize("separator", ["/@/", " /@/ ", r"\r\n", r"\n", "#015#012", "#015#12"])
@pytest.mark.parametrize("parser", [parse_v5, parse_v6])
def test_recognized_exporter_head_keeps_each_original_field_and_body(separator, parser):
    request = "POST /fixture/@/catalog HTTP/1.1"
    headers = ["Host: example.invalid", "X-Fixture: 관측"]
    body = r'{"value":"한글 /@/ #015#12 #015#012 \r\n"}/@/'
    raw = separator.join((request, *headers, "", body))
    parsed = parser(raw)

    layout = confirmed_capture_framing(raw, parsed)

    assert layout is not None
    assert [raw[start:end] for start, end in layout.boundaries] == [separator] * 4
    assert [raw[start:end] for start, end in layout.segments] == [request, *headers, body]


@pytest.mark.parametrize("tail", ["/@/", " /@/ ", '" /@/'])
def test_verified_empty_body_marker_excludes_only_the_ending(tail):
    head = "GET /fixture/@/catalog HTTP/1.1\r\nX-Note: literal /@/\r\nContent-Length: 0\r\n\r\n"
    raw = head + tail

    layout = confirmed_capture_framing(raw, parse_v6(raw))

    assert layout is not None
    assert layout.boundaries == ((len(head), len(raw)),)
    assert layout.segments == ((0, len(head)),)


@pytest.mark.parametrize("tail", ['"/@/"', 'literal /@/', 'value #015#012', r"\r\n"])
def test_actual_http_carries_literal_values_instead_of_export_markers(tail):
    raw = "POST /fixture/@/catalog HTTP/1.1\r\nX-Note: literal /@/\\r\\n#015#012\r\n\r\n" + tail
    assert confirmed_capture_framing(raw, parse_v6(raw)) is None


@pytest.mark.parametrize("header", ["Content-Length: 3", "Transfer-Encoding: chunked"])
def test_declared_body_may_be_the_literal_marker(header):
    raw = f"POST /fixture HTTP/1.1\r\n{header}\r\n\r\n/@/"
    assert confirmed_capture_framing(raw, parse_v6(raw)) is None


def test_unambiguous_head_only_capture_and_clipped_header_are_distinct():
    request = "GET /fixture HTTP/1.1"
    raw = f"{request}/@/Host: example.invalid/@/X-Note: visible"
    layout = confirmed_capture_framing(raw, parse_v6(raw))
    assert layout is not None
    assert [raw[start:end] for start, end in layout.segments] == [request, "Host: example.invalid", "X-Note: visible"]

    clipped = f"{request}/@/Host: example.invalid/@/X-Cli"
    assert confirmed_capture_framing(clipped, parse_v6(clipped)) is None


@pytest.mark.parametrize("suffix", [
    'X-Note: "literal /@/ text"/@//@/body',
    "X-Note: literal /@/ text/@//@/body",
    "X-Note: text#015#12X-Other: value#015#12#015#12body",
])
def test_ambiguous_framing_is_left_intact(suffix):
    raw = "GET /fixture HTTP/1.1/@/Host: example.invalid/@/" + suffix
    assert confirmed_capture_framing(raw, parse_v6(raw)) is None


def test_supplied_generic_offsets_must_match_the_raw_request():
    raw = "GET /fixture/@/catalog HTTP/1.1/@/Host: example.invalid/@//@/"
    parsed = parse_v6(raw)
    position = raw.index("/@/")
    parsed["capture_boundaries"]["spans"][0] = [position, position + 3]
    assert confirmed_capture_framing(raw, parsed) is None


def test_large_body_does_not_disable_verified_header_framing():
    head = "POST /fixture HTTP/1.1#015#12Host: example.invalid#015#12#015#12"
    body = "x" * MAX_CAPTURE_CHARS + "/@/"
    raw = head + body

    layout = confirmed_capture_framing(raw, parse_v6(raw))

    assert layout is not None
    assert [raw[start:end] for start, end in layout.boundaries] == ["#015#12"] * 3
    assert layout.segments[-1] == (len(head), len(raw))


def test_original_verified_vendor_framing_still_preserves_literal_values():
    raw = "GET /fixture/@/catalog HTTP/1.1/@/Host: example.invalid/@//@/body /@/ remainder"
    options = {**DEFAULT_OPTIONS, "profiles": [{**DEFAULT_OPTIONS, "name": "Fixture",
        "waf_vendor": "Vendor", "field_separator": "slash_at_slash"}]}
    parsed = parse_capture_payload(raw, options, waf_vendor="Vendor")
    layout = confirmed_capture_framing(raw, parsed)
    assert layout is not None
    assert [raw[start:end] for start, end in layout.segments] == [
        "GET /fixture/@/catalog HTTP/1.1", "Host: example.invalid", "body /@/ remainder",
    ]


@pytest.mark.parametrize("wrapped", [False, True])
def test_approved_custom_framing_uses_only_mapped_original_offsets(wrapped):
    body = '{"value":"#012 keyword /@/"}'
    request = f"POST /fixture HTTP/1.1#012Host: example.invalid#012#012{body}/@/"
    if wrapped:
        raw = json.dumps({"request": request})
        definition = rule(separator="#012")["definition"]
        definition["match"] = {"all": [{"kind": "json_string_exists", "json_pointer": "/request"}]}
        definition["extract"] = {"kind": "json_string", "json_pointer": "/request"}
        parsed = parse_rule(raw, rule(definition=definition))
    else:
        raw = request
        parsed = parse_rule(raw, rule(separator="#012"))

    layout = confirmed_capture_framing(raw, parsed)

    assert layout is not None
    assert [raw[start:end] for start, end in layout.boundaries] == ["#012", "#012", "#012", "/@/"]
    body_start, body_end = parsed["raw_source_spans"]["body"][0]
    assert any(start <= body_start < body_end <= end for start, end in layout.segments)
    literal_in_body = raw.index("/@/", body_start)
    parsed["normalization"]["framing"]["excluded_spans"][-1] = [literal_in_body, literal_in_body + 3]
    assert confirmed_capture_framing(raw, parsed) is None
