"""Opt-in protocol reading through parser management and candidate evaluation."""

import pytest

from app.models import Analysis
from app.result_contracts import validate_new_result
from app.services.parser_engine import PROTOCOL_ENGINE
from app.services.parser_versions import (
    BASELINE_ID,
    activate_parser_version,
    apply_parser_snapshot,
    parser_metadata,
    read_parser_snapshot,
)
from test_candidate_configurations import candidate
from test_parser_management import PREFIX, login
from test_parser_workbench import PREFIX as WORKBENCH_PREFIX, sources
from test_production_promotion import BASE, qualified
from test_result_contract_v3 import result_fixture


RAW = r"POST /orders?item=1 HTTP/1.1#015#012Host: example.test#015#012#015#012quantity=2"


def save_protocol_candidate(client):
    response = client.post(PREFIX, json={"name": "HTTP version candidate",
        "engine_version": PROTOCOL_ENGINE, "parent_id": BASELINE_ID})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.usefixtures("registered_vllm_target", "legacy_evidence_editor_admissions")
def test_protocol_candidate_runs_pinned_and_requires_both_reviews(client, event_payload, candidate):
    created = save_protocol_candidate(client)
    versions = client.get(PREFIX).json()
    assert PROTOCOL_ENGINE in versions["engines"]
    assert versions["active_version_id"] == BASELINE_ID
    assert client.post(f"{PREFIX}/{created['id']}/activate").json()["detail"] == "production_promotion_required"

    run = qualified(client, {**event_payload, "payload": RAW},
                    {**candidate, "parser_version_id": created["id"]})
    identifier = run["items"][0]["analysis_id"]
    with client.app.state.session_factory() as db:
        snapshot = read_parser_snapshot(client.app.state.crypto, db.get(Analysis, identifier))
    assert snapshot["engine_version"] == PROTOCOL_ENGINE
    assert snapshot["content_hash"] == created["content_hash"]
    parsed = apply_parser_snapshot(RAW, snapshot)
    assert parsed["protocol"] == "HTTP/1.1"
    start, end = parsed["raw_source_spans"]["protocol"][0]
    assert RAW[start:end] == "HTTP/1.1"
    document = result_fixture()
    document["agent"]["parser"] = parser_metadata(snapshot)
    assert validate_new_result(document)["agent"]["parser"] == {
        "version_id": created["id"], "engine_version": PROTOCOL_ENGINE,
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
    assert item["baseline"]["parse_status"] == item["candidate"]["parse_status"] == "partial"
    assert item["baseline"]["headers"] == item["candidate"]["headers"] == {}
    assert item["baseline"]["body"] == item["candidate"]["body"] == ""

    preflight = f"{BASE}/preflight/{run['id']}"
    assert client.get(preflight).json()["eligible"] is False
    reviewed = client.post(f"{PREFIX}/jobs/{job['id']}/review", json={"confirmed": True})
    assert reviewed.status_code == 200, reviewed.text
    assert client.get(preflight).json()["eligible"] is True
    assert client.get(PREFIX).json()["active_version_id"] == BASELINE_ID


@pytest.mark.parametrize("version", [1, 2])
def test_protocol_candidate_cannot_be_used_as_frozen_vendor_fallback(client, version):
    login(client)
    created = save_protocol_candidate(client)
    selection = {"source": {"analysis_ids": sources(client)}, "workbench_version": version}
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
    assert created["id"] not in baselines
    assert BASELINE_ID in baselines
    assert client.post(f"{WORKBENCH_PREFIX}/sessions", json=selection).json()["detail"] == "parser_workbench_baseline_engine_unsupported"
    response = client.post(f"{WORKBENCH_PREFIX}/sessions", json={**selection, "baseline_version_id": BASELINE_ID})
    assert response.status_code == 201, response.text


def test_protocol_candidate_uses_only_fixed_options(client):
    login(client)
    response = client.post(PREFIX, json={"name": "Unexpected capture options",
        "engine_version": PROTOCOL_ENGINE, "options": {"line_endings": "escaped_crlf"}})
    assert response.status_code == 422
    assert response.json()["detail"] == "parser_definition_invalid"
