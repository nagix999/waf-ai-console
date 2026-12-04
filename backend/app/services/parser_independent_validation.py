"""Check fields identified independently in a plainly structured HTTP log."""

from collections import defaultdict

from .http_parser_v4 import parse_http_payload


def _headers(pairs):
    by_name = defaultdict(list)
    for pair in pairs:
        by_name[pair["name"].lower()].append(pair["value"])
    return dict(by_name)


def _has_clear_body(parsed, body):
    # The generic parser describes the captured text. A transfer encoding or
    # serialized boundary makes the application's intended body ambiguous.
    if not body or parsed["headers"].get("transfer-encoding"):
        return False
    if any(marker in body for marker in ("/@/", "#015#012")):
        return False
    lengths = parsed["headers"].get("content-length")
    return not lengths or lengths == [str(len(body.encode("utf-8")))]


def check_observed_http(raw, candidate, field_value):
    """Return comparison states without adding human-confirmed expectations."""
    observed = parse_http_payload(raw)
    if observed["parse_status"] != "success":
        return []
    checks = []
    for field in ("protocol", "headers", "query", "body"):
        expected = field_value(observed, field)
        if not expected or field == "body" and not _has_clear_body(observed, expected):
            continue
        if not observed["raw_source_spans"].get(field):
            continue
        actual = field_value(candidate, field)
        if field == "headers":
            expected, actual = _headers(expected), _headers(actual)
        checks.append({"field": field, "status": "match" if actual == expected else "mismatch"})
    return checks
