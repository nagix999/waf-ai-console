import pytest

from app.services.http_parser_v5 import parse_http_payload as parse_v5
from app.services.http_parser_v6 import parse_http_payload
from app.services.parser_engine import valid_source_spans
from app.services.request_integrity import assess_request_integrity


@pytest.mark.parametrize("separator", ["\r\n", r"\r\n", "#015#12", " /@/ "])
@pytest.mark.parametrize("tail", ["", "/@/", '" /@/'])
def test_empty_body_and_standalone_export_marker(separator, tail):
    head = separator.join(("GET /catalog?q=1 HTTP/1.1", "Host: example.invalid", "Content-Length: 0", "", ""))
    raw = head + tail
    parsed = parse_http_payload(raw)
    assert parsed["parse_status"] == "success"
    assert (parsed["body"], parsed["body_status"]) == ("", "absent")
    assert parsed["raw_source_spans"]["body"] == [[len(head), len(head)]]
    if tail:
        assert parsed["excluded_body_marker_span"] == [len(head), len(raw)]
        assert assess_request_integrity(raw, parsed)["issues"] == []
        assert parse_v5(raw)["body"] == tail
    assert valid_source_spans(raw, parsed)


@pytest.mark.parametrize("separator", ["\r\n", "\n", r"\r\n", "#015#12", " /@/ "])
@pytest.mark.parametrize("end_with_separator", [False, True])
def test_a_recognized_header_only_capture_has_no_body(separator, end_with_separator):
    raw = separator.join(("GET /catalog?q=1 HTTP/1.1", "Host: example.invalid", "X-Client: catalog"))
    if end_with_separator:
        raw += separator
    parsed = parse_http_payload(raw)
    assert (parsed["method"], parsed["uri"], parsed["protocol"]) == ("GET", "/catalog", "HTTP/1.1")
    assert parsed["query"] == [("q", "1")] and parsed["headers"]["x-client"] == ["catalog"]
    assert (parsed["body"], parsed["body_status"]) == ("", "absent")
    assert "body" not in parsed["raw_source_spans"]
    assert "headers_terminator_missing" in parsed["warnings"]
    assert "header_line_not_recognized" not in parsed["warnings"]
    assert valid_source_spans(raw, parsed)


@pytest.mark.parametrize("raw", [
    "POST /catalog HTTP/1.1\r\nContent-Length: 3\r\n\r\n",
    "POST /catalog HTTP/1.1#015#12Content-Length: 3",
    "POST /catalog HTTP/1.1#015#12Transfer-Encoding: chunked#015#12#015#12",
    "GET /catalog HTTP/1.1#015#12Host: example.invalid#015#12X-Clip",
    "GET /catalog HTTP/1.1",
    "/@/",
])
def test_unread_body_stays_distinct_from_absent(raw):
    assert parse_http_payload(raw)["body_status"] == "unrecognized"


@pytest.mark.parametrize(("header", "body"), [
    ("Host: example.invalid", "text /@/"),
    ("Host: example.invalid", '"/@/"'),
    ("Content-Length: 3", "/@/"),
    ("Transfer-Encoding: chunked", "/@/"),
])
def test_ambiguous_or_nonempty_body_keeps_original_content(header, body):
    raw = f"POST /catalog HTTP/1.1\r\n{header}\r\n\r\n{body}"
    parsed = parse_http_payload(raw)
    assert (parsed["body"], parsed["body_status"]) == (body, "present")
    assert "excluded_body_marker_span" not in parsed
    start, end = parsed["raw_source_spans"]["body"][0]
    assert raw[start:end] == body
