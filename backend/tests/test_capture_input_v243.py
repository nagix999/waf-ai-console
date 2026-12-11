"""Verified framing stays out of both the model and its original-source catalog."""

import json

import pytest

from app.agent import input_builder_v242, input_builder_v243
from app.agent.evidence import EvidenceSourceResolver
from app.services.http_parser_v6 import parse_http_payload


def build(raw, *, context=32768, decoding=None, builder=input_builder_v243, parsed=None):
    return builder.build_agent_input({}, raw, parse_http_payload(raw) if parsed is None else parsed,
        context, 0, evidence_selection=True, fixed_rules_version=builder.FIXED_RULES_VERSION, decoding=decoding)


def assert_source_offsets(raw, fitted):
    document = json.loads(fitted.text)
    blocks = [item for item in document["evidence_candidates"]["items"] if item["field"] == "payload"]
    for item in blocks:
        start, end = item["start"], item["end"]
        assert item["excerpt"] == raw[start:end]
        assert end - start <= 300
        assert any(left <= start < end <= right for left, right in fitted.retained_payload_spans)
    assert sum(len(item["excerpt"]) for item in blocks) == fitted.submitted_payload_chars
    return document, blocks


@pytest.mark.parametrize("separator", ["/@/", " /@/ ", r"\r\n", r"\n", "#015#012", "#015#12"])
def test_verified_head_separators_are_excluded_but_json_value_roles_are_visible(separator):
    body = '{"aggregate":"count(*)","filter":"north|west"}'
    raw = separator.join(("POST /reports HTTP/1.1", "Host: example.test", "Content-Type: application/json", "", body))
    report = build(raw)
    document, blocks = assert_source_offsets(raw, report)
    assert document["input_policy_version"] == "agent-input-v8"
    assert document["evidence_candidates"]["version"] == "evidence-selection-v5"
    assert document["capture_boundary_context"]["excluded_capture_chars"] == 4 * len(separator)
    assert document["capture_context"] == {"received_payload_bytes": len(raw.encode()), "received_tail_submitted": True,
        "request_tail_submitted": True, "payload_omitted": False}
    assert report.submitted_payload_chars + 4 * len(separator) == len(raw)
    assert not report.input_truncated
    assert all(separator not in item["excerpt"] for item in blocks)
    assert any('"aggregate":"count(*)"' in item["excerpt"] for item in blocks)
    assert any('"filter":"north|west"' in item["excerpt"] for item in blocks)
    assert len({item["capture_segment"] for item in blocks}) == 4
    resolver = EvidenceSourceResolver(raw, {}, parse_http_payload(raw), submitted_payload_spans=report.retained_payload_spans)
    assert resolver.rejection_reason("payload", separator) == "excerpt_not_submitted"


def test_terminal_framing_is_distinct_from_literal_slashes_in_a_header():
    raw = 'GET /reports HTTP/1.1\r\nHost: example.test\r\nX-Note: "data/@/note"\r\n\r\n /@/'
    fitted = build(raw)
    document, blocks = assert_source_offsets(raw, fitted)
    assert document["capture_context"] == {"received_payload_bytes": len(raw.encode()), "received_tail_submitted": False,
        "request_tail_submitted": True, "payload_omitted": False}
    assert sum(item["excerpt"].count("/@/") for item in blocks) == 1
    assert any('X-Note: "data/@/note"' in item["excerpt"] for item in blocks)
    assert fitted.retained_payload_spans == ((0, raw.rindex(" /@/")),)


def test_real_body_and_request_target_are_kept_and_decoder_cannot_bridge_exclusion():
    raw = ('POST /reports/@/sample HTTP/1.1/@/Host: example.test/@/Content-Type: application/json/@//@/'
           '{"label":"body/@/sample"}')
    divider = raw.index("/@/Host")
    value = "body/@/sample"
    start = raw.index(value)
    inside = {"start": start, "end": start + len(value), "original": value, "decoded": "value kept"}
    crossing = {"start": divider - 3, "end": divider + 7,
                "original": raw[divider - 3:divider + 7], "decoded": "must not be submitted"}
    decoding = {"decoder_version": "synthetic", "items": [crossing, inside], "warnings": []}
    document, blocks = assert_source_offsets(raw, build(raw, decoding=decoding))
    assert document["decoded_payload_hints"]["items"] == [inside]
    assert document["decoded_payload_hints"]["omitted_items"]
    assert sum(item["excerpt"].count("/@/") for item in blocks) == 2
    assert any("/reports/@/sample" in item["excerpt"] for item in blocks)
    assert any(value in item["excerpt"] for item in blocks)


def test_ambiguous_head_uses_previous_candidate_without_reclassifying_literals():
    raw = 'GET /reports HTTP/1.1/@/X-Note: "a/@/Host: value"/@//@/'
    fitted = build(raw)
    preceding = build(raw, builder=input_builder_v242)
    document, _ = assert_source_offsets(raw, fitted)
    old = json.loads(preceding.text)
    old["input_policy_version"] = "agent-input-v8"
    assert old == document
    assert "capture_boundary_context" not in document
    assert fitted.retained_payload_spans == preceding.retained_payload_spans


def test_budget_and_alignment_fallback_do_not_restore_capture_markers(monkeypatch):
    raw = "#015#12".join(("POST /reports HTTP/1.1", "Host: example.test", "Content-Type: text/plain", "", "한글" + " text" * 2000))

    def source_cap(*_args, **_kwargs):
        raise ValueError("source_blocks_limit_exceeded")

    monkeypatch.setattr(input_builder_v243, "build_aligned_catalog", source_cap)
    fitted = build(raw, context=5000)
    document, blocks = assert_source_offsets(raw, fitted)
    assert len(fitted.text) <= fitted.estimated_input_token_budget * 3
    assert document["capture_context"]["payload_omitted"]
    assert document["capture_context"]["request_tail_submitted"]
    assert not any("#015#12" in item["excerpt"] for item in blocks)
    by_id = {item["source_id"]: item for item in blocks}
    for window in document.get("body_context_windows", {}).get("windows", []):
        left, right = (by_id[source] for source in window["source_ids"])
        assert left["end"] == right["start"] and left["capture_segment"] == right["capture_segment"]
