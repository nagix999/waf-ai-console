"""Offline integration checks for the structural source catalog and model input."""

from copy import deepcopy
import json

import httpx
import pytest

from app import worker
from app.agent import legacy_prompts_v240, prompts
from app.agent.capture_separator_v1 import confirmed_capture_boundaries
from app.agent.contracts import EvidenceSelectionOutput
from app.agent.evidence import EvidenceSourceResolver
from app.agent.evidence_candidates import resolve_selection
from app.agent.input_builder_v239 import build_agent_input as build_previous
from app.agent.input_builder_v240 import build_agent_input
from app.models import AgentRun, Analysis
from app.result_contracts import validate_new_result
from app.services.http_parser import parse_http_payload
from app.services.parser_engine import DEFAULT_OPTIONS, parse_capture_payload
from app.services.payload_decoding import decode_payload
from app.services.worker_concurrency_v240 import run_analysis
from test_agent_openai import completion, install_http
from test_candidate_configurations import candidate, direct
from test_flat_evidence_v228 import wire
from test_moduagent_worker import primary_output
from test_source_repair_length_recovery_v239 import stage, user_document


RULES = "waf-system-v2.40"
PREVIOUS_RULES = "waf-system-v2.39"


def build(raw, *, parsed=None, event=None, context=32768, output=3072, **options):
    return build_agent_input(
        event or {}, raw, parse_http_payload(raw) if parsed is None else parsed, context, output,
        evidence_selection=True, fixed_rules_version=RULES, **options,
    )


def assert_source_partition(raw, built):
    document = json.loads(built.text)
    catalog = document["evidence_candidates"]
    items = catalog["items"]
    blocks = [item for item in items if item["field"] == "payload"]
    assert "payload" not in document["event"]
    assert catalog["version"] == "evidence-selection-v5"
    assert len(items) <= 999 and len({item["source_id"] for item in items}) == len(items)
    assert len(built.text) <= built.estimated_input_token_budget * 3
    assert all(0 < item["end"] - item["start"] <= 300 for item in blocks)
    cursor = iter(blocks)
    for start, end in built.retained_payload_spans:
        offset = start
        while offset < end:
            item = next(cursor)
            assert offset == item["start"] < item["end"] <= end
            assert item["excerpt"] == raw[offset:item["end"]]
            offset = item["end"]
    assert next(cursor, None) is None
    assert built.submitted_payload_chars == sum(len(item["excerpt"]) for item in blocks)
    return document, blocks


def test_exact_request_components_can_ground_the_generated_source_id():
    raw = ("GET /catalog?q=a%2Fb&q=second HTTP/1.1\r\n"
           "X-Inventory: " + "품목" * 208 + "\r\nRange: bytes=0-6\r\n"
           "Cookie: theme=" + "y" * 245 + "; locale=ko; layout=" + "z" * 80 + "\r\n"
           "\r\n" + "본문 내용 " * 43)
    parsed = parse_http_payload(raw)
    event = {"payload": raw, "event_id": "synthetic-structure", "signature": "SYNTHETIC_MATCH"}
    built = build(raw, parsed=parsed, event=event, decoding=decode_payload(raw))
    document, blocks = assert_source_partition(raw, built)
    assert built.retained_payload_spans == ((0, len(raw)),)
    assert not built.input_truncated
    assert blocks[0]["excerpt"].startswith("GET /catalog")
    assert any(item["excerpt"].startswith("q=a%2Fb") and "q=second" not in item["excerpt"] for item in blocks)
    assert any(item["excerpt"].startswith("q=second") for item in blocks)
    assert any("locale=ko" in item["excerpt"] for item in blocks)
    chosen = next(item for item in blocks if item["excerpt"].strip() == "Range: bytes=0-6")
    first_body = raw.index("본문 내용")
    assert not any(item["start"] < first_body < item["end"] for item in blocks)
    resolver = EvidenceSourceResolver(raw, event, parsed,
        submitted_payload_spans=built.retained_payload_spans, submitted_event=document["event"],
        decoding_hints=document["decoded_payload_hints"])
    response = primary_output().model_dump(mode="json")
    response["evidence"] = [{"source_id": chosen["source_id"], "interpretation_ko": "합성 범위 요청 확인"}]
    selected = EvidenceSelectionOutput.model_validate(response)
    catalog = document["evidence_candidates"]
    result, issues, resolutions = resolve_selection(selected, catalog, resolver)
    assert not issues
    assert result.evidence[0].excerpt == chosen["excerpt"]
    assert resolutions[0]["start"] == raw.index("Range: bytes=0-6")

    altered = deepcopy(catalog)
    next(item for item in altered["items"] if item["source_id"] == chosen["source_id"])["start"] -= 1
    rejected, issues, resolutions = resolve_selection(selected, altered, resolver)
    assert not rejected.evidence and not resolutions
    assert issues == [{"index": 0, "reason": "candidate_source_invalid"}]


@pytest.mark.parametrize("context", [5632, 8192])
def test_long_unicode_and_escaped_text_fit_the_existing_budget(context):
    raw = ("POST /catalog?q=one&q=two HTTP/1.1\r\nX-Long: " + "header" * 230
           + "\r\n\r\n" + '\\"한글\t' * 3700 + "visible-tail")
    built = build(raw, context=context, output=1024)
    document, blocks = assert_source_partition(raw, built)
    assert built.input_truncated
    assert document["input_truncation"]["payload"]
    assert document["capture_context"] == {
        "received_payload_bytes": len(raw.encode()),
        "received_tail_submitted": True,
        "payload_omitted": True,
    }
    assert len(built.retained_payload_spans) >= 2
    assert blocks[0]["start"] == 0
    assert blocks[-1]["excerpt"].endswith("visible-tail")


def test_unrecognized_structure_matches_previous_raw_segmentation():
    raw = 'fixture q=first&q=second header=sample\n' + "한글" * 600
    parsed = parse_http_payload(raw)
    assert parsed["parse_status"] == "failed"
    previous = build_previous({}, raw, parsed, 32768, 3072, evidence_selection=True,
                               fixed_rules_version=PREVIOUS_RULES)
    current = build(raw, parsed=parsed)
    old_doc, old_blocks = assert_source_partition(raw, previous)
    new_doc, new_blocks = assert_source_partition(raw, current)
    assert previous.retained_payload_spans == current.retained_payload_spans
    assert old_blocks == new_blocks
    assert old_doc["input_policy_version"] == "agent-input-v4"
    assert new_doc["input_policy_version"] == "agent-input-v5"


def test_many_short_headers_cannot_displace_previously_fitted_raw_ranges():
    raw = ("POST /catalog HTTP/1.1\r\n" + "X-Note: a\r\n" * 180
           + "\r\n" + "ordinary body " * 2500 + "visible-tail")
    parsed = parse_http_payload(raw)
    previous = build_previous({}, raw, parsed, 8192, 1024, evidence_selection=True,
                               fixed_rules_version=PREVIOUS_RULES)
    current = build(raw, parsed=parsed, context=8192, output=1024)
    old_doc, _ = assert_source_partition(raw, previous)
    new_doc, _ = assert_source_partition(raw, current)
    assert previous.retained_payload_spans[0][1] > raw.index("ordinary body")
    assert previous.retained_payload_spans == current.retained_payload_spans
    assert new_doc["evidence_candidates"] == old_doc["evidence_candidates"]
    assert new_doc["capture_context"] == old_doc["capture_context"]


def test_confirmed_vendor_boundaries_are_never_joined_by_structural_candidates():
    raw = ("POST /catalog?q=a%2Fb&q=second HTTP/1.1/@/Host: example.invalid/@/"
           'Content-Type: application/json/@//@/{"note":"literal /@/ remains"}')
    vendor = "Synthetic Vendor"
    profile = {**DEFAULT_OPTIONS, "name": "Synthetic capture", "waf_vendor": vendor,
               "field_separator": "slash_at_slash"}
    parsed = parse_capture_payload(raw, "http-capture-v2", {**DEFAULT_OPTIONS, "profiles": [profile]}, waf_vendor=vendor)
    layout = confirmed_capture_boundaries(raw, parsed)
    assert layout is not None
    built = build(raw, parsed=parsed, decoding=decode_payload(raw))
    document, blocks = assert_source_partition(raw, built)
    assert built.retained_payload_spans == layout.segments
    assert document["capture_boundary_context"]["excluded_capture_chars"] == sum(end - start for start, end in layout.boundaries)
    assert not document["capture_context"]["payload_omitted"]
    for item in blocks:
        lo, hi = layout.segments[item["capture_segment"] - 1]
        assert lo <= item["start"] < item["end"] <= hi
    assert blocks[-1]["excerpt"] == '{"note":"literal /@/ remains"}'


@pytest.mark.usefixtures("registered_vllm_target")
def test_candidate_worker_keeps_role_calls_and_emits_exact_public_excerpt(client, candidate, event_payload, monkeypatch):
    monkeypatch.setattr(prompts, "TEST_CANDIDATE_RULES", legacy_prompts_v240)
    header = "Range: bytes=0-6"
    raw = ("GET /catalog?q=first&q=second HTTP/1.1\r\nHost: example.invalid\r\n"
           "X-Inventory: " + "품목" * 208 + f"\r\n{header}\r\n\r\n")
    config = {**candidate, "evidence_editor_enabled": False, "evidence_editor_profile_id": None}
    admitted = direct(client, {**event_payload, "payload": raw, "vendor_score": 2}, config)
    assert admitted.status_code == 202, admitted.text
    identifier = admitted.json()["items"][0]["analysis_id"]
    documents, excerpts = [], []

    def respond(request, _count):
        assert stage(request) == "analysis"
        document = user_document(request)
        documents.append(document)
        chosen = next(item for item in document["evidence_candidates"]["items"] if item["excerpt"].strip() == header)
        excerpts.append(chosen["excerpt"])
        value = wire()
        value.update(verdict="false_positive", confidence_score=.61, decision_issue=None,
                     summary_ko="합성 목록 요청에서 정해진 바이트 범위를 지정했습니다.")
        value["threat_analysis"]["severity"] = "NONE"
        value["evidence"] = [{"evidence_id": "e1", "source_id": chosen["source_id"],
                             "interpretation_ko": "목록 자료의 정해진 바이트 구간을 요청하는 범위 헤더입니다.",
                             "supports": "normal_request", "related_evidence_ids": []}]
        return httpx.Response(200, json=completion(json.dumps(value)))

    requests, _ = install_http(monkeypatch, respond)
    app = client.app.state
    with app.session_factory() as db:
        analysis = worker.claim_next(db, "synthetic-v240", 60, purpose="test")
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
        assert raw not in json.dumps(step.metadata_json)
    assert len(requests) == 2
    assert documents[0] == documents[1]
    assert documents[0]["input_policy_version"] == "agent-input-v5"
    assert saved["schema_version"] == "waf-analysis-v3"
    assert saved["policy"]["fixed_rules_version"] == RULES
    assert saved["verifier"]["executed"]
    assert saved["verdict"] == "false_positive"
    assert all(item["excerpt"] == excerpts[0] for item in saved["evidence"])
    public = client.get(f"/api/v1/analyses/{identifier}?result_version=v3")
    assert public.status_code == 200 and public.json()["result"]["schema_version"] == "waf-analysis-v3"
