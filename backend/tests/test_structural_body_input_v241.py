"""Synthetic regressions for body fields and the existing evidence contract."""

import json

import httpx
import pytest

from app import worker
from app.agent import legacy_prompts_v241, prompts
from app.agent import evidence_pipeline_v240, evidence_pipeline_v241, input_builder_v241
from app.agent.input_builder_v240 import build_agent_input as build_previous
from app.agent.input_builder_v241 import build_agent_input
from app.models import AgentRun, Analysis
from app.result_contracts import validate_new_result
from app.services.http_parser_v6 import parse_http_payload
from app.services.worker_concurrency_v241 import run_analysis
from test_agent_openai import completion, install_http
from test_candidate_configurations import candidate, direct
from test_flat_evidence_v228 import wire
from test_source_repair_length_recovery_v239 import stage, user_document
from test_structural_evidence_input_v240 import assert_source_partition


RULES = "waf-system-v2.41"
PREVIOUS = "waf-system-v2.40"
FORM = "application/x-www-form-urlencoded"
JSON = "application/json"


def request(body, content_type=None, *, headers=""):
    declaration = f"Content-Type: {content_type}\r\n" if content_type else ""
    return f"POST /sample HTTP/1.1\r\nHost: example.test\r\n{declaration}{headers}\r\n{body}"


def build(raw, *, previous=False, parsed=None, context=32768, output=3072):
    builder, rules = (build_previous, PREVIOUS) if previous else (build_agent_input, RULES)
    return builder({}, raw, parse_http_payload(raw) if parsed is None else parsed,
                   context, output, evidence_selection=True, fixed_rules_version=rules)


def contains_span(blocks, start, end):
    return any(item["start"] <= start < end <= item["end"] for item in blocks)


def form_at_boundary(offset):
    item = "pcapRawdata=return"
    prefix = "memo=" + "a" * (offset - len("memo=&pcapRawdata=")) + "&"
    return prefix + item, item


@pytest.mark.parametrize("value_offset", [299, 300, 301])
def test_form_key_and_value_survive_old_block_boundary(value_offset):
    body, field = form_at_boundary(value_offset)
    assert body.index("return") == value_offset
    raw = request(body, FORM)
    previous = build(raw, previous=True)
    current = build(raw)
    _, old = assert_source_partition(raw, previous)
    document, new = assert_source_partition(raw, current)
    start = raw.index(field)
    end = start + len(field)

    assert not contains_span(old, start, end)
    assert contains_span(new, start, end)
    assert current.retained_payload_spans == previous.retained_payload_spans == ((0, len(raw)),)
    assert not document["input_truncation"]["payload"]
    assert document["input_policy_version"] == "agent-input-v6"


def test_form_escapes_and_duplicate_fields_keep_distinct_exact_positions():
    first = "item=a%26b%3Dc"
    second = "item=z=1"
    raw = request(f"memo={'a' * 280}&{first}&{second}&blank=", f"{FORM}; charset=UTF-8")
    _, blocks = assert_source_partition(raw, build(raw))
    for literal in (first, second, "blank="):
        start = raw.index(literal)
        assert contains_span(blocks, start, start + len(literal))
    first_start = raw.index(first)
    assert not any(first_start < item["start"] < first_start + len(first) for item in blocks)


@pytest.mark.parametrize("tail", ["%", "%2"])
def test_declared_short_form_keeps_complete_field_before_truncated_escape(tail):
    body, field = form_at_boundary(300)
    body += "&unfinished=" + tail
    raw = request(body, FORM, headers=f"Content-Length: {len(body) + 40}\r\n")
    built = build(raw)
    _, blocks = assert_source_partition(raw, built)
    start = raw.index(field)
    assert contains_span(blocks, start, start + len(field))
    assert built.body_evidence_layout["syntax"] == "partial"


@pytest.mark.parametrize("content_type", [None, "application/problem+json; charset=UTF-8"])
def test_nested_json_preserves_member_spans_and_escaped_string_content(content_type):
    note = r'"note":"한글 } , \"확인\" \\ /@/"'
    body = '{"outer":{"memo":"' + "a" * 270 + '",' + note + ',"flag":true,"flag":false}}'
    raw = request(body, content_type) if content_type else body
    old = build(raw, previous=True)
    current = build(raw)
    _, blocks = assert_source_partition(raw, current)
    assert current.retained_payload_spans == old.retained_payload_spans
    for literal in (note, '"flag":true', '"flag":false'):
        start = raw.index(literal)
        assert contains_span(blocks, start, start + len(literal))


def test_declared_json_uses_completed_member_before_incomplete_tail():
    field = '"message":"완료 확인"'
    body = '{"memo":"' + "a" * 283 + '",' + field + ',"partial":"unfinished'
    raw = request(body, JSON)
    start = raw.index(field)
    previous = build(raw, previous=True)
    current = build(raw)
    _, old = assert_source_partition(raw, previous)
    document, new = assert_source_partition(raw, current)

    assert not contains_span(old, start, start + len(field))
    assert contains_span(new, start, start + len(field))
    assert not document["input_truncation"]["payload"]
    assert previous.retained_payload_spans == current.retained_payload_spans
    assert current.body_evidence_layout["syntax"] == "partial"


@pytest.mark.parametrize("raw", [
    "memo=" + "a" * 283 + "&pcapRawdata=return",
    '{"memo":"' + "a" * 283 + '","message":"한글", "partial":"unfinished',
    request("memo=" + "a" * 288 + "&pcapRawdata=return", JSON),
    request('{"memo":"' + "a" * 284 + '","message":"한글"}', FORM),
    request('{"memo":"' + "a" * 284 + '=x&item=a=b"}', FORM),
    request("memo=" + "a" * 288 + "&pcapRawdata=return", FORM,
            headers="Content-Type: text/plain\r\n"),
    request("memo=" + "a" * 288 + "&pcapRawdata=return", FORM,
            headers="Content-Encoding: gzip\r\n"),
    request('{"memo":"' + "a" * 284 + '","message":"한글"}!invalid', JSON),
])
def test_unverified_or_conflicting_formats_keep_previous_partition(raw):
    previous = build(raw, previous=True)
    current = build(raw)
    _, old = assert_source_partition(raw, previous)
    _, new = assert_source_partition(raw, current)
    assert previous.retained_payload_spans == current.retained_payload_spans
    assert new == old
    assert current.body_evidence_layout == {"status": "unrecognized"}


def test_declared_type_needs_a_matching_raw_header_span():
    raw = request("memo=" + "a" * 288 + "&pcapRawdata=return", "text/plain")
    parsed = parse_http_payload(raw)
    parsed["headers"]["content-type"] = [FORM]
    previous = build(raw, previous=True, parsed=parsed)
    current = build(raw, parsed=parsed)
    _, old = assert_source_partition(raw, previous)
    _, new = assert_source_partition(raw, current)
    assert new == old


def test_input_budget_keeps_old_raw_spans_without_bridging_gaps():
    raw = request("&".join(f"field{i}=" + "한글" * 49 for i in range(380)), FORM)
    options = {"context": 8192, "output": 1024}
    previous = build(raw, previous=True, **options)
    current = build(raw, **options)
    document, _ = assert_source_partition(raw, current)
    assert document["input_truncation"]["payload"]
    assert current.retained_payload_spans == previous.retained_payload_spans
    assert len(current.retained_payload_spans) >= 2


def test_body_catalog_falls_back_at_existing_serialized_input_budget():
    body = "memo=" + "a" * 284 + "&item=" + "b" * 277 + "&note=" + "c" * 21
    raw = request(body, FORM)
    previous = build(raw, previous=True)
    document, _ = assert_source_partition(raw, previous)
    document["input_policy_version"] = "agent-input-v6"
    baseline = input_builder_v241._serialize(document)
    expanded = build(raw)
    assert expanded.body_evidence_layout == {"format": "form", "status": "applied", "syntax": "complete"}
    assert len(expanded.text) > len(baseline)

    budget = len(baseline)
    fallback, diagnostic = input_builder_v241._fit_body_catalog(
        raw, parse_http_payload(raw), previous.retained_payload_spans, document, budget)
    assert diagnostic == {"format": "form", "status": "input_budget_fallback", "syntax": "complete"}
    assert len(fallback) <= budget < len(expanded.text)
    assert fallback == baseline


def test_candidate_pipeline_keeps_archived_executable_manifest():
    archived = evidence_pipeline_v240.pipeline_artifact()
    candidate = evidence_pipeline_v241.pipeline_artifact()
    assert archived["sha256"] == "74d710e19f9b18772e3b8325b5aad1bfb61ad0405f557a6d5b9d10932bf08b30"
    assert evidence_pipeline_v241.pipeline_for_rules(PREVIOUS) == archived
    assert set(archived["files"].items()) < set(candidate["files"].items())
    assert {"body_fields_v241.py", "source_blocks_v241.py", "input_builder_v241.py"} <= set(candidate["files"])


@pytest.mark.usefixtures("registered_vllm_target")
def test_candidate_roles_and_public_v3_can_use_the_same_body_excerpt(client, candidate, event_payload, monkeypatch):
    monkeypatch.setattr(prompts, "TEST_CANDIDATE_RULES", legacy_prompts_v241)
    body, field = form_at_boundary(300)
    raw = request(body, FORM)
    expected_start = raw.index(field)
    config = {**candidate, "evidence_editor_enabled": False, "evidence_editor_profile_id": None}
    response = direct(client, {**event_payload, "payload": raw, "vendor_score": 2}, config)
    assert response.status_code == 202, response.text
    identifier = response.json()["items"][0]["analysis_id"]
    documents, excerpts = [], []

    def respond(request, _count):
        assert stage(request) == "analysis"
        document = user_document(request)
        documents.append(document)
        chosen = next(item for item in document["evidence_candidates"]["items"]
                      if field in item["excerpt"])
        excerpts.append(chosen["excerpt"])
        value = wire()
        value.update(verdict="false_positive", confidence_score=.61, decision_issue=None,
                     summary_ko="요청의 필드에 문자열 값이 들어 있습니다.")
        value["threat_analysis"]["severity"] = "NONE"
        value["evidence"] = [{"evidence_id": "e1", "source_id": chosen["source_id"],
                             "interpretation_ko": "문자열이 합성 폼의 데이터 값으로 전달되었습니다.",
                             "supports": "normal_request", "related_evidence_ids": []}]
        return httpx.Response(200, json=completion(json.dumps(value)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        analysis = worker.claim_next(db, "synthetic-v241", 60, purpose="test")
        assert analysis.id == identifier
        owner, attempt = analysis.lease_owner, analysis.attempt_count
    run_analysis(app.session_factory, app.crypto, app.settings, identifier, owner, attempt)
    with app.session_factory() as db:
        analysis = db.get(Analysis, identifier)
        assert analysis.status == "completed", analysis.error_code
        saved = validate_new_result(analysis.result_json)
        run = db.query(AgentRun).filter_by(analysis_id=identifier).one()
        step = next(step for step in run.steps if step.step_type == "agent_input")
        recorded = json.loads(app.crypto.decrypt_text(step.output_ciphertext))
        assert json.loads(recorded["user_input"]) == documents[0]
        assert recorded["retained_payload_spans"] == [[0, len(raw)]]
        assert recorded["body_evidence_layout"] == {"format": "form", "status": "applied", "syntax": "complete"}
        assert "body_evidence_layout" not in step.metadata_json
        assert field not in json.dumps(step.metadata_json)

    assert len(requests) == 2
    assert documents[0] == documents[1]
    assert documents[0]["input_policy_version"] == "agent-input-v6"
    assert saved["policy"]["fixed_rules_version"] == RULES
    assert saved["verifier"]["executed"]
    assert saved["verdict"] == "false_positive"
    public = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert public.status_code == 200
    result = public.json()["result"]
    assert result["schema_version"] == "waf-analysis-v3"
    assert "body_evidence_layout" not in result
    assert result["evidence"]
    for item in result["evidence"]:
        assert item["excerpt"] == excerpts[0]
        assert 0 < len(item["excerpt"]) <= 300
        assert item["source_spans"]
        for span in item["source_spans"]:
            assert span["start"] <= expected_start < expected_start + len(field) <= span["end"]
            assert raw[span["start"]:span["end"]] == item["excerpt"]
