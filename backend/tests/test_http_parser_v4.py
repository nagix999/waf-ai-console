import pytest

from app.services.http_parser import parse_http_payload as parse_v3
from app.services.http_parser_v4 import parse_http_payload


@pytest.mark.parametrize("suffix", [
    r'\r\nHost: example.test\r\n\r\n{"quantity": 2}',
    r'\nHost: example.test\n\n{"quantity": 2}',
    '#015#012Host: example.test#015#012#015#012{"quantity": 2}',
    ' /@/ Host: example.test /@/ /@/ {"quantity": 2}',
    '/@/Host:example.test',
    " /@/ \t",
])
def test_reads_only_the_version_and_request_line_before_a_stored_boundary(suffix):
    line = "POST /주문?item=1&item=2 HTTP/1.1"
    raw = line + suffix
    original = parse_v3(raw)
    assert original["protocol"] is None

    parsed = parse_http_payload(raw)
    start, end = parsed["raw_source_spans"]["protocol"][0]
    assert parsed["protocol"] == raw[start:end] == "HTTP/1.1"
    assert parsed["request_line"] == line
    assert parsed["raw_source_spans"]["request_line"] == [[0, len(line)]]
    assert parsed["parse_status"] == "partial"
    assert parsed["query"] == [("item", "1"), ("item", "2")]
    assert parsed["headers"] == {}
    assert parsed["body"] == ""
    assert parsed["warnings"] == [code for code in original["warnings"]
                                  if code != "request_protocol_not_recognized"]
    for field in ("method", "request_target", "path", "query"):
        assert parsed["raw_source_spans"][field] == original["raw_source_spans"][field]


@pytest.mark.parametrize("raw", [
    r"GET /orders HTTP/1.1test\r\nHost: example.test",
    r"GET /orders HTTP/1.10\r\nHost: example.test",
    r"GET /orders HTTP/1.1\rHost: example.test",
    "GET /orders HTTP/1.1/@/arbitrary text",
    "GET /orders HTTP/1.1/@/missing colon",
    "GET /orders HTTP/1.1/@/ /@/",
    r"GET /orders?item=HTTP/1.1#015#012",
    r"GET /orders?/x=/@/ X-Note: HTTP/1.1\r\n",
    r"X-Note: HTTP/1.1\r\nHost: example.test",
    r"<html>GET /orders HTTP/1.1\r\n</html>",
    "GET /orders\nX-Note: HTTP/1.1\n\nHTTP/1.1 /@/",
])
def test_other_text_is_not_promoted_to_request_version(raw):
    assert parse_http_payload(raw) == parse_v3(raw)


@pytest.mark.parametrize("separator", ["\r\n", "\n"])
def test_actual_newlines_and_body_literals_keep_the_previous_result(separator):
    raw = separator.join(["POST /orders HTTP/1.1", "Host: example.test", "", r"value\r\n#015#012 /@/"])
    assert parse_http_payload(raw) == parse_v3(raw)
