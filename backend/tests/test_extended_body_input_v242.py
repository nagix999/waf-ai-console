"""Synthetic coverage for multipart source offsets and bounded context references."""

import json

import httpx
import pytest

from app import worker
from app.agent import evidence_pipeline_v241, evidence_pipeline_v242, legacy_prompts_v242, prompts
from app.agent.body_context_v242 import BodyRegions, context_windows
from app.agent.input_builder_v241 import build_agent_input as previous_input
from app.agent.input_builder_v242 import FIXED_RULES_VERSION, _add_windows, _serialize, build_agent_input
from app.agent.multipart_fields_v242 import multipart_layout
from app.agent.source_blocks import payload_blocks
from app.models import AgentRun, Analysis
from app.services.http_parser_v6 import parse_http_payload
from app.services.parser_engine import BODY_AWARE_HTTP_ENGINE
from app.services.worker_concurrency_v242 import run_analysis
from test_agent_openai import completion, install_http
from test_candidate_configurations import candidate, direct
from test_flat_evidence_v228 import wire
from test_source_repair_length_recovery_v239 import stage, user_document
from test_structural_body_input_v241 import FORM, JSON, form_at_boundary, request
from test_structural_evidence_input_v240 import assert_source_partition


BOUNDARY = "sample-boundary"
MULTIPART = f'multipart/form-data; boundary="{BOUNDARY}"'


def multipart_request(body, separator="\r\n", content_type=MULTIPART, headers=()):
    return separator.join(("POST /sample HTTP/1.1", "Host: example.test",
                           f"Content-Type: {content_type}", *headers, "", body))


def multipart_body(separator="\r\n", *, first="한글 /@/ 태그", second="둘째 값", close=True):
    lines = [f"--{BOUNDARY}", 'Content-Disposition: form-data; name="item"', "", first,
             f"--{BOUNDARY}", 'Content-Disposition: form-data; name="item"', "", second]
    if close:
        lines.extend((f"--{BOUNDARY}--", ""))
    return separator.join(lines)


def build(raw, *, previous=False, parsed=None, context=32768, output=3072):
    builder = previous_input if previous else build_agent_input
    rules = "waf-system-v2.41" if previous else FIXED_RULES_VERSION
    parsed = parse_http_payload(raw) if parsed is None else parsed
    return builder({}, raw, parsed, context, output, evidence_selection=True, fixed_rules_version=rules)


def assert_context_windows(raw, built):
    document, blocks = assert_source_partition(raw, built)
    by_id = {item["source_id"]: item for item in blocks}
    windows = []
    for window in document.get("body_context_windows", {}).get("windows", []):
        assert set(window) == {"source_ids"}
        ids = window["source_ids"]
        assert len(ids) >= 2 and len(ids) == len(set(ids))
        group = [by_id[source] for source in ids]
        assert all(left["end"] == right["start"] for left, right in zip(group, group[1:]))
        start, end = group[0]["start"], group[-1]["end"]
        assert end - start <= 600
        assert any(left <= start < end <= right for left, right in built.retained_payload_spans)
        windows.append((start, end))
    assert len(windows) == len(set(windows))
    if windows:
        assert set(document["body_context_windows"]) == {"note", "windows"}
        assert isinstance(document["body_context_windows"]["note"], str)
    return document, windows


@pytest.mark.parametrize("separator", ["\r\n", r"\r\n", "#015#012", "#015#12"])
def test_multipart_uses_original_parts_and_captured_separator_offsets(separator):
    body = multipart_body(separator)
    raw = multipart_request(body, separator)
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None and layout.complete
    assert layout.body_span == (raw.index(body), len(raw))
    assert len(layout.parts) == 2 and all(part.complete for part in layout.parts)
    assert [raw[part.content_start:part.content_end] for part in layout.parts] == ["한글 /@/ 태그", "둘째 값"]
    assert layout.parts[0].end < layout.parts[1].start
    old, new = build(raw, previous=True), build(raw)
    assert_context_windows(raw, new)
    assert old.retained_payload_spans == new.retained_payload_spans


def test_headerless_multipart_detects_exact_boundaries_without_treating_inline_text_as_delimiter():
    label = f"표시용 접두사 --{BOUNDARY}-- 파일명"
    raw = multipart_body(first=label)
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None and layout.complete
    assert layout.body_span == (0, len(raw))
    assert len(layout.parts) == 2
    first = layout.parts[0]
    assert raw[first.content_start:first.content_end] == label


def test_multipart_framing_can_be_observed_in_an_http_body_without_content_type():
    body = multipart_body()
    raw = request(body)
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None and layout.complete
    assert layout.body_span == (raw.index(body), len(raw))
    assert build(raw).body_evidence_layout["format"] == "multipart"


def test_multipart_keeps_verified_previous_part_when_last_close_is_missing():
    raw = multipart_request(multipart_body(second="뒤쪽 수집 구간", close=False))
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None and not layout.complete
    assert len(layout.parts) == 2
    first, final = layout.parts
    assert first.complete and not final.complete
    assert raw[first.content_start:first.content_end] == "한글 /@/ 태그"
    assert raw[final.content_start:].startswith("뒤쪽 수집 구간")
    assert_context_windows(raw, build(raw))


def test_multipart_context_never_joins_two_confirmed_parts():
    raw = multipart_request(multipart_body(first="a" * 900, second="b" * 920))
    layout = multipart_layout(raw, parse_http_payload(raw))
    assert layout is not None and layout.complete
    _, windows = assert_context_windows(raw, build(raw))
    assert windows
    assert all(any(part.start <= left < right <= part.end for part in layout.parts) for left, right in windows)


@pytest.mark.parametrize("content_type,headers", [
    ("multipart/form-data; boundary=other", ()),
    (f"multipart/form-data; boundary={BOUNDARY}; boundary=other", ()),
    (MULTIPART, ("Content-Type: text/plain",)),
    (MULTIPART, ("Content-Encoding: gzip",)),
    (MULTIPART, ("Transfer-Encoding: chunked",)),
])
def test_multipart_conflicting_or_unverified_framing_falls_back(content_type, headers):
    raw = multipart_request(multipart_body(), content_type=content_type, headers=headers)
    assert multipart_layout(raw, parse_http_payload(raw)) is None
    old, new = build(raw, previous=True), build(raw)
    _, old_blocks = assert_source_partition(raw, old)
    _, new_blocks = assert_source_partition(raw, new)
    assert new_blocks == old_blocks


@pytest.mark.parametrize("http", [False, True])
def test_context_reads_across_a_hard_cut_in_plain_text_without_copying_raw(http):
    body, text = form_at_boundary(300)
    body += " " + "화면 설명 " * 30
    raw = request(body, "text/plain") if http else body
    previous, current = build(raw, previous=True), build(raw)
    document, windows = assert_context_windows(raw, current)
    start = raw.index(text)
    assert any(left <= start < start + len(text) <= right for left, right in windows)
    assert current.retained_payload_spans == previous.retained_payload_spans
    assert text not in json.dumps(document["body_context_windows"], ensure_ascii=False)


def test_plain_context_stays_within_paragraphs_and_preserves_existing_raw_spans():
    first = "a" * 298 + "\n\n"
    second = "b" * 320 + "\n\n"
    raw = first + second + "c" * 380
    previous, current = build(raw, previous=True), build(raw)
    _, windows = assert_context_windows(raw, current)
    boundaries = (len(first), len(first) + len(second))
    assert current.retained_payload_spans == previous.retained_payload_spans
    assert not any(left < cut < right for left, right in windows for cut in boundaries)


def test_existing_line_boundaries_are_enough_for_a_regular_multiline_body():
    raw = "\r\n".join(f"문장 {index} " + "a" * 200 for index in range(7))
    _, windows = assert_context_windows(raw, build(raw))
    assert not windows


def test_generic_text_keeps_a_short_line_that_previously_crossed_a_cut():
    first = "a" * 50 + "\r\n"
    middle = "설명 " + "b" * 255 + "\r\n"
    raw = first + middle + "마지막 줄 " + "c" * 80
    _, previous = assert_source_partition(raw, build(raw, previous=True))
    _, current = assert_source_partition(raw, build(raw))
    start, end = len(first), len(first) + len(middle)
    assert not any(item["start"] <= start < end <= item["end"] for item in previous)
    assert any(item["start"] <= start < end <= item["end"] for item in current)


def test_input_budget_never_bridges_omitted_text_with_a_context_window():
    raw = "남긴 요청 본문 " * 4000
    options = {"context": 8192, "output": 1024}
    previous, current = build(raw, previous=True, **options), build(raw, **options)
    document, _ = assert_context_windows(raw, current)
    assert previous.retained_payload_spans == current.retained_payload_spans
    assert len(current.retained_payload_spans) >= 2
    assert document["input_truncation"]["payload"]


def test_even_neighboring_source_ids_do_not_bridge_a_missing_raw_span():
    raw = "a" * 620
    spans = [(0, 299), (321, 620)]
    items = list(payload_blocks(raw, spans))
    regions = BodyRegions((0, len(raw)), (), ((0, len(raw)),))
    assert len(items) == 2
    assert not context_windows(items, spans, regions)


@pytest.mark.parametrize("raw", [
    request(form_at_boundary(300)[0], FORM),
    request('{"memo":"' + "a" * 305 + '","message":"확인"}', JSON),
])
def test_v241_form_and_json_candidates_are_reused_without_context_changes(raw):
    current = build(raw)
    previous, _ = assert_source_partition(raw, build(raw, previous=True))
    updated, windows = assert_context_windows(raw, current)
    assert updated["input_policy_version"] == "agent-input-v7"
    assert updated["evidence_candidates"] == previous["evidence_candidates"]
    assert not windows


def test_context_references_are_omitted_when_no_serialization_budget_remains():
    body, _ = form_at_boundary(300)
    current = build(body)
    document, windows = assert_context_windows(body, current)
    assert windows
    source_pairs = document.pop("body_context_windows")["windows"]
    baseline = _serialize(document)
    assert _add_windows(document, source_pairs, len(baseline)) == "input_budget_fallback"
    assert _serialize(document) == baseline


def test_v242_execution_manifest_preserves_the_previous_rules():
    previous = evidence_pipeline_v241.pipeline_artifact()
    current = evidence_pipeline_v242.pipeline_artifact()
    assert previous["sha256"] == "d9ab9f9eebe4620029514ddc91861d1cc77df40d4e5e751f6c7c96045ecf86d5"
    assert evidence_pipeline_v242.pipeline_for_rules("waf-system-v2.41") == previous
    assert set(previous["files"].items()) < set(current["files"].items())
    assert {"input_builder_v242.py", "body_context_v242.py", "multipart_fields_v242.py"} <= set(current["files"])


@pytest.mark.usefixtures("registered_vllm_target")
@pytest.mark.parametrize("kind", ["generic", "multipart"])
def test_http_v6_roles_receive_context_and_v3_returns_exact_quotes(client, candidate, event_payload, monkeypatch, kind):
    monkeypatch.setattr(prompts, "TEST_CANDIDATE_RULES", legacy_prompts_v242)
    if kind == "generic":
        body, text = form_at_boundary(300)
        raw = request(body + " " + "화면 설명 " * 30, "text/plain")
    else:
        separator = "#015#12"
        text = "합성 파일 자료"
        body = multipart_body(separator, first="a" * 480 + text)
        raw = multipart_request(body, separator)
    prepared = client.post("/api/v1/admin/parsers/bundled-candidates")
    assert prepared.status_code == 200
    parser = next(row for row in prepared.json()["items"] if row["engine_version"] == BODY_AWARE_HTTP_ENGINE)
    config = {**candidate, "parser_version_id": parser["id"], "evidence_editor_enabled": False,
              "evidence_editor_profile_id": None}
    response = direct(client, {**event_payload, "payload": raw, "vendor_score": 2}, config)
    assert response.status_code == 202, response.text
    identifier = response.json()["items"][0]["analysis_id"]
    documents = []

    def respond(request, _count):
        assert stage(request) == "analysis"
        document = user_document(request)
        documents.append(document)
        items = document["evidence_candidates"]["items"]
        needle = "return" if kind == "generic" else text
        chosen = next(item for item in items if needle in item["excerpt"])
        assert any(chosen["source_id"] in window["source_ids"] for window in document["body_context_windows"]["windows"])
        value = wire()
        value.update(verdict="false_positive", confidence_score=.61, decision_issue=None,
                     summary_ko="본문에서 일반 텍스트 값을 전달했습니다.")
        value["threat_analysis"]["severity"] = "NONE"
        value["evidence"] = [{"evidence_id": "e1", "source_id": chosen["source_id"],
                             "interpretation_ko": "합성 요청에 전달된 일반 텍스트 값입니다.",
                             "supports": "normal_request", "related_evidence_ids": []}]
        return httpx.Response(200, json=completion(json.dumps(value)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        analysis = worker.claim_next(db, "synthetic-v242", 60, purpose="test")
        assert analysis.id == identifier
        owner, attempt = analysis.lease_owner, analysis.attempt_count
    run_analysis(app.session_factory, app.crypto, app.settings, identifier, owner, attempt)
    with app.session_factory() as db:
        analysis = db.get(Analysis, identifier)
        assert analysis.status == "completed", analysis.error_code
        run = db.query(AgentRun).filter_by(analysis_id=identifier).one()
        parser_step = next(step for step in run.steps if step.step_type == "parser")
        assert parser_step.metadata_json["parser_version"] == BODY_AWARE_HTTP_ENGINE
        step = next(step for step in run.steps if step.step_type == "agent_input")
        recorded = json.loads(app.crypto.decrypt_text(step.output_ciphertext))
        assert json.loads(recorded["user_input"]) == documents[0]
        assert recorded["body_evidence_layout"]["context"] == "applied"
        assert recorded["body_evidence_layout"]["format"] == kind
        assert "body_evidence_layout" not in step.metadata_json
        assert "body_context_windows" not in step.metadata_json
        assert text not in json.dumps(step.metadata_json)

    assert len(requests) == 2 and documents[0] == documents[1]
    response = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["schema_version"] == "waf-analysis-v3"
    assert result["policy"]["fixed_rules_version"] == FIXED_RULES_VERSION
    assert "body_context_windows" not in result and result["evidence"]
    for evidence in result["evidence"]:
        assert 0 < len(evidence["excerpt"]) <= 300
        assert evidence["source_spans"]
        for span in evidence["source_spans"]:
            assert raw[span["start"]:span["end"]] == evidence["excerpt"]
