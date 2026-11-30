"""Synthetic capture-layout snapshots, history and promotion boundaries."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import AgentRun, AgentStep, Analysis, ParserVersion
from app.result_contracts import ParserMetadata
from app.services.parser_rule_versions_v4 import create_rule_bundle_version, read_any_rule_bundle
from app.services.parser_versions import (
    BASELINE_ID, ParserVersionError, apply_parser_snapshot, copy_parser_snapshot,
    pin_parser, read_parser_snapshot, version_summary,
)
from test_parser_payload_versions_v3 import body_bundle, create_payload
from test_parser_management import analysis, login
from test_candidate_configurations import candidate


def layout_bundle(*, separator="#015#012", terminal="/@/", confirmed=True, revision=1):
    return {"schema_version": "vendor-parser-bundle-v3", "selection_policy_version": "vendor-rule-selection-v3",
        "rules": [{"rule_id": "capture-layout", "rule_version": revision, "waf_vendor": "Fixture-A",
            "format_confirmation": {"scope": True, "framing": confirmed}, "definition": {
                "schema_version": "parser-rule-proposal-v3", "name": "Synthetic collection layout",
                "content_scope": "http_request", "match": {"all": [{"kind": "json_string_exists", "json_pointer": "/request"}]},
                "extract": {"kind": "json_string", "json_pointer": "/request"},
                "framing": {"kind": "capture_layout", "line_separator": separator, "terminal_marker": terminal},
                "capture": {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
                "reason_ko": "장비가 저장한 구분 표기와 끝 표시를 구분합니다.",
                "limitations_ko": "수집한 구간만 읽으며 본문 수집의 완전성을 보장하지 않습니다.",
            }}]}


def raw_capture(*, separator="#015#012", body="", terminal="/@/"):
    request = separator.join(["POST /synthetic?x=1 HTTP/1.1", "Host: example.invalid", "", body])
    return json.dumps({"request": request + terminal}, ensure_ascii=False)


def create_layout(client, definition=None, *, parent=None):
    with client.app.state.session_factory() as db:
        version = create_rule_bundle_version(db, client.app.state.crypto, definition or layout_bundle(),
            name="Synthetic capture layout", parent_id=parent)
        identifier = version.id
        db.commit()
        return identifier


def snapshot(client, identifier):
    with client.app.state.session_factory() as db:
        target = SimpleNamespace()
        pin_parser(db, client.app.state.crypto, target, version_id=identifier, selection_origin="candidate")
        return target, read_parser_snapshot(client.app.state.crypto, target)


@pytest.mark.parametrize("separator", ["#015#012", "/@/", "<BREAK>"])
def test_layout_snapshot_parses_empty_capture_body_and_preserves_raw(client, separator):
    identifier = create_layout(client, layout_bundle(separator=separator))
    raw = raw_capture(separator=separator)
    source = analysis(client, raw, vendor="Fixture-A")
    target, bound = snapshot(client, identifier)
    parsed = apply_parser_snapshot(raw, bound, waf_vendor="Fixture-A")
    assert parsed["method"] == "POST" and parsed["uri"] == "/synthetic"
    assert parsed["headers"] == {"host": ["example.invalid"]}
    assert parsed["body"] == "" and parsed["normalization"]["field_states"]["body"] == "absent"
    assert parsed["capture_selection"]["status"] == "matched"
    assert parsed["normalization"]["framing"]["excluded_spans"]
    with client.app.state.session_factory() as db:
        assert client.app.state.crypto.decrypt_text(db.get(Analysis, source).payload_ciphertext) == raw
        row = db.get(ParserVersion, identifier)
        public = version_summary(row)
        assert row.engine_version == "vendor-payload-v4"
        assert "definition_ciphertext" not in public["options"]
        assert "/request" not in json.dumps(row.options_json)
    copied = SimpleNamespace()
    copy_parser_snapshot(target, copied)
    assert copied.parser_snapshot_json == target.parser_snapshot_json
    assert "/request" not in json.dumps(bound)
    with pytest.raises(ParserVersionError, match="parser_rule_decryption_required"):
        apply_parser_snapshot(raw, dict(bound), waf_vendor="Fixture-A")


def test_v4_addition_keeps_v3_snapshot_and_body_rules_unchanged(client):
    old_id = create_payload(client, body_bundle())
    old_target, old_bound = snapshot(client, old_id)
    old_snapshot = deepcopy(old_target.parser_snapshot_json)
    raw = '{"message":"unchanged /@/ raw body"}'
    old_result = apply_parser_snapshot(raw, old_bound, waf_vendor="Fixture-A")
    new_id = create_layout(client, parent=old_id)
    _, new_bound = snapshot(client, new_id)
    new_result = apply_parser_snapshot(raw, new_bound, waf_vendor="Fixture-A")
    for field in ("body", "method", "uri", "raw_source_spans", "normalization", "warnings"):
        assert new_result[field] == old_result[field]
    _, reread = snapshot(client, old_id)
    assert apply_parser_snapshot(raw, reread, waf_vendor="Fixture-A") == old_result
    assert snapshot(client, old_id)[0].parser_snapshot_json == old_snapshot
    with client.app.state.session_factory() as db:
        old_rules = read_any_rule_bundle(db.get(ParserVersion, old_id), client.app.state.crypto)
        new_rules = read_any_rule_bundle(db.get(ParserVersion, new_id), client.app.state.crypto)
        assert old_rules["rules"][0] in new_rules["rules"]


def test_unconfirmed_capture_layout_cannot_be_saved_or_activated(client):
    with pytest.raises(ParserVersionError, match="parser_format_confirmation_required"):
        create_layout(client, layout_bundle(confirmed=False))
    login(client)
    identifier = create_layout(client)
    response = client.post(f"/api/v1/admin/parsers/{identifier}/activate")
    assert response.status_code == 409 and response.json()["detail"] == "production_promotion_required"
    assert client.get("/api/v1/admin/parsers").json()["active_version_id"] == BASELINE_ID


def test_new_parser_metadata_keeps_public_v3_identifiers_only(client):
    target, _ = snapshot(client, create_layout(client))
    frozen = target.parser_snapshot_json
    metadata = ParserMetadata.model_validate({key: frozen[key] for key in (
        "version_id", "engine_version", "content_hash", "options")})
    public = metadata.model_dump(mode="json")
    assert set(public) == {"version_id", "engine_version", "content_hash"}
    assert public["engine_version"] == "vendor-payload-v4"


@pytest.mark.parametrize("field", ["definition_ciphertext", "definition_hash", "engine_artifact_hash"])
def test_tampered_layout_snapshot_is_not_silently_replaced(client, field):
    target, _ = snapshot(client, create_layout(client))
    corrupted = deepcopy(target.parser_snapshot_json)
    corrupted["options"][field] = "0" * len(corrupted["options"][field])
    with pytest.raises(ParserVersionError):
        read_parser_snapshot(client.app.state.crypto,
            SimpleNamespace(parser_version_id=target.parser_version_id, parser_snapshot_json=corrupted))


@pytest.mark.usefixtures("registered_vllm_target")
def test_worker_parser_stage_executes_v4_without_an_extra_model_call(client, event_payload, service_headers, monkeypatch):
    from test_parser_rule_runtime_integration import enqueue, _parse_stage
    raw = raw_capture()
    identifier = create_layout(client)
    analysis_id, _ = enqueue(client, {**event_payload, "waf_vendor": "Fixture-A"}, service_headers, raw=raw)
    with client.app.state.session_factory() as db:
        row = db.get(Analysis, analysis_id)
        row.parser_version_id = row.parser_snapshot_json = None
        pin_parser(db, client.app.state.crypto, row, version_id=identifier, selection_origin="candidate")
        db.commit()
        _parse_stage(client, (db, row), monkeypatch)
        step = db.scalar(select(AgentStep).join(AgentRun).where(
            AgentRun.analysis_id == analysis_id, AgentStep.step_type == "parser"))
        output = json.loads(client.app.state.crypto.decrypt_text(step.output_ciphertext))
        assert step.status == "completed" and output["body"] == ""
        assert output["normalization"]["framing"]["kind"] == "capture_layout"
        assert client.app.state.crypto.decrypt_text(row.payload_ciphertext) == raw
        assert "example.invalid" not in json.dumps(step.metadata_json)


@pytest.mark.usefixtures("legacy_evidence_editor_admissions", "registered_vllm_target")
def test_legacy_comparison_cannot_bypass_v4_workbench_promotion_gate(client, event_payload, candidate):
    from test_production_promotion import BASE, qualified
    from test_parser_lifecycle import review_record
    identifier = create_layout(client)
    run = qualified(client, event_payload, {**candidate, "parser_version_id": identifier})
    before = client.get(BASE).json()
    review_record(client, identifier, reviewed=True, valid=True)
    preflight = client.get(f"{BASE}/preflight/{run['id']}")
    assert preflight.status_code == 200, preflight.text
    gate = next(check for check in preflight.json()["checks"] if check["code"] == "parser_structure_reviewed")
    assert gate["passed"] is False
    response = client.post(BASE + "/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": before["configuration_hash"], "acknowledge_schema_change": True})
    assert response.status_code == 409
    assert client.get(BASE).json()["configuration_hash"] == before["configuration_hash"]
