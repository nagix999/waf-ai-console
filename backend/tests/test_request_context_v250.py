"""Source-linked HTTP context, using synthetic inputs and no provider calls."""
from copy import deepcopy
import json

import pytest

from app.agent import evidence_pipeline_v249, evidence_pipeline_v250, evidence_pipeline_v251
from app.agent import input_builder_v249 as baseline, input_builder_v250 as candidate
from app.agent import legacy_prompts_v249 as previous, legacy_prompts_v250 as rules, prompts
from app.agent.input_builder import ESTIMATED_CHARS_PER_TOKEN, _serialize
from app.services.http_parser_v7 import parse_http_payload
from app.services.parser_engine import (
    BODY_AWARE_HTTP_ENGINE, DEFAULT_OPTIONS, ENVELOPE_HTTP_ENGINE, LEGACY_ENGINE,
    PROTOCOL_ENGINE, SERIALIZED_HTTP_ENGINE, parse_capture_payload,
)
from app.services.request_integrity import INTEGRITY_V3_VERSION
from test_http_parser_v7 import SEPARATORS, fit as fit_previous, request


def fit(raw, context=32768):
    parsed = parse_http_payload(raw)
    original = deepcopy(parsed)
    offset = baseline.verified_offset(raw, parsed)
    fitted = candidate.build_agent_input(
        {"payload": raw, "signature": "separate signal"}, raw, parsed, context, 3072,
        decoding=baseline.decode_request(raw, offset), evidence_selection=True,
        request_integrity=baseline.request_integrity(raw, parsed, offset, version=INTEGRITY_V3_VERSION),
        fixed_rules_version=rules.FIXED_RULES_VERSION,
    )
    assert parsed == original
    doc = json.loads(fitted.text)
    old, prior = fit_previous(raw, context)
    assert len(fitted.text) <= fitted.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN
    assert fitted.retained_payload_spans == old.retained_payload_spans
    assert fitted.submitted_payload_chars == old.submitted_payload_chars
    assert fitted.input_truncated == old.input_truncated
    assert doc["input_policy_version"] == "agent-input-v13"
    for key, value in prior.items():
        if key not in {"input_policy_version", "generic_http_parser_hints"}:
            assert doc[key] == value
    assert len(_serialize(doc.get("http_request", {}))) <= candidate.MAX_MAP_CHARS
    return fitted, doc


def payload_sources(doc):
    return {item["source_id"]: item["excerpt"] for item in doc["evidence_candidates"]["items"]
            if item["field"] == "payload"}


@pytest.mark.parametrize("separator", SEPARATORS)
@pytest.mark.parametrize("prefix", ["", "기록|장비😀|excluded-private%20tag||"])
def test_linked_request_uses_the_final_catalog_only(separator, prefix):
    body = '{"column":"count(*)","group":"west|east"}'
    raw = prefix + request(separator, body)
    fitted, doc = fit(raw)
    assert "excluded-private" not in fitted.text
    assert "generic_http_parser_hints" not in doc
    assert list(doc).index("http_request") < list(doc).index("evidence_candidates") < list(doc).index("event")
    assert fitted.body_evidence_layout["http_request"] == "linked"
    http = doc["http_request"]
    assert (http["method"], http["path"], http["protocol"]) == ("POST", "/orders", "HTTP/1.1")
    sources = payload_sources(doc)
    assert "POST /orders" in "".join(sources[i] for i in http["request_line_source_ids"])
    assert "region=west" in "".join(sources[i] for i in http["query_source_ids"])
    headers = http["header_source_ids"]
    assert set(headers) == {"host", "x-item"}
    assert "example.test" in sources[headers["host"][0]]
    repeated = "".join(sources[i] for i in headers["x-item"])
    assert "one" in repeated and "two" in repeated
    assert http["body"]["format"] == "json" and http["body"]["status"] == "present"
    assert body in "".join(sources[i] for i in http["body"]["source_ids"])
    assert "count(*)" not in str(http) and "example.test" not in str(http)
    assert "separate signal" not in str(http)
    assert fitted.text.count("count(*)") == 1
    if prefix:
        assert fitted.retained_payload_spans[0][0] == len(prefix)
    for item in doc["evidence_candidates"]["items"]:
        if item["field"] == "signature":
            assert item["allowed_supports"] == ["context"]


def test_partial_request_still_links_verified_parts_and_keeps_unclassified_data():
    raw = "POST /search?tag=1&tag=2\r\nHost: example.test\r\nnot-a-header\r\n\r\nquery=abc"
    _, doc = fit(raw)
    http = doc["http_request"]
    assert http["parse_status"] == "partial" and "protocol" not in http
    assert "request_protocol_not_recognized" in http["warnings"]
    assert set(http["header_source_ids"]) == {"host"}
    assert "not-a-header" in "".join(payload_sources(doc).values())
    assert "query=abc" in "".join(payload_sources(doc)[ref] for ref in http["body"]["source_ids"])


def test_device_labels_cannot_change_the_request_map_or_sources():
    http = request("#015#012", '{"operation":"report","metric":"count(*)"}')
    outputs = []
    for prefix in ("", "sample|경고|forbidden-keyword||", "device=qa action=allowed request="):
        fitted, doc = fit(prefix + http)
        assert "forbidden-keyword" not in fitted.text and "action=allowed" not in fitted.text
        outputs.append((doc["http_request"], payload_sources(doc)))
    assert outputs[0] == outputs[1] == outputs[2]


@pytest.mark.parametrize("engine", [
    LEGACY_ENGINE, PROTOCOL_ENGINE, SERIALIZED_HTTP_ENGINE, BODY_AWARE_HTTP_ENGINE, ENVELOPE_HTTP_ENGINE,
])
def test_direct_http_still_uses_the_selected_parser(engine):
    raw = request("\r\n")
    parsed = parse_capture_payload(raw, engine, DEFAULT_OPTIONS)
    fitted = candidate.build_agent_input({"payload": raw}, raw, parsed, 32768, 3072,
        evidence_selection=True, fixed_rules_version=rules.FIXED_RULES_VERSION)
    doc = json.loads(fitted.text)
    http = doc["http_request"]
    assert http["parse_status"] == parsed["parse_status"]
    assert http["method"] == "POST" and http["path"] == "/orders"
    assert http["protocol"] == "HTTP/1.1"
    assert http["body"]["status"] == "present"


@pytest.mark.parametrize("raw", [
    '{"message":"body only"}', "plain capture", "device=qa signature=unavailable",
    "device=qa|GET /a HTTP/1.1\r\nHost: x\r\n\r\nGET /b HTTP/1.1\r\nHost: y\r\n\r\n",
])
def test_no_invented_structure_for_ambiguous_body_only_and_metadata_only(raw):
    fitted, doc = fit(raw)
    assert "http_request" not in doc
    assert fitted.body_evidence_layout["http_request"] == "unavailable"
    if "signature=unavailable" in raw:
        assert not payload_sources(doc) and "unavailable" not in fitted.text
    else:
        assert payload_sources(doc)


@pytest.mark.parametrize(("header", "status"), [
    ("Host: demo.test", "absent"), ("Content-Length: 64", "unrecognized"),
])
def test_empty_and_unreadable_bodies_are_different(header, status):
    _, doc = fit(f"GET /server-info/@/ HTTP/1.1\r\n{header}\r\n\r\n /@/")
    assert doc["http_request"]["path"] == "/server-info/@/"
    assert doc["http_request"]["body"] == {"status": status}


def test_real_value_remains_while_the_collector_suffix_is_outside_the_map():
    fitted, doc = fit(request("\r\n", "setting=/orders/@/ /@/"))
    assert fitted.body_evidence_layout["http_request"] == "linked"
    http = doc["http_request"]
    assert "map_limited" not in http
    assert "".join(payload_sources(doc)[i] for i in http["body"]["source_ids"]) == "setting=/orders/@/"


def test_long_request_does_not_duplicate_header_or_body_or_invent_source_ids():
    raw = ("POST /" + "a" * 240 + "?a=1 HTTP/1.1\r\nCookie: key=" + "b" * 3000 +
           "\r\n\r\n" + "c" * 18000)
    _, doc = fit(raw)
    http = doc["http_request"]
    assert http["map_limited"] and "path" not in http
    assert "a" * 240 not in str(http) and "b" * 20 not in str(http)
    assert len(http["header_source_ids"]["cookie"]) > 1
    refs = http["body"]["source_ids"]
    assert len(refs) == candidate.MAX_FIELD_REFS
    sources = payload_sources(doc)
    assert set(refs) <= sources.keys()
    assert refs[-1] == list(sources)[-1]


@pytest.mark.parametrize("context", [8350, 9000, 12288])
def test_tight_budget_keeps_original_head_and_tail_with_valid_or_no_links(context):
    raw = "device=demo|rest=hidden-tag||" + request("\r\n", "head-" + "b" * 75000 + "-tail /@/")
    fitted, doc = fit(raw, context)
    assert fitted.input_truncated and "hidden-tag" not in fitted.text
    assert "-tail" in fitted.text and "head-" in fitted.text
    if "http_request" in doc:
        http = doc["http_request"]
        assert http["map_limited"]
        assert set(http.get("body", {}).get("source_ids", [])) <= payload_sources(doc).keys()
    else:
        assert fitted.body_evidence_layout["http_request"] == "budget_fallback"


def test_small_map_budget_keeps_warnings_and_never_expands_or_drops_the_catalog():
    doc = {"generic_http_parser_hints": {"warnings": ["header_line_not_recognized"]}}
    original = deepcopy(doc)
    request_map = {"method": "POST", "parse_status": "partial", "request_line_source_ids": ["c1"],
                   "warnings": ["header_line_not_recognized"]}
    assert candidate._fit_map(doc, request_map, 0) == "budget_fallback"
    assert doc == original


def test_mismatched_parser_links_are_not_presented_as_verified_fields():
    raw = request("\r\n")
    fitted, doc = fit(raw)
    parsed = parse_http_payload(raw)
    parsed["headers"]["host"] = ["fake value"]
    parsed["protocol"] = "HTTP/7"
    parsed["uri"] = "/forged"
    parsed["body"] = "wrong"
    http = candidate._request_map(raw, parsed, doc, fitted)
    assert "host" not in http["header_source_ids"] and "protocol" not in http and "path" not in http
    assert http["body"]["status"] == "unrecognized"
    assert http["map_limited"]
    parsed["request_line"] = "GET /other HTTP/1.0"
    assert candidate._request_map(raw, parsed, doc, fitted) is None


def test_candidate_is_pinned_with_unchanged_older_snapshots_and_output_contract():
    assert evidence_pipeline_v251.pipeline_for_rules(rules.FIXED_RULES_VERSION) == evidence_pipeline_v250.pipeline_artifact()
    assert prompts.FIXED_RULES_VERSION == "waf-system-v2.39"
    old = evidence_pipeline_v249.pipeline_artifact()
    assert evidence_pipeline_v250.pipeline_for_rules(previous.FIXED_RULES_VERSION) == old
    current = evidence_pipeline_v250.pipeline_for_rules(rules.FIXED_RULES_VERSION)
    assert current["input_version"] == candidate.INPUT_POLICY_VERSION
    assert current["version"] == "evidence-pipeline-v30"
    assert current["source_catalog_version"] == old["source_catalog_version"]
    assert current["relations_version"] == old["relations_version"]
    assert old["files"].items() < current["files"].items()
    with pytest.raises(ValueError, match="evidence_pipeline_snapshot_invalid"):
        evidence_pipeline_v250.validate_pipeline_snapshot(old, rules.FIXED_RULES_VERSION)


def test_same_request_rules_with_independent_roles_and_unchanged_admin_policy():
    policy = "관리자 예시\n기존 {표기}를 그대로 보존한다."
    primary, verifier = rules.build_role_instructions(policy)
    assert rules.DEFAULT_POLICY_TEXT == previous.DEFAULT_POLICY_TEXT
    assert rules.policy_reserved_tokens is previous.policy_reserved_tokens
    for role in (primary, verifier):
        assert role.startswith(rules.FIXED_INSTRUCTIONS)
        assert role.count(policy) == 1 and role.count(rules.FIXED_INSTRUCTIONS) == 1
        for term in ("http_request", "map_limited", "원문을 따른다", "시그니처와 등록 설명은 context 전용",
                     "count(*)", "allowed_supports", "공격 구문 부재", "true_positive에는 attack_request",
                     "false_positive에는 normal_request", "미관찰만으로", "related_evidence_ids",
                     "request_tail_submitted", "interpretation_conflict", "missing_condition_ko=null",
                     "오탐은 NONE, 보류는 UNKNOWN", "JSON 객체 하나"):
            assert term in role
    assert primary.endswith(rules.PRIMARY_ROLE) and rules.VERIFIER_ROLE not in primary
    assert verifier.endswith(rules.VERIFIER_ROLE) and rules.PRIMARY_ROLE not in verifier
    assert "장비 기록을 요청으로 오인" in verifier and "함께 볼 때" in primary
