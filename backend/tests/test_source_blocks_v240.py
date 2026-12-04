import pytest

from app.agent.source_blocks import MAX_BLOCK_CHARS, build_source_catalog as legacy_catalog
from app.agent.source_blocks_v240 import MAX_REQUEST_BOUNDARIES, build_source_catalog, request_boundaries
from app.services.http_parser import parse_http_payload as parse_http_v3
from app.services.http_parser_v6 import parse_http_payload


def catalog_items(raw, parsed, spans=None, **kwargs):
    spans = [(0, len(raw))] if spans is None else spans
    items = build_source_catalog(raw, spans, [], False, parsed=parsed, **kwargs)["items"]
    assert all(raw[item["start"]:item["end"]] == item["excerpt"] for item in items)
    assert all(0 < len(item["excerpt"]) <= MAX_BLOCK_CHARS for item in items)
    assert "".join(item["excerpt"] for item in items) == "".join(raw[start:end] for start, end in spans)
    assert all(a["end"] <= b["start"] for a, b in zip(items, items[1:]))
    assert all(any(start <= item["start"] < item["end"] <= end for start, end in spans) for item in items)
    return items


@pytest.mark.parametrize("delimiter", ["\r\n", r"\r\n", "#015#012", " /@/ "])
def test_request_pairs_and_repeated_headers_keep_wire_order_and_decoding(delimiter):
    raw = delimiter.join(("GET /상품?q=a%26b&q=second HTTP/1.1", "X-Label: sample", "Range: bytes=0-100",
                          "X-Label: another", "", '{"note":"본문"}'))
    parsed = parse_http_payload(raw)
    items = catalog_items(raw, parsed)
    start = raw.index("q=a%26b")
    assert [item["excerpt"] for item in items] == [
        "GET /상품?", "q=a%26b&", "q=second", f" HTTP/1.1{delimiter}",
        f"X-Label: sample{delimiter}", f"Range: bytes=0-100{delimiter}",
        f"X-Label: another{delimiter}{delimiter}", '{"note":"본문"}',
    ]
    assert items[1]["start"] == start


def test_long_headers_keep_nearby_short_header_and_conventional_cookie_pairs():
    first = "short=" + "a" * 110
    second = 'middle="' + "b" * 110 + '"'
    third = "last=" + "c" * 110
    raw = ("GET /orders HTTP/1.1\r\nX-Long: " + "h" * 490 + "\r\nCookie: "
           + "; ".join((first, second, third)) + "\r\nRange: bytes=0-100\r\n\r\n")
    items = catalog_items(raw, parse_http_payload(raw))
    texts = [item["excerpt"] for item in items]
    assert texts[-4:] == [f"Cookie: {first}; ", f"{second}; ", f"{third}\r\n", "Range: bytes=0-100\r\n\r\n"]


@pytest.mark.parametrize("value", ['ambiguous="x;y"', "separator_missing", "empty=;", "one=valid;; two=value"])
def test_ambiguous_cookie_uses_length_cap_without_fabricated_subfield_boundaries(value):
    raw = "GET / HTTP/1.1\r\nCookie: before=" + "a" * 305 + "; " + value + "\r\nHost: example.test\r\n\r\n"
    parsed = parse_http_payload(raw)
    starts = [item["start"] for item in catalog_items(raw, parsed)]
    assert starts == [0, raw.index("Cookie:"), raw.index("Cookie:") + MAX_BLOCK_CHARS, raw.index("Host:")]


def test_unknown_packet_and_unverified_spans_fall_back_to_same_fragments():
    raw = 'arbitrary text: ' + "A" * 440
    parsed = parse_http_payload(raw)
    assert catalog_items(raw, parsed) == legacy_catalog(raw, [(0, len(raw))], [], False, parsed=parsed)["items"]
    raw = "GET /?item=blue HTTP/1.1\r\nHost: example.test\r\n\r\n" + "X-Body: content"
    parsed = parse_http_payload(raw)
    parsed["raw_source_spans"]["query"][0][0] = raw.index("tem=")
    parsed["headers"]["host"] = ["fabricated.test"]
    body_start = raw.index("X-Body:")
    parsed["headers"]["x-body"] = ["content"]
    parsed["raw_source_spans"]["headers.x-body"] = [[body_start, len(raw)]]
    assert request_boundaries(raw, parsed) == (raw.index("\r\n"), body_start)


def test_nonadjacent_submitted_ranges_never_bridge_and_cross_candidate_hints_stay_valid():
    raw = "GET /?q=one&q=two HTTP/1.1\r\nHost: example.test\r\n\r\nbody"
    start, end = raw.index("one"), raw.index("two") + 3
    hints = {"items": [{"start": start, "end": end, "original": raw[start:end]}]}
    parsed = parse_http_payload(raw)
    items = catalog_items(raw, parsed, decoding=hints)
    assert sum(item.get("decoded_hint_indexes") == [0] for item in items) == 2
    items = catalog_items(raw, parsed, [(0, start + 2), (start + 5, len(raw))], decoding=hints)
    assert all("decoded_hint_indexes" not in item for item in items)


def test_large_query_keeps_boundaries_bounded_and_raw_complete():
    query = "&".join(f"q={n}" for n in range(1200))
    raw = f"GET /?{query} HTTP/1.1\r\nHost: example.test\r\n\r\n"
    parsed = parse_http_v3(raw)
    boundaries = request_boundaries(raw, parsed)
    assert len(boundaries) <= MAX_REQUEST_BOUNDARIES
    assert raw.index("Host:") in boundaries
    catalog_items(raw, parsed)
