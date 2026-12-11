"""Offline checks for bounded context over exact, previously submitted excerpts."""

import json

import pytest

from app.agent import (
    evidence_pipeline_v243, evidence_pipeline_v244, input_builder_v242, input_builder_v243, input_builder_v244,
)
from app.agent.body_context_v244 import multipart_context_anchors
from app.agent.multipart_fields_v242 import multipart_layout
from app.agent.source_blocks import payload_blocks
from app.services.http_parser_v6 import parse_http_payload


BOUNDARY = "synthetic-notes-boundary"
CONTENT_TYPE = f"multipart/form-data; boundary={BOUNDARY}"
FIRST_VALUE = "작성 메모 /@/ " + "a" * 3_420 + " 첫 메모의 끝"
SECOND_VALUE = "미리 보기 " + "b" * 920 + " 둘째 메모의 끝"


def note_parts(separator="\r\n", *, first=FIRST_VALUE, second=SECOND_VALUE, closed=True):
    lines = [f"--{BOUNDARY}", 'Content-Disposition: form-data; name="note"', "", first]
    if second is not None:
        lines.extend([f"--{BOUNDARY}", 'Content-Disposition: form-data; name="preview"', "", second])
    if closed:
        lines.extend([f"--{BOUNDARY}--", ""])
    return separator.join(lines)


def request(body, separator="\r\n", *, content_type=CONTENT_TYPE):
    return separator.join(("POST /notes HTTP/1.1", "Host: example.test", f"Content-Type: {content_type}", "", body))


def build(raw, *, builder=input_builder_v244, context=32768):
    fitted = builder.build_agent_input({}, raw, parse_http_payload(raw), context, 3072,
        evidence_selection=True, fixed_rules_version=builder.FIXED_RULES_VERSION)
    return fitted, json.loads(fitted.text)


def exact_blocks(raw, fitted, document):
    blocks = {item["source_id"]: item for item in document["evidence_candidates"]["items"] if item["field"] == "payload"}
    for item in blocks.values():
        start, end = item["start"], item["end"]
        assert end - start <= 300
        assert item["excerpt"] == raw[start:end]
        assert any(left <= start < end <= right for left, right in fitted.retained_payload_spans)
    return blocks


def anchors(document):
    return document.get("body_context_windows", {}).get("multipart_parts", [])


@pytest.mark.parametrize(("separator", "with_http", "closed"), [("#015#12", True, True), ("\r\n", False, False)])
def test_multipart_connects_distant_values_to_their_own_observed_part(separator, with_http, closed):
    body = note_parts(separator, closed=closed)
    raw = request(body, separator) if with_http else body
    fitted, document = build(raw)
    blocks = exact_blocks(raw, fitted, document)
    retained_parts = anchors(document)
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None and len(layout.parts) == len(retained_parts) == 2
    assert document["input_policy_version"] == "agent-input-v9"
    assert fitted.body_evidence_layout["multipart_context"] == "applied"
    previous, previous_document = build(raw, builder=input_builder_v243)
    assert fitted.retained_payload_spans == previous.retained_payload_spans
    assert not anchors(previous_document)

    for part, link, name, suffix in zip(layout.parts, retained_parts, ["note", "preview"], ["첫 메모의 끝", "둘째 메모의 끝"]):
        assert set(link) == {"header_source_id", "value_source_ids", "complete"}
        assert link["complete"] is part.complete
        header = blocks[link["header_source_id"]]
        assert part.start <= header["start"] < part.content_start
        assert f'Content-Disposition: form-data; name="{name}"' in header["excerpt"]
        values = [blocks[source] for source in link["value_source_ids"]]
        assert 0 < len(values) <= 8 and header not in values
        assert all(part.content_start <= item["start"] < item["end"] <= part.content_end for item in values)
        assert all(header.get("capture_segment") == item.get("capture_segment") for item in values)
        assert any(item["end"] - header["start"] > 600 and suffix in item["excerpt"] for item in values)

    context_text = json.dumps(document["body_context_windows"], ensure_ascii=False)
    assert "첫 메모의 끝" not in context_text and "둘째 메모의 끝" not in context_text
    if with_http:
        assert document["capture_boundary_context"]["excluded_capture_chars"] == 4 * len(separator)
        assert all(separator not in item["excerpt"] for item in blocks.values() if item["end"] <= raw.index(body))
        assert any("/@/" in item["excerpt"] for item in blocks.values())


@pytest.mark.parametrize("kind", ["empty_part", "mismatched_boundary", "unrecognized_head"])
def test_no_part_value_anchor_without_confirmed_structure_and_value(kind):
    if kind == "empty_part":
        raw = request(note_parts(first="", second=None))
        layout = multipart_layout(raw, parse_http_payload(raw))
        assert layout is not None and layout.parts[0].content_start == layout.parts[0].content_end
    elif kind == "mismatched_boundary":
        raw = request(note_parts(), content_type="multipart/form-data; boundary=other-boundary")
    else:
        raw = "POST /notes HTTP/1.1\r\nHost: example.test\r\n" + "unmapped " * 230
        assert parse_http_payload(raw)["parse_status"] == "partial"
    fitted, document = build(raw)
    exact_blocks(raw, fitted, document)
    assert not anchors(document)
    if kind == "unrecognized_head":
        assert "body_context_windows" not in document


def test_small_budget_preserves_retained_input_without_linking_across_omission():
    raw = request(note_parts(first="노트 항목 " * 2_000, second=None))
    previous, preceding_document = build(raw, builder=input_builder_v243, context=7800)
    fitted, document = build(raw, context=7800)
    exact_blocks(raw, fitted, document)
    assert fitted.retained_payload_spans == previous.retained_payload_spans
    assert fitted.submitted_payload_chars == previous.submitted_payload_chars
    assert document["evidence_candidates"] == preceding_document["evidence_candidates"]
    assert document["input_truncation"]["payload"]
    assert len(fitted.retained_payload_spans) >= 2
    assert len(fitted.text) <= fitted.estimated_input_token_budget * 3
    assert fitted.body_evidence_layout["multipart_context"] == "input_budget_fallback"
    assert not anchors(document)


def test_multipart_anchor_does_not_connect_over_a_missing_interval():
    raw = note_parts(second=None)
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None
    part, = layout.parts
    early_end = part.content_start + 300
    late_start = part.content_start + 820
    spans = [(0, early_end), (late_start, len(raw))]
    items = list(payload_blocks(raw, spans, structural_boundaries=(part.content_start, part.content_end)))
    links = multipart_context_anchors(raw, items, spans, layout)
    assert len(links) == 1
    assert links[0]["header_source_id"] == items[0]["source_id"]
    assert links[0]["value_source_ids"] == [items[1]["source_id"]]
    assert any(item["start"] == late_start for item in items)


def test_one_window_prefers_the_cut_inside_a_value_over_whitespace(monkeypatch):
    monkeypatch.setattr(input_builder_v242, "MAX_CONTEXT_WINDOWS", 1)
    raw = "a " * 150 + "x " * 147 + "samplefield=value " * 8
    previous, preceding_document = build(raw, builder=input_builder_v243)
    fitted, document = build(raw)
    blocks = exact_blocks(raw, fitted, document)
    assert fitted.retained_payload_spans == previous.retained_payload_spans
    assert document["evidence_candidates"] == preceding_document["evidence_candidates"]
    assert fitted.body_evidence_layout["context"] == "limited"
    windows = document["body_context_windows"]["windows"]
    assert len(windows) == len(preceding_document["body_context_windows"]["windows"]) == 1
    assert windows != preceding_document["body_context_windows"]["windows"]
    left, right = (blocks[source] for source in windows[0]["source_ids"])
    value = "samplefield=value"
    value_start = raw.index(value)
    assert left["start"] <= value_start < left["end"] == right["start"] < value_start + len(value) <= right["end"]


def test_v244_keeps_v243_snapshot_replay_on_its_original_manifest():
    fixed = evidence_pipeline_v243.pipeline_artifact()
    assert fixed["sha256"] == "fcec130b8190ba26ae2bc803331de60aaafa6a262e9acd29b9ea270e184eedb2"
    assert evidence_pipeline_v244.pipeline_for_rules("waf-system-v2.43") == fixed
