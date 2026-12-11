"""Regression coverage for complete raw-source units under the 500-character limit."""

import json

import pytest

from app.agent import input_builder_v244, input_builder_v245
from app.agent.input_builder import ESTIMATED_CHARS_PER_TOKEN
from app.agent.multipart_fields_v242 import multipart_layout
from app.agent.source_units_v245 import source_units
from app.services.http_parser_v6 import parse_http_payload


SYSLOG_PREFIX = "<13>Jan  1 00:00:00 inventory.example.test notes,new,,"
FILENAME = '"north, monthly_inventory_' + "x" * 350 + ' report ""reviewed"".csv"'
TAIL = "region=west-coast"


def syslog_csv():
    leading_column = "a" * (465 - len(SYSLOG_PREFIX) - 2)
    raw = SYSLOG_PREFIX + leading_column + ",," + FILENAME + ",,"
    padding = "b" * (1000 - len(raw) - len("region=") - 1)
    return raw + padding + "," + TAIL + ",recorded"


def build(raw, *, builder=input_builder_v245, context=32768):
    parsed = parse_http_payload(raw)
    fitted = builder.build_agent_input({}, raw, parsed, context, 3072,
        evidence_selection=True, fixed_rules_version=builder.FIXED_RULES_VERSION)
    return fitted, json.loads(fitted.text)


def payload_quotes(raw, fitted, document, *, limit=500):
    items = [item for item in document["evidence_candidates"]["items"] if item["field"] == "payload"]
    assert len({item["source_id"] for item in items}) == len(items)
    assert len(fitted.text) <= fitted.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN
    assert sum(len(item["excerpt"]) for item in items) == fitted.submitted_payload_chars
    cursor = 0
    for left, right in fitted.retained_payload_spans:
        start = left
        while cursor < len(items) and items[cursor]["start"] < right:
            item = items[cursor]
            assert item["start"] == start < item["end"] <= right
            assert item["excerpt"] == raw[start:item["end"]]
            assert 0 < len(item["excerpt"]) <= limit
            start = item["end"]
            cursor += 1
        assert start == right
    assert cursor == len(items)
    return items


@pytest.mark.parametrize("ending", ["", "\r\n"])
def test_complete_quoted_column_and_trailing_value_at_capture_block_boundaries(ending):
    raw = syslog_csv() + ending
    filename_start = raw.index(FILENAME)
    assert filename_start < 500 < filename_start + len(FILENAME)
    assert raw.index(TAIL) + len("region=") == 1000
    parsed = parse_http_payload(raw)
    assert parsed["parse_status"] == "failed"
    units = {raw[start:end] for start, end in source_units(raw, parsed)}
    assert {FILENAME, TAIL} <= units

    fitted, document = build(raw)
    items = payload_quotes(raw, fitted, document)
    excerpts = [item["excerpt"] for item in items]
    assert not fitted.input_truncated
    assert fitted.retained_payload_spans == ((0, len(raw)),)
    assert document["input_policy_version"] == "agent-input-v10"
    assert document["evidence_candidates"]["version"] == "evidence-selection-v5"
    assert "capture_boundary_context" not in document
    assert any(FILENAME in excerpt for excerpt in excerpts)
    assert any(TAIL in excerpt for excerpt in excerpts)
    assert any(300 < len(excerpt) <= 500 for excerpt in excerpts)

    previous, preceding = build(raw, builder=input_builder_v244)
    previous_excerpts = [item["excerpt"] for item in payload_quotes(raw, previous, preceding, limit=300)]
    assert not any(FILENAME in excerpt for excerpt in previous_excerpts)


def test_delimited_capture_keeps_exact_http_json_values_and_excludes_verified_head_framing():
    separator = "#015#12"
    target = "/notes/" + "y" * 405 + "?mode=preview"
    note = '"note":"' + "x" * 395 + ' /@/ label #015#12"'
    body = "{" + note + ',"mode":"preview"}'
    raw = separator.join((f"POST {target} HTTP/1.1", "Host: example.test", "Content-Type: application/json", "", body))
    parsed = parse_http_payload(raw)
    assert parsed["parse_status"] == "success"
    units = {raw[start:end] for start, end in source_units(raw, parsed)}
    assert {target, note} <= units
    fitted, document = build(raw)
    items = payload_quotes(raw, fitted, document)
    assert not fitted.input_truncated
    assert document["capture_boundary_context"]["excluded_capture_chars"] == 4 * len(separator)
    body_start = raw.index(body)
    assert all(separator not in item["excerpt"] for item in items if item["end"] <= body_start)
    assert any(note in item["excerpt"] for item in items)
    assert any(target in item["excerpt"] for item in items)


def test_standalone_assignment_keeps_a_short_value_across_the_500_character_cut():
    raw = "a" * 491 + "; region=west-coast; " + "b" * 760
    assert raw.index(TAIL) + len("region=") == 500
    parsed = parse_http_payload(raw)
    units = {raw[start:end] for start, end in source_units(raw, parsed)}
    assert TAIL in units
    fitted, document = build(raw)
    items = payload_quotes(raw, fitted, document)
    assert any(TAIL in item["excerpt"] for item in items)


def test_plain_text_keeps_a_delimited_filename_whole():
    filename = "monthly-report.csv"
    raw = "a" * 491 + " " + filename + " 작성 완료"
    assert raw.index(filename) < 500 < raw.index(filename) + len(filename)
    fitted, document = build(raw)
    assert any(filename in item["excerpt"] for item in payload_quotes(raw, fitted, document))


def test_long_http_header_keeps_a_verified_quoted_parameter_whole():
    parameter = 'filename="monthly archive.csv"'
    header = "X-Note: " + "a" * 480 + "; " + parameter
    assert len(header) > 500
    raw = "\r\n".join(("GET /notes HTTP/1.1", "Host: example.test", header, "", ""))
    parsed = parse_http_payload(raw)
    assert parsed["parse_status"] == "success"
    units = {raw[start:end] for start, end in source_units(raw, parsed)}
    assert parameter in units and header not in units
    fitted, document = build(raw)
    items = payload_quotes(raw, fitted, document)
    assert any(parameter in item["excerpt"] for item in items)


def test_multipart_retains_part_context_with_excerpts_longer_than_300_characters():
    boundary = "example-form-boundary"
    disposition = 'Content-Disposition: form-data; name="note"'
    ending = "끝에 기록한 메모"
    body = "\r\n".join((f"--{boundary}", disposition, "", "x" * 1_675 + ending, f"--{boundary}--", ""))
    parsed = parse_http_payload(body)
    layout = multipart_layout(body, parsed)
    assert layout is not None and len(layout.parts) == 1
    part, = layout.parts
    fitted, document = build(body)
    items = {item["source_id"]: item for item in payload_quotes(body, fitted, document)}
    context = document["body_context_windows"]
    link, = context["multipart_parts"]
    header = items[link["header_source_id"]]
    values = [items[source] for source in link["value_source_ids"]]
    assert link["complete"] and disposition in header["excerpt"]
    assert all(part.content_start <= item["start"] < item["end"] <= part.content_end for item in values)
    assert any(len(item["excerpt"]) > 300 for item in values)
    assert any(ending in item["excerpt"] for item in values)


def test_unfinished_quoted_column_does_not_create_a_csv_layout_or_hide_literal_separators():
    raw = SYSLOG_PREFIX + '"with flag /@/, quoted single, and no end; ' + "a" * 536 + ",next"
    parsed = parse_http_payload(raw)
    assert parsed["parse_status"] == "failed"
    assert not source_units(raw, parsed)
    fitted, document = build(raw)
    items = payload_quotes(raw, fitted, document)
    assert fitted.retained_payload_spans == ((0, len(raw)),)
    assert "capture_boundary_context" not in document
    assert any("/@/" in item["excerpt"] for item in items)


def test_hard_cut_does_not_split_a_crlf_in_contiguously_submitted_text():
    raw = "a" * 499 + "\r\n" + "b" * 520
    fitted, document = build(raw)
    items = payload_quotes(raw, fitted, document)
    assert fitted.retained_payload_spans == ((0, len(raw)),)
    assert all(item["end"] != 500 for item in items)
    assert any("\r\n" in item["excerpt"] for item in items)


@pytest.mark.parametrize(("context", "truncated"), [(32768, False), (7800, True)])
def test_oversized_unit_and_budget_gap_never_create_a_joined_quote(context, truncated):
    value = '"long, ' + "x" * 8300 + ' report"'
    raw = SYSLOG_PREFIX + value + ",pending," + TAIL
    parsed = parse_http_payload(raw)
    units = {raw[start:end] for start, end in source_units(raw, parsed)}
    assert value not in units
    fitted, document = build(raw, context=context)
    previous, _ = build(raw, builder=input_builder_v244, context=context)
    items = payload_quotes(raw, fitted, document)
    assert value not in [item["excerpt"] for item in items]
    assert fitted.retained_payload_spans == previous.retained_payload_spans
    assert fitted.submitted_payload_chars == previous.submitted_payload_chars
    assert fitted.input_truncated is truncated
    if truncated:
        assert len(fitted.retained_payload_spans) >= 2
        spans = fitted.retained_payload_spans
        assert all(left[1] < right[0] for left, right in zip(spans, spans[1:]))
