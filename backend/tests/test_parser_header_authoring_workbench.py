"""Mocked model integration of pre-analysis; no network or operational data."""
from copy import deepcopy
import json

import pytest

from app.models import Analysis, ParserConfiguration, ParserWorkbenchJob
from app.parser_rule_schemas_v3 import RuleProposalV3
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services import parser_authoring_guidance, parser_rule_engine
from app.services.parser_engine_v1 import DEFAULT_OPTIONS
from app.services.parser_versions import BASELINE_ID
from test_parser_capture_layout_workbench import confirm, detail
from test_parser_workbench import PREFIX, login, profile, run, sources


pytestmark = pytest.mark.usefixtures("legacy_parser_authoring_contracts")


@pytest.mark.parametrize("separator", ["\r\n", r"\r\n", r"\n", " /@/ ", "#015#012"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_code_and_regex_candidates_reach_both_models_but_never_confirm_or_activate(
    client, registered_vllm_target, settings, monkeypatch, separator, wrapped,
):
    class Budget:
        def check(self):
            pass

    # Candidate correctness/delivery is independent of host scheduling; real
    # deadlines have dedicated unit and existing engine safety regressions.
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    login(client)
    identifiers = sources(client)
    with client.app.state.session_factory() as db:
        for name, identifier in zip(("alpha", "beta", "gamma", "delta"), identifiers):
            raw = separator.join([f"POST /synthetic-{name}?q=test HTTP/1.1", "Host: fixture.invalid",
                "X-Custom: first", "X-Custom: second", "", f"body-{name}"])
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(
                json.dumps({"request": raw}) if wrapped else raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    session = response.json()
    with client.app.state.session_factory() as db:
        frozen, _ = common.documents(common.get_session(db, session["id"]), client.app.state.crypto)
    authoring = {item["raw_payload"] for item in frozen["cases"] if item["role"] == "authoring"}
    heldout = {item["raw_payload"] for item in frozen["cases"] if item["role"] == "holdout"}
    framing = {"kind": "none"} if separator == "\r\n" else {
        "kind": "capture_layout", "line_separator": separator, "terminal_marker": None}
    proposal = {"schema_version": "parser-rule-proposal-v3", "name": "Synthetic HTTP",
        "content_scope": "http_request", "framing": framing,
        "match": {"all": [{"kind": "json_string_exists", "json_pointer": "/request"}]} if wrapped else
                 {"all": [{"kind": "starts_with", "value": "POST "}]},
        "extract": {"kind": "json_string", "json_pointer": "/request"} if wrapped else {"kind": "raw_payload"},
        "capture": dict(DEFAULT_OPTIONS), "reason_ko": "합성 HTTP 구조", "limitations_ko": "수집 완전성은 확인하지 않습니다."}
    calls = []

    async def completion(profile_row, key, text, instructions, output_model, check):
        check()
        inputs = json.loads(text)
        calls.append(inputs)
        sent = {item["raw_payload"] for item in inputs["samples"]}
        assert sent == authoring and not sent & heldout
        assert "expected_verdict" not in inputs and "expectations" not in inputs
        observations = inputs["format_observations"]
        assert observations["request_candidates_version"] == "parser-authoring-code-v1"
        candidates = observations["request_candidates"]
        assert {item["case_id"] for item in candidates} == {item["case_id"] for item in inputs["samples"]}
        for item in candidates:
            assert item["fields"]["method"]["value"] == "POST"
            assert [(header["name"], header["value"]) for header in item["headers"]] == [
                ("host", "fixture.invalid"), ("x-custom", "first"), ("x-custom", "second")]
            assert item["line_separator"] == (None if separator == "\r\n" else separator)
        assert "request_candidates" in instructions and "비신뢰" in instructions
        if output_model is jobs.DiscoveryOutput:
            return output_model.model_validate({"groups": [{"group_id": "http", "name": "Synthetic HTTP",
                "waf_vendor": "SyntheticVendor", "case_ids": [item["case_id"] for item in inputs["samples"]],
                "content_scope": "http_request", "framing": framing}], "unclassified_case_ids": []})
        assert output_model is RuleProposalV3
        return output_model.model_validate(proposal)

    monkeypatch.setattr(worker, "request_completion", completion)
    profile_id = profile(client)
    for kind in ("discover", "generate"):
        response = client.post(PREFIX + f"/sessions/{session['id']}/{kind}", json={"expected_revision": session["revision"],
            "profile_id": profile_id, "internal_data_confirmed": True})
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]
        assert run(client, settings)
        with client.app.state.session_factory() as db:
            job = db.get(ParserWorkbenchJob, job_id)
            assert job.status == "completed", job.error_code
            assert common._decrypt(client.app.state.crypto, job.request_ciphertext)["rule_contract_version"] == 5
            assert "fixture.invalid" not in json.dumps(job.metadata_json)
            assert "request_candidates" not in json.dumps(job.metadata_json)
            assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
        session = detail(client, session)
        if kind == "discover":
            assert session["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
            session = confirm(client, session, framing=False)
    assert len(calls) == 2
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
    assert response.status_code == 200
    for item in response.json()["preview"]["items"]:
        diagnostic = item["rule_diagnostics"][0]
        assert diagnostic["recognition"]["status"] == "qualified"
        assert diagnostic["parsed"]["headers"] == {"host": ["fixture.invalid"], "x-custom": ["first", "second"]}
        if separator != "\r\n":
            assert not diagnostic["runtime_eligible"]


@pytest.mark.parametrize("contract", [None, 3, 4, 5])
def test_queued_discovery_uses_its_frozen_authoring_instructions(client, registered_vllm_target, settings, monkeypatch, contract):
    login(client)
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": sources(client)}})
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/discover", json={"expected_revision": session["revision"],
        "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, response.json()["id"])
        document = deepcopy(common._decrypt(client.app.state.crypto, job.request_ciphertext))
        if contract is None:
            document.pop("rule_contract_version")
        else:
            document["rule_contract_version"] = contract
        job.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(document))
        db.commit()

    async def completion(profile_row, key, text, instructions, output_model, check):
        check()
        inputs = json.loads(text)
        assert instructions == ({None: jobs.DISCOVERY_INSTRUCTIONS, 3: jobs.LAYOUT_DISCOVERY_INSTRUCTIONS,
                                 4: jobs.HEADER_DISCOVERY_INSTRUCTIONS, 5: jobs.HEADER_DISCOVERY_INSTRUCTIONS}[contract])
        assert ("format_observations" in inputs) == (contract in {4, 5})
        return output_model.model_validate({"groups": [{"group_id": "http", "name": "Synthetic HTTP",
            "waf_vendor": "SyntheticVendor", "case_ids": [item["case_id"] for item in inputs["samples"]],
            "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": []})

    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    assert detail(client, session)["status"] == "discovered"
