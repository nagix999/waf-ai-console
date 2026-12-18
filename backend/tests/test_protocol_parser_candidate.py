"""Opt-in protocol reading through parser management and candidate evaluation."""

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import Analysis, ParserVersion
from app.result_contracts import validate_new_result
from app.services import parser_rule_versions_v4, parser_rule_versions_v5
from app.services.parser_engine import BODY_AWARE_HTTP_ENGINE, ENVELOPE_HTTP_ENGINE, PROTOCOL_ENGINE, SERIALIZED_HTTP_ENGINE
from app.services.parser_management import parse_version_payload
from app.services.parser_rule_versions_v5 import RULE_ENGINE_VERSION
from app.services.parser_versions import (
    BASELINE_ID,
    activate_parser_version,
    apply_parser_snapshot,
    engine_artifact_hash,
    get_version,
    parser_metadata,
    pin_parser,
    read_parser_snapshot,
)
from app.services.parser_workbench import workbench_parser_review_ready
from test_candidate_configurations import candidate, direct
from test_parser_management import PREFIX, login
from test_parser_rule_engine_v4 import bundle as vendor_bundle, rule as vendor_rule
from test_parser_workbench import PREFIX as WORKBENCH_PREFIX, sources
from test_parser_workbench_v2 import groups, preview, v2_rule
from test_production_promotion import BASE, qualified
from test_result_contract_v3 import result_fixture


RAW = r"POST /orders?item=1 HTTP/1.1#015#012Host: example.test#015#012#015#012quantity=2"


def save_protocol_candidate(client, engine=PROTOCOL_ENGINE):
    response = client.post(PREFIX, json={"name": "HTTP version candidate",
        "engine_version": engine, "parent_id": BASELINE_ID})
    assert response.status_code == 201, response.text
    return response.json()


def test_bundled_parser_catalog_requires_admin_and_reuses_preexisting_versions(client):
    endpoint = f"{PREFIX}/bundled-candidates"
    assert client.post(endpoint).status_code == 401
    login(client)
    older = save_protocol_candidate(client, BODY_AWARE_HTTP_ENGINE)
    before = client.get(PREFIX).json()
    first = client.post(endpoint)
    assert first.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "no-store"
    prepared = first.json()
    versions = {row["engine_version"]: row for row in prepared["bundled_versions"]}
    assert set(versions) == {PROTOCOL_ENGINE, SERIALIZED_HTTP_ENGINE, BODY_AWARE_HTTP_ENGINE, ENVELOPE_HTTP_ENGINE}
    assert versions[BODY_AWARE_HTTP_ENGINE]["id"] == older["id"]
    assert set(row["id"] for row in prepared["bundled_versions"]) <= set(row["id"] for row in prepared["items"])
    assert prepared["active_version_id"] == before["active_version_id"] == BASELINE_ID
    assert prepared["revision"] == before["revision"]
    assert prepared["total"] == before["total"] + 3
    second = client.post(endpoint).json()
    assert second["total"] == prepared["total"]
    assert [(row["id"], row["content_hash"]) for row in second["bundled_versions"]] == [
        (row["id"], row["content_hash"]) for row in prepared["bundled_versions"]]
    assert client.post(f"{PREFIX}/{older['id']}/activate").json()["detail"] == "production_promotion_required"
    with client.app.state.session_factory() as db:
        assert db.scalars(select(ParserVersion.id).where(ParserVersion.engine_version == BODY_AWARE_HTTP_ENGINE)).all() == [older["id"]]


@pytest.mark.usefixtures("registered_vllm_target", "legacy_evidence_editor_admissions")
@pytest.mark.parametrize("engine", [BODY_AWARE_HTTP_ENGINE, ENVELOPE_HTTP_ENGINE])
def test_fresh_bundled_http_can_be_submitted_as_a_test_candidate(client, candidate, event_payload, engine):
    prepared = client.post(f"{PREFIX}/bundled-candidates").json()
    version = next(row for row in prepared["items"] if row["engine_version"] == engine)
    response = direct(client, {**event_payload, "vendor_score": 2, "payload": RAW},
                      {**candidate, "parser_version_id": version["id"]})
    assert response.status_code == 202, response.text
    run = response.json()
    assert run["accepted"] == 1
    assert run["configuration_snapshot"]["parser"]["version_id"] == version["id"]
    with client.app.state.session_factory() as db:
        saved = db.get(Analysis, run["items"][0]["analysis_id"])
        snapshot = read_parser_snapshot(client.app.state.crypto, saved)
        assert snapshot["engine_version"] == engine
        assert snapshot["content_hash"] == version["content_hash"]
    assert client.get(PREFIX).json()["active_version_id"] == BASELINE_ID


@pytest.mark.usefixtures("registered_vllm_target", "legacy_evidence_editor_admissions")
@pytest.mark.parametrize(("engine", "status", "headers", "body"), [
    (PROTOCOL_ENGINE, "partial", {}, ""),
    (SERIALIZED_HTTP_ENGINE, "success", {"host": ["example.test"]}, "quantity=2"),
    (BODY_AWARE_HTTP_ENGINE, "success", {"host": ["example.test"]}, "quantity=2"),
    (ENVELOPE_HTTP_ENGINE, "success", {"host": ["example.test"]}, "quantity=2"),
])
def test_protocol_candidate_runs_pinned_and_requires_both_reviews(client, event_payload, candidate, engine, status, headers, body):
    created = save_protocol_candidate(client, engine)
    versions = client.get(PREFIX).json()
    assert engine in versions["engines"]
    assert versions["active_version_id"] == BASELINE_ID
    assert client.post(f"{PREFIX}/{created['id']}/activate").json()["detail"] == "production_promotion_required"

    run = qualified(client, {**event_payload, "payload": RAW},
                    {**candidate, "parser_version_id": created["id"]})
    identifier = run["items"][0]["analysis_id"]
    with client.app.state.session_factory() as db:
        snapshot = read_parser_snapshot(client.app.state.crypto, db.get(Analysis, identifier))
    assert snapshot["engine_version"] == engine
    assert snapshot["content_hash"] == created["content_hash"]
    parsed = apply_parser_snapshot(RAW, snapshot)
    assert parsed["protocol"] == "HTTP/1.1"
    start, end = parsed["raw_source_spans"]["protocol"][0]
    assert RAW[start:end] == "HTTP/1.1"
    document = result_fixture()
    document["agent"]["parser"] = parser_metadata(snapshot)
    assert validate_new_result(document)["agent"]["parser"] == {
        "version_id": created["id"], "engine_version": engine,
        "content_hash": created["content_hash"],
    }

    comparison = client.post(f"{PREFIX}/comparisons", json={"baseline_version_id": BASELINE_ID,
        "candidate_version_id": created["id"], "analysis_ids": [identifier]})
    assert comparison.status_code == 201, comparison.text
    job = comparison.json()
    item = job["result"]["items"][0]
    assert item["raw_payload"] == RAW
    assert item["baseline"]["protocol"] is None
    assert item["candidate"]["protocol"] == "HTTP/1.1"
    assert item["baseline"]["parse_status"] == "partial" and item["candidate"]["parse_status"] == status
    assert item["baseline"]["headers"] == {} and item["candidate"]["headers"] == headers
    assert item["baseline"]["body"] == "" and item["candidate"]["body"] == body

    preflight = f"{BASE}/preflight/{run['id']}"
    assert client.get(preflight).json()["eligible"] is False
    reviewed = client.post(f"{PREFIX}/jobs/{job['id']}/review", json={"confirmed": True})
    assert reviewed.status_code == 200, reviewed.text
    assert client.get(preflight).json()["eligible"] is True
    assert client.get(PREFIX).json()["active_version_id"] == BASELINE_ID
    prior = SimpleNamespace()
    with client.app.state.session_factory() as db:
        pin_parser(db, client.app.state.crypto, prior)
    active = client.get(BASE).json()
    promoted = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": active["configuration_hash"], "acknowledge_schema_change": True})
    assert promoted.status_code == 200, promoted.text
    assert client.get(PREFIX).json()["active_version_id"] == created["id"]
    assert read_parser_snapshot(client.app.state.crypto, prior)["version_id"] == BASELINE_ID
    assert apply_parser_snapshot(RAW, read_parser_snapshot(client.app.state.crypto, prior))["protocol"] is None
    if engine == ENVELOPE_HTTP_ENGINE:
        # One approved configuration handles both kinds of subsequent requests.
        with client.app.state.session_factory() as db:
            for raw in (RAW, "opaque|gateway||" + RAW):
                selected = pin_parser(db, client.app.state.crypto, SimpleNamespace())
                assert selected["version_id"] == created["id"]
                assert selected["engine_version"] == "generic-http-v7"
                assert apply_parser_snapshot(raw, selected)["request_line"] == "POST /orders?item=1 HTTP/1.1"


def test_legacy_workbench_cannot_use_new_fallback(client):
    login(client)
    created = save_protocol_candidate(client)
    selection = {"source": {"analysis_ids": sources(client)}, "workbench_version": 1}
    response = client.post(f"{WORKBENCH_PREFIX}/sessions", json={**selection, "baseline_version_id": created["id"]})
    assert response.status_code == 422
    assert response.json()["detail"] == "parser_workbench_baseline_engine_unsupported"

    # Simulate a later approved Production selection within this test DB.
    with client.app.state.session_factory() as db:
        activate_parser_version(db, created["id"])
        db.commit()
    catalog = client.get(f"{WORKBENCH_PREFIX}/catalog").json()
    assert catalog["active_version_id"] == created["id"]
    baselines = {entry["id"] for entry in catalog["parser_versions"]}
    assert created["id"] in baselines
    assert BASELINE_ID in baselines
    assert client.post(f"{WORKBENCH_PREFIX}/sessions", json=selection).json()["detail"] == "parser_workbench_baseline_engine_unsupported"
    response = client.post(f"{WORKBENCH_PREFIX}/sessions", json={**selection, "baseline_version_id": BASELINE_ID})
    assert response.status_code == 201, response.text


def test_new_workbench_saves_the_same_protocol_fallback_it_validated(client):
    login(client)
    created = save_protocol_candidate(client)
    version_id = created["id"]
    catalog = client.get(f"{WORKBENCH_PREFIX}/catalog").json()
    assert catalog["active_version_id"] == BASELINE_ID
    assert any(item["id"] == version_id for item in catalog["parser_versions"])
    ids = sources(client, paths=("/alpha", "/beta", "/gamma", "/delta", "/epsilon"))
    with client.app.state.session_factory() as db:
        db.get(Analysis, ids[-1]).payload_ciphertext = client.app.state.crypto.encrypt_text(RAW)
        db.commit()
    response = client.post(f"{WORKBENCH_PREFIX}/sessions", json={"source": {"analysis_ids": ids},
        "workbench_version": 2, "baseline_version_id": version_id})
    assert response.status_code == 201, response.text
    session = response.json()
    assert session["baseline_version_id"] == version_id
    authoring = [item for item in session["cases"] if item["role"] == "authoring"]
    assert all("raw_payload" not in item for item in session["cases"] if item["role"] == "holdout")
    session = groups(client, session, rule=v2_rule(), unclassified=[item["case_id"] for item in authoring if item["raw_payload"] == RAW])
    path = f"{WORKBENCH_PREFIX}/sessions/{session['id']}"
    session = preview(client, session)
    assert session["preview"]["authoring_only"] is True

    response = client.post(path + "/selection", json={"expected_revision": session["revision"], "selected_group_ids": ["format1"]})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(path + "/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["rules_locked"] and not session["validation_summary"]["ready"]
    serialized = next(item for item in session["cases"] if item["raw_payload"] == RAW)
    assert serialized["baseline"]["protocol"] == serialized["candidate"]["protocol"] == "HTTP/1.1"
    assert serialized["candidate"]["capture_selection"]["fallback_engine"] == PROTOCOL_ENGINE
    assert serialized["candidate"]["raw_source_spans"] == serialized["baseline"]["raw_source_spans"]
    expected = []
    for case in session["cases"]:
        if case["raw_payload"] == RAW:
            continue
        uri = json.loads(case["raw_payload"])["request"].split(" ")[1].split("?")[0]
        expected.append({"case_id": case["case_id"], "fields": {"method": {"state": "present", "value": "GET"},
            "uri": {"state": "present", "value": uri}}})
    response = client.put(path + "/expectations", json={"expected_revision": session["revision"], "items": expected})
    assert response.status_code == 200, response.text
    response = client.post(path + "/validate", json={"expected_revision": response.json()["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["validation_summary"]["ready"], session["validation_summary"]
    response = client.post(path + "/save-candidate", json={"expected_revision": session["revision"], "name": "Vendor with HTTP v4 fallback"})
    assert response.status_code == 201, response.text
    candidate_id = response.json()["candidate_version_id"]
    with client.app.state.session_factory() as db:
        version = get_version(db, candidate_id)
        assert version.engine_version == RULE_ENGINE_VERSION
        assert version.parent_id == version_id
        actual = parse_version_payload(RAW, version, client.app.state.crypto, waf_vendor="SyntheticVendor")
        assert json.loads(json.dumps(actual)) == serialized["candidate"]
        assert workbench_parser_review_ready(db, candidate_id, version_id)
        assert not workbench_parser_review_ready(db, candidate_id, BASELINE_ID)
    assert any(rule["version_id"] == candidate_id for rule in client.get(f"{WORKBENCH_PREFIX}/catalog").json()["rules"])
    assert client.get(PREFIX).json()["active_version_id"] == BASELINE_ID

    response = client.post(f"{WORKBENCH_PREFIX}/sessions", json={"source": {"analysis_ids": ids},
        "workbench_version": 2, "baseline_version_id": candidate_id})
    assert response.status_code == 201, response.text
    assert response.json()["baseline_rules"][0]["rule_id"] == session["groups"][0]["rule_id"]


@pytest.mark.parametrize("runtime", [parser_rule_versions_v4, parser_rule_versions_v5], ids=["vendor-v4", "vendor-v5"])
def test_production_snapshot_uses_its_pinned_fallback_on_unsuitable_vendor_rules(client, runtime):
    login(client)
    baseline_id = save_protocol_candidate(client)["id"] if runtime is parser_rule_versions_v5 else BASELINE_ID
    crypto = client.app.state.crypto
    no_framing = {"kind": "none"}
    matching_conflict = {"all": [{"kind": "starts_with", "value": "GET /conflict "}]}
    rules = vendor_bundle(
        vendor_rule("qualified-layout", scope="http_partial", terminal=None, match=matching_conflict),
        vendor_rule("qualified-plain", scope="http_partial", framing=no_framing, match=matching_conflict),
        vendor_rule("requires-http-request", framing=no_framing,
            match={"all": [{"kind": "starts_with", "value": "GET /unqualified "}]}),
    )
    with client.app.state.session_factory() as db:
        baseline = get_version(db, baseline_id)
        candidate = runtime.create_rule_bundle_version(db, crypto, rules, name="Synthetic vendor format", parent_id=baseline_id)
        target = SimpleNamespace()
        # Isolate runtime selection and snapshot pinning from promotion admission.
        activate_parser_version(db, candidate.id)
        pin_parser(db, crypto, target)
        activate_parser_version(db, BASELINE_ID)
        snapshot = read_parser_snapshot(crypto, target)
        assert snapshot["version_id"] == candidate.id and snapshot["selection_origin"] == "production"
        for path, vendor, reason in (
            ("wrong-vendor", "AnotherVendor", "parser_vendor_unmatched"),
            ("unlisted", "SyntheticVendor", "parser_no_qualified_rule"),
            ("unqualified", "SyntheticVendor", "parser_no_qualified_rule"),
            ("conflict", "SyntheticVendor", "parser_rule_ambiguous"),
        ):
            raw = f"GET /{path} HTTP/1.1#015#012Host: example.test"
            parsed = apply_parser_snapshot(raw, snapshot, waf_vendor=vendor)
            selection = parsed.pop("capture_selection")
            assert selection["status"] == "generic_fallback" and selection["reason_code"] == reason
            assert selection["fallback_engine"] == baseline.engine_version
            assert parsed == parse_version_payload(raw, baseline, crypto, waf_vendor=vendor)
            if path == "unqualified":
                rejected = next(item for item in selection["candidates"] if item["rule_id"] == "requires-http-request")
                assert rejected["reason_code"] == "parser_request_not_qualified"


@pytest.mark.parametrize("engine", [PROTOCOL_ENGINE, SERIALIZED_HTTP_ENGINE, BODY_AWARE_HTTP_ENGINE, ENVELOPE_HTTP_ENGINE])
def test_protocol_candidate_uses_only_fixed_options(client, engine):
    login(client)
    response = client.post(PREFIX, json={"name": "Unexpected capture options",
        "engine_version": engine, "options": {"line_endings": "escaped_crlf"}})
    assert response.status_code == 422
    assert response.json()["detail"] == "parser_definition_invalid"


def test_http_v5_keeps_its_saved_artifact_identity():
    assert engine_artifact_hash(SERIALIZED_HTTP_ENGINE) == "1a9cf81b9668c9220734fe526faca370ceb2d128b6356085565fe519510cafd7"
