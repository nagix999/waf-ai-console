import pytest

from app.services.http_parser import parse_http_payload as parse_v3
from app.services.http_parser_v5 import MAX_HEADER_FIELDS, parse_http_payload
from app.services.request_integrity import assess_request_integrity


@pytest.mark.parametrize(("separator", "format_name"), [
    (r"\r\n", "escaped_crlf"), (r"\n", "escaped_lf"),
    ("#015#12", "octal_crlf"), ("#015#012", "octal_crlf"),
    ("/@/", "slash_at_slash"), (" /@/ ", "slash_at_slash"),
])
def test_serialized_request_keeps_all_fields_and_exact_source_ranges(separator, format_name):
    request = "POST /주문?c=1&c=2 HTTP/1.1"
    headers = ["Host: fixture.invalid", "X-Flag: foo", "X-Flag: bar", "Content-Length: 999"]
    body = '  {"note": "중간 /@/ #015#12 #015#012 \\r\\n"}\r\n/@/'
    raw = separator.join((request, *headers, "", body))
    result = parse_http_payload(raw)
    assert result["parse_status"] == "success"
    assert result["method"] == "POST" and result["uri"] == "/주문"
    assert result["query"] == [("c", "1"), ("c", "2")]
    assert result["protocol"] == "HTTP/1.1" and result["request_line"] == request
    assert result["headers"] == {"host": ["fixture.invalid"], "x-flag": ["foo", "bar"], "content-length": ["999"]}
    assert result["body"] == body
    assert result["capture_format"]["line_endings"] == format_name
    assert result["warnings"] == ["capture_serialization_unverified"]
    spans = result["raw_source_spans"]
    for field, expected in {"protocol": "HTTP/1.1", "query": "c=1&c=2", "path": "/주문", "body": body}.items():
        (start, end), = spans[field]
        assert raw[start:end] == expected
    assert [raw[start:end] for start, end in spans["headers.x-flag"]] == headers[1:3]
    assert [raw[start:end] for start, end in result["capture_boundaries"]["spans"]] == [separator] * 6
    integrity = assess_request_integrity(raw, result)
    assert integrity["issues"] == []
    assert "capture_serialization_not_wire_format" in integrity["limitations"]


@pytest.mark.parametrize("separator", [r"\r\n", "#015#12", "#015#012", "/@/", " /@/ "])
def test_partial_header_without_empty_line_has_no_guessed_body(separator):
    raw = separator.join(("GET /mail/example.txt HTTP/1.1", "X-Forwarded-For: 192.0.2.5"))
    result = parse_http_payload(raw)
    assert result["parse_status"] == "partial"
    assert result["protocol"] == "HTTP/1.1"
    assert result["headers"] == {"x-forwarded-for": ["192.0.2.5"]}
    assert result["body"] == "" and "body" not in result["raw_source_spans"]
    assert "headers_terminator_missing" in result["warnings"]


def test_octal_aliases_and_shared_padding_at_a_blank_line():
    cases = [
        "POST / HTTP/1.1#015#12Host: fixture.invalid#015#012#015#12  body",
        "POST / HTTP/1.1 /@/ Host: fixture.invalid /@/ /@/   body",
    ]
    for raw in cases:
        result = parse_http_payload(raw)
        assert result["parse_status"] == "success"
        assert result["body"] == "  body"
        assert result["headers"] == {"host": ["fixture.invalid"]}


def test_stored_octal_frame_preserves_the_request_when_first_header_is_clipped():
    raw = "GET /sample HTTP/1.1#015#12X-Forw"
    result = parse_http_payload(raw)
    assert result["parse_status"] == "partial" and result["protocol"] == "HTTP/1.1"
    assert result["headers"] == {} and "body" not in result["raw_source_spans"]
    assert "header_line_not_recognized" in result["warnings"]


@pytest.mark.parametrize("suffix", [
    'X-Note: "contains /@/ a marker" /@/ /@/ text',
    "X-Note: text /@/ not a header /@/ /@/ text",
    "X-Note: text#015#12X-Other: extra#015#12#015#12text",
])
def test_an_ambiguous_header_leaves_only_previously_confirmed_fields(suffix):
    raw = "GET /somewhere/@/example HTTP/1.1 /@/ Host: fixture.invalid /@/ " + suffix
    result = parse_http_payload(raw)
    assert result["parse_status"] == "partial"
    assert result["uri"] == "/somewhere/@/example" and result["protocol"] == "HTTP/1.1"
    assert result["headers"] == {"host": ["fixture.invalid"]}
    assert "capture_line_endings_ambiguous" in result["warnings"]
    assert "body" not in result["raw_source_spans"]


def test_actual_line_breaks_keep_literal_tokens_in_header_and_body():
    raw = "POST / HTTP/1.1\r\nX-Note: literal /@/ #015#012 #015#12\\r\\n\r\n\r\n/@/\n#015#12"
    assert parse_http_payload(raw) == parse_v3(raw)


def test_empty_serialized_body_has_a_verified_zero_width_source_range():
    raw = "GET / HTTP/1.1#015#12#015#12"
    result = parse_http_payload(raw)
    assert result["parse_status"] == "success"
    assert result["body"] == "" and result["raw_source_spans"]["body"] == [[len(raw), len(raw)]]


def test_unrecognized_input_never_gets_a_stored_header_or_body():
    raw = "X-Note: HTTP/1.1#015#12X-Other: value#015#12#015#12body"
    assert parse_http_payload(raw) == parse_v3(raw)


def test_excess_headers_leave_a_bounded_partial_result():
    raw = "#015#12".join(["GET / HTTP/1.1", *["X-Field: value"] * (MAX_HEADER_FIELDS + 1), "", "body"])
    result = parse_http_payload(raw)
    assert result["parse_status"] == "partial"
    assert len(result["headers"]["x-field"]) == MAX_HEADER_FIELDS
    assert result["body"] == "" and "body" not in result["raw_source_spans"]
    assert "capture_inspection_limit" in result["warnings"]
