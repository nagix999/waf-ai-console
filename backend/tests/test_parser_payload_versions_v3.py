"""Synthetic normalization admission, encrypted history and release boundaries."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import worker_v239
from app.models import AgentRun, AgentStep, Analysis, ParserVersion
from app.result_contracts import validate_new_result
from app.services.parser_management import parse_version_payload
from app.services.parser_rule_versions_v3 import (
    create_rule_bundle_version, read_any_rule_bundle, read_rule_bundle_definition,
)
from app.services.parser_versions import (
    BASELINE_ID, ParserVersionError, apply_parser_snapshot, copy_parser_snapshot,
    create_version, parser_metadata, pin_parser, read_parser_snapshot, version_summary,
)
from test_parser_management import analysis
from test_parser_rule_versions import (
    PRIVATE_MARKER, REQUEST, bundle as http_bundle, create as create_http,
)
from test_result_contract_v3 import result_fixture
from test_candidate_configurations import candidate


def body_bundle(*, identifier="body-rule", revision=1, framing=None, confirmed=True):
    return {
        "schema_version": "vendor-parser-bundle-v2",
        "selection_policy_version": "vendor-rule-selection-v2",
        "rules": [{
            "rule_id": identifier, "rule_version": revision, "waf_vendor": "Fixture-A",
            "format_confirmation": {"scope": confirmed, "framing": confirmed},
            "definition": {
                "schema_version": "parser-rule-proposal-v2",
                "name": "Synthetic body capture", "content_scope": "body_only",
                "match": {"all": [{"kind": "starts_with", "value": '{"message":'}]},
                "extract": {"kind": "raw_payload"},
                "framing": framing or {"kind": "none"},
                "capture": {"line_endings": "actual", "request_line_whitespace": "strict",
                            "skip_leading_blank_lines": False},
                "reason_ko": "가상 입력의 본문 구간만 추출합니다.",
                "limitations_ko": "수집 범위를 확인한 해당 형식에만 사용합니다.",
            },
        }],
    }


def create_payload(client, definition=None, *, parent=None):
    with client.app.state.session_factory() as db:
        row = create_rule_bundle_version(db, client.app.state.crypto,
            definition or body_bundle(), name="Synthetic payload rules", parent_id=parent,
            actor="synthetic-test")
        identifier = row.id
        db.commit()
    return identifier


def holder(client, identifier):
    with client.app.state.session_factory() as db:
        target = SimpleNamespace()
        pin_parser(db, client.app.state.crypto, target, version_id=identifier, selection_origin="candidate")
        return target


def runtime(client, identifier):
    return read_parser_snapshot(client.app.state.crypto, holder(client, identifier))


@pytest.mark.parametrize("raw", [
    '{"message":"keep /@/ in the middle"}',
    '{"message":"keep /@/ at the end"}/@/',
    '{"message":"/@/"}',
])
def test_default_framing_keeps_every_slash_at_slash_and_original_position(client, raw):
    snapshot = runtime(client, create_payload(client))
    parsed = apply_parser_snapshot(raw, snapshot, waf_vendor=" fixture-a ")
    assert parsed["body"] == raw
    assert parsed["method"] is None and parsed["uri"] is None
    assert parsed["raw_source_spans"]["body"] == [[0, len(raw)]]
    assert parsed["capture_selection"]["status"] == "matched"
    assert parsed["parse_status"] != "failed"


def test_only_explicit_confirmed_terminal_marker_is_excluded(client):
    raw = '{"message":"literal /@/ remains"}/@/'
    snapshot = runtime(client, create_payload(client,
        body_bundle(framing={"kind": "terminal_marker", "value": "/@/"})))
    parsed = apply_parser_snapshot(raw, snapshot, waf_vendor="Fixture-A")
    assert parsed["body"] == '{"message":"literal /@/ remains"}'
    start, end = parsed["raw_source_spans"]["body"][0]
    assert raw[start:end] == parsed["body"]
    assert end == len(raw) - 3


@pytest.mark.parametrize("framing", [{"kind": "none"}, {"kind": "terminal_marker", "value": "/@/"}])
def test_unconfirmed_body_or_framing_cannot_be_saved_as_runtime_candidate(client, framing):
    with pytest.raises(ParserVersionError, match="parser_format_confirmation_required"):
        create_payload(client, body_bundle(framing=framing, confirmed=False))


def test_new_bundle_and_snapshot_never_serialize_decrypted_rules(client):
    identifier = create_payload(client)
    target = holder(client, identifier)
    with client.app.state.session_factory() as db:
        row = db.get(ParserVersion, identifier)
        assert "가상 입력" not in json.dumps(row.options_json, ensure_ascii=False)
        assert "definition_ciphertext" not in version_summary(row)["options"]
        assert read_rule_bundle_definition(row, client.app.state.crypto)["rules"][0]["definition"]["content_scope"] == "body_only"
    bound = read_parser_snapshot(client.app.state.crypto, target)
    assert '{"message":' not in json.dumps(bound)
    with pytest.raises(ParserVersionError, match="parser_rule_decryption_required"):
        apply_parser_snapshot('{"message":"fixture"}', dict(bound), waf_vendor="Fixture-A")
    copied = SimpleNamespace()
    copy_parser_snapshot(target, copied)
    assert copied.parser_snapshot_json == target.parser_snapshot_json


def test_old_http_rules_and_history_survive_new_normalization_bundle(client):
    old_id = create_http(client)
    old_snapshot = deepcopy(holder(client, old_id).parser_snapshot_json)
    new_id = create_payload(client, parent=old_id)
    bound = runtime(client, new_id)
    marked = PRIVATE_MARKER + "\n" + REQUEST + "\nEND-SYNTHETIC"
    parsed = apply_parser_snapshot(marked, bound, waf_vendor="Fixture-A")
    original = apply_parser_snapshot(marked, runtime(client, old_id), waf_vendor="Fixture-A")
    assert parsed["method"] == "GET" and parsed["uri"] == "/health"
    for field in ("request_line", "method", "uri", "query", "headers", "body", "raw_source_spans"):
        assert parsed[field] == original[field]
    with client.app.state.session_factory() as db:
        new_rules = read_any_rule_bundle(db.get(ParserVersion, new_id), client.app.state.crypto)
        old_rules = read_any_rule_bundle(db.get(ParserVersion, old_id), client.app.state.crypto)
        assert len(new_rules["rules"]) == 2
        preserved = next(rule for rule in new_rules["rules"] if rule["rule_id"] == "fixture-rule-a")
        assert preserved["definition"] == old_rules["rules"][0]["definition"]
    assert holder(client, old_id).parser_snapshot_json == old_snapshot


def test_same_rule_revision_and_vendor_cannot_be_silently_overwritten(client):
    first = create_payload(client)
    changed = body_bundle()
    changed["rules"][0]["definition"]["name"] = "Changed without revision"
    with pytest.raises(ParserVersionError, match="parser_rule_revision_conflict"):
        create_payload(client, changed, parent=first)
    updated = create_payload(client, body_bundle(revision=2), parent=first)
    with client.app.state.session_factory() as db:
        assert len(read_any_rule_bundle(db.get(ParserVersion, updated), client.app.state.crypto)["rules"]) == 1
    wrong_vendor = body_bundle(revision=3)
    wrong_vendor["rules"][0]["waf_vendor"] = "Fixture-B"
    with pytest.raises(ParserVersionError, match="parser_rule_revision_conflict"):
        create_payload(client, wrong_vendor, parent=updated)


@pytest.mark.parametrize("field", ["definition_ciphertext", "definition_hash", "engine_artifact_hash"])
def test_corrupt_new_snapshot_is_rejected_before_parsing(client, field):
    target = holder(client, create_payload(client))
    value = deepcopy(target.parser_snapshot_json)
    value["options"][field] = "A" * 100 if field == "definition_ciphertext" else "0" * 64
    target.parser_snapshot_json = value
    with pytest.raises(ParserVersionError):
        read_parser_snapshot(client.app.state.crypto, target)


def test_public_v3_shape_still_has_only_safe_parser_identity_fields(client):
    result = result_fixture()
    result["agent"]["parser"] = parser_metadata(runtime(client, create_payload(client)))
    exposed = validate_new_result(result)["agent"]["parser"]
    assert set(exposed) == {"version_id", "engine_version", "content_hash"}
    assert exposed["engine_version"] == "vendor-payload-v3"


def test_previous_capture_v2_is_retained_as_fallback_without_flattening_rules(client):
    with client.app.state.session_factory() as db:
        row = create_version(db, client.app.state.crypto, name="Existing capture separator",
            engine_version="http-capture-v2", options={
                "line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False})
        parent = row.id
        db.commit()
    snapshot = runtime(client, create_payload(client, parent=parent))
    parsed = apply_parser_snapshot(REQUEST, snapshot, waf_vendor="UnknownVendor")
    assert parsed["method"] == "GET"
    assert parsed["capture_selection"]["fallback_engine"] == "http-capture-v2"


def test_existing_comparison_supports_new_engine_without_rewriting_source(client):
    from test_parser_management import login
    login(client)
    raw = '{"message":"unaltered /@/ literal"}'
    source = analysis(client, raw, vendor="Fixture-A")
    identifier = create_payload(client)
    response = client.post("/api/v1/admin/parsers/comparisons", json={
        "analysis_ids": [source], "baseline_version_id": BASELINE_ID, "candidate_version_id": identifier})
    assert response.status_code == 201, response.text
    compared = response.json()["result"]["items"][0]["candidate"]
    assert compared["body"] == raw and compared["capture_selection"]["status"] == "matched"
    with client.app.state.session_factory() as db:
        assert client.app.state.crypto.decrypt_text(db.get(Analysis, source).payload_ciphertext) == raw


@pytest.mark.usefixtures("registered_vllm_target")
def test_actual_agent_parser_stage_uses_new_pinned_body_rule_without_model_call(
    client, event_payload, service_headers, monkeypatch,
):
    from test_parser_rule_runtime_integration import enqueue, _parse_stage
    raw = '{"message":"literal /@/ remains unchanged"}'
    identifier = create_payload(client)
    analysis_id, _ = enqueue(client, {**event_payload, "waf_vendor": "Fixture-A"}, service_headers, raw=raw)
    with client.app.state.session_factory() as db:
        row = db.get(Analysis, analysis_id)
        row.parser_version_id = row.parser_snapshot_json = None
        pin_parser(db, client.app.state.crypto, row, version_id=identifier, selection_origin="candidate")
        db.commit()
        _parse_stage(client, (db, row), monkeypatch)
        step = db.scalar(select(AgentStep).join(AgentRun).where(
            AgentRun.analysis_id == analysis_id, AgentStep.step_type == "parser"))
        parsed = json.loads(client.app.state.crypto.decrypt_text(step.output_ciphertext))
        assert step.status == "completed"
        assert parsed["body"] == raw and parsed["method"] is None
        assert parsed["normalization"]["content_scope"] == "body_only"
        assert parsed["capture_selection"]["rule_id"] == "body-rule"
        assert client.app.state.crypto.decrypt_text(row.payload_ciphertext) == raw
        assert "message" not in json.dumps(step.metadata_json)


@pytest.mark.usefixtures("legacy_evidence_editor_admissions", "registered_vllm_target")
def test_legacy_comparison_review_cannot_bypass_new_engine_workbench_gate(client, event_payload, candidate):
    from test_production_promotion import BASE, qualified
    from test_parser_lifecycle import review_record
    identifier = create_payload(client)
    run = qualified(client, event_payload, {**candidate, "parser_version_id": identifier})
    before = client.get(BASE).json()
    review_record(client, identifier, reviewed=True, valid=True)
    response = client.get(f"{BASE}/preflight/{run['id']}")
    assert response.status_code == 200, response.text
    gate = next(check for check in response.json()["checks"] if check["code"] == "parser_structure_reviewed")
    assert gate["passed"] is False
    promoted = client.post(BASE + "/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": before["configuration_hash"], "acknowledge_schema_change": True})
    assert promoted.status_code == 409
    assert client.get(BASE).json()["configuration_hash"] == before["configuration_hash"]


@pytest.mark.parametrize("code", [
    "parser_framing_capture_unsupported", "parser_separator_structure_unconfirmed",
    "parser_terminal_marker_missing",
])
def test_new_framing_feedback_keeps_specific_fixed_codes(code):
    from app.parser_rule_schemas_v2 import RuleProposalV2
    from app.services.parser_rule_engine import ParserRuleError
    from app.services.parser_workbench_diagnostics import output_error
    proposal = body_bundle()["rules"][0]["definition"]
    failure = output_error(ParserRuleError(code), "rule_validation", RuleProposalV2, proposal)
    assert failure.code == code
    assert failure.issues == [{"field": "framing", "type": code}]
    assert failure.previous_rule == proposal
