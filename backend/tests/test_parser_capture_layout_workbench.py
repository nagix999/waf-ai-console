"""New collection-format authoring stays human-reviewed and synthetic-only."""
from copy import deepcopy
import json

import pytest
from sqlalchemy import select

from app.models import Analysis, ParserConfiguration, ParserWorkbenchJob
from app.parser_rule_schemas_v3 import RuleProposalV3
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services.parser_versions import BASELINE_ID
from test_parser_capture_layout_versions import layout_bundle
from test_parser_workbench import PREFIX, login, profile, run, sources


pytestmark = pytest.mark.usefixtures("legacy_parser_authoring_contracts")


def create(client):
    identifiers = sources(client)
    with client.app.state.session_factory() as db:
        for identifier, path in zip(identifiers, ("/alpha", "/beta", "/gamma", "/delta")):
            raw = json.dumps({"request": f"POST {path} HTTP/1.1#015#012Host: example.invalid#015#012#015#012/@/"})
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2,
        "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    return response.json()


def detail(client, session):
    response = client.get(PREFIX + f"/sessions/{session['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def confirm(client, session, *, framing=True):
    declarations = [{key: value for key, value in group.items() if key in {
        "group_id", "name", "waf_vendor", "case_ids", "content_scope", "framing", "rule"}}
        | {"format_confirmation": {"scope": True, "framing": framing}} for group in session["groups"]]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    return response.json()


def validate(client, session):
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    return response.json()


def test_model_proposes_hash_line_breaks_and_terminal_but_cannot_confirm_or_activate(
    client, registered_vllm_target, settings, monkeypatch,
):
    login(client)
    session = create(client)
    with client.app.state.session_factory() as db:
        frozen, _ = common.documents(common.get_session(db, session["id"]), client.app.state.crypto)
    authoring = {case["raw_payload"] for case in frozen["cases"] if case["role"] == "authoring"}
    holdout = {case["raw_payload"] for case in frozen["cases"] if case["role"] == "holdout"}
    proposal = deepcopy(layout_bundle()["rules"][0]["definition"])
    calls = []

    async def completion(profile_row, key, text, instructions, output_model, check):
        check()
        document = json.loads(text)
        calls.append(document)
        sent = {case["raw_payload"] for case in document["samples"]}
        assert sent == authoring and not sent & holdout
        assert "expected_verdict" not in text and "expectations" not in text
        assert "#015#012" in instructions and "/@/" in instructions
        if output_model is jobs.DiscoveryOutput:
            return output_model.model_validate({"groups": [{"group_id": "device-format", "name": "Stored HTTP",
                "waf_vendor": "SyntheticVendor", "case_ids": [case["case_id"] for case in document["samples"]],
                "content_scope": "http_request", "framing": proposal["framing"]}], "unclassified_case_ids": []})
        assert output_model is RuleProposalV3
        layouts = document["format_observations"]["collection_layouts"]
        assert any(item["json_pointer"] == "/request" and item["line_separator"] == "#015#012"
            and item["terminal_marker"] == "/@/" and item["requires_confirmation"] for item in layouts)
        return output_model.model_validate(proposal)

    monkeypatch.setattr(worker, "request_completion", completion)
    profile_id = profile(client)
    for kind in ("discover", "generate"):
        response = client.post(PREFIX + f"/sessions/{session['id']}/{kind}", json={
            "expected_revision": session["revision"], "profile_id": profile_id, "internal_data_confirmed": True})
        assert response.status_code == 202, response.text
        with client.app.state.session_factory() as db:
            job = db.scalar(select(ParserWorkbenchJob).where(ParserWorkbenchJob.id == response.json()["id"]))
            request = common._decrypt(client.app.state.crypto, job.request_ciphertext)
            assert request["rule_contract_version"] == 5
            assert "#015#012" not in json.dumps(job.metadata_json)
        assert run(client, settings)
        session = detail(client, session)
        if kind == "discover":
            assert session["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
            session = confirm(client, session, framing=False)
    assert len(calls) == 2
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    for item in session["preview"]["items"]:
        diagnostic = item["rule_diagnostics"][0]
        assert diagnostic["parsed"]["body"] == ""
        assert diagnostic["runtime_eligible"] is False
        assert diagnostic["confirmation_required"] == ["framing"]
        assert item["candidate"]["capture_selection"]["status"] == "generic_fallback"
    blocked = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert blocked.status_code == 422 and blocked.json()["detail"] == "parser_format_confirmation_required"
    session = confirm(client, session)
    session = validate(client, session)
    assert not session["validation_summary"]["ready"]
    items = []
    for case in session["cases"]:
        request = json.loads(case["raw_payload"])["request"]
        items.append({"case_id": case["case_id"], "fields": {
            "method": {"state": "present", "value": "POST"},
            "uri": {"state": "present", "value": request.split(" ")[1]},
            "body": {"state": "absent"}}})
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={
        "expected_revision": session["revision"], "items": items})
    assert response.status_code == 200, response.text
    session = validate(client, response.json())
    assert session["validation_summary"]["ready"], session["validation_summary"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/save-candidate", json={
        "expected_revision": session["revision"], "name": "Reviewed collection layout"})
    assert response.status_code == 201, response.text
    saved = response.json()
    version = client.get(f"/api/v1/admin/parsers/{saved['candidate_version_id']}")
    assert version.status_code == 200 and version.json()["engine_version"] == "vendor-payload-v4"
    with client.app.state.session_factory() as db:
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


def test_v1_workbench_cannot_accept_new_layout_rules(client):
    from test_parser_workbench import create as create_old
    login(client)
    session = create_old(client)
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [{"group_id": "layout", "name": "New layout", "waf_vendor": "SyntheticVendor",
            "case_ids": [case["case_id"] for case in session["cases"] if case["role"] == "authoring"],
            "rule": layout_bundle()["rules"][0]["definition"]}]})
    assert response.status_code == 422


@pytest.mark.parametrize("version", [6, "3", 3.0, True, False, {}, []])
def test_unknown_frozen_authoring_contract_is_not_silently_legacy(version):
    from app.services.parser_versions import ParserVersionError
    frozen = {"schema_version": "parser-workbench-v2", "cases": [], "baseline_content_hash": "baseline"}
    state = {"groups": [], "unclassified_case_ids": []}
    request = {"schema_version": "parser-workbench-job-v2", "rule_contract_version": version,
        "samples": [], "groups": [], "case_map": {}, "unclassified_case_ids": [],
        "state_groups_hash": common.digest([]), "baseline_content_hash": "baseline"}
    with pytest.raises(ParserVersionError, match="parser_workbench_frozen_request_mismatch"):
        jobs.validate_frozen_request(request, frozen, state, "format_discovery")


@pytest.mark.parametrize("version", [None, 3, 4, 5])
def test_known_and_legacy_authoring_contracts_remain_supported(version):
    frozen = {"schema_version": "parser-workbench-v2", "cases": [], "baseline_content_hash": "baseline"}
    state = {"groups": [], "unclassified_case_ids": []}
    request = {"schema_version": "parser-workbench-job-v2", "samples": [], "groups": [], "case_map": {},
        "unclassified_case_ids": [], "state_groups_hash": common.digest([]), "baseline_content_hash": "baseline"}
    if version is not None:
        request["rule_contract_version"] = version
    jobs.validate_frozen_request(request, frozen, state, "format_discovery")
