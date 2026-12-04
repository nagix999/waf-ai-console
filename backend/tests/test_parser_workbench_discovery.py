"""Offline checks for representative, structure-based parser grouping."""
import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from app.models import ParserWorkbench, ParserWorkbenchJob, VLLMProfile
from app.services import parser_workbench as common, parser_workbench_discovery as discovery
from app.services import parser_workbench_jobs as jobs
from test_parser_workbench import PREFIX, login, profile, raw, run
from test_parser_workbench_dataset_references import _create as create_dataset, _dataset
from test_parser_workbench_v2 import create, groups, v2_rule


def _queue(client, session):
    response = client.post(PREFIX + f"/sessions/{session['id']}/discover",
        json={"expected_revision": session["revision"], "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    return response.json()


def _get(client, session):
    return client.get(PREFIX + f"/sessions/{session['id']}").json()


def _synthetic_authoring(client, session, *, unknown_count=None):
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        frozen, _ = common.documents(row, client.app.state.crypto)
        for index, item in enumerate(frozen["cases"]):
            if item["role"] == "holdout":
                item.update(raw_payload="HOLDOUT DATA NOT FOR MODELS", reference_verdict="HOLDOUT LABEL")
            elif unknown_count is None or index < unknown_count:
                item.update(raw_payload="Plain synthetic sample " + str(index), reference_verdict="REFERENCE LABEL")
        row.input_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(frozen))
        db.commit()


@pytest.mark.usefixtures("registered_vllm_target")
def test_verified_http_does_not_use_the_model(client, settings, monkeypatch):
    login(client)
    session = create(client)

    async def forbidden(*args):
        pytest.fail("source-verified HTTP is grouped locally")

    monkeypatch.setattr(jobs, "request_completion", forbidden)
    response = _queue(client, session)
    assert response["summary"]["discovery_summary"]["phase"] == "queued"
    assert run(client, settings)
    current = _get(client, session)
    assert len(current["groups"]) == 1
    assert current["groups"][0]["content_scope"] == "http_request"
    assert current["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
    assert current["unclassified_case_ids"] == []
    job = current["jobs"][0]
    assert job["status"] == "completed"
    assert job["summary"]["call_count"] == 0
    assert job["summary"]["discovery_summary"]["code_grouped_count"] == session["split_summary"]["authoring_count"]


def test_source_structure_splits_wrappers_vendors_and_framing_without_using_request_values():
    entries = [
        ("A", "GET /one HTTP/1.1\r\nHost: example.invalid\r\n\r\n"),
        ("a", "POST /two HTTP/1.1\r\nHost: example.invalid\r\n\r\n"),
        ("A", r"GET /three HTTP/1.1\r\nHost: example.invalid\r\n\r\n"),
        ("B", "GET /one HTTP/1.1\r\nHost: example.invalid\r\n\r\n"),
        ("A", raw("/wrapped")),
        ("A", "<html><body>Example</body></html>"),
        ("A", "Host: example.invalid"),
        ("A", "text data /@/"),
    ]
    samples = [{"case_id": f"c{index:03d}", "waf_vendor": vendor, "raw_payload": payload}
               for index, (vendor, payload) in enumerate(entries, 1)]
    proposed, unresolved = discovery._code_groups(samples)
    assert [group["case_ids"] for group in proposed] == [["c001", "c002"], ["c003"], ["c004"], ["c005"], ["c006"]]
    assert proposed[1]["framing"]["line_separator"] == r"\r\n"
    assert proposed[1]["framing"]["terminal_marker"] is None
    assert proposed[4]["content_scope"] == "body_only"
    assert set(unresolved) == {"c007", "c008"}


@pytest.mark.usefixtures("registered_vllm_target")
def test_invalid_partition_gets_one_correction_and_uses_only_authoring_payloads(client, settings, monkeypatch):
    login(client)
    session = create(client)
    _synthetic_authoring(client, session)
    calls = []

    async def complete(_, key, text, instructions, schema, check):
        check()
        calls.append(json.loads(text))
        assert schema is discovery.DiscoveryOutput
        assert "HOLDOUT" not in text and "REFERENCE LABEL" not in text
        aliases = [sample["case_id"] for sample in calls[-1]["samples"]]
        if len(calls) == 1:
            return schema(groups=[], unclassified=aliases + aliases[:1])
        return schema.model_validate({"groups": [{"kind": "body", "members": [
            {"alias": alias, "candidate": 0} for alias in aliases]}], "unclassified": []})

    monkeypatch.setattr(jobs, "request_completion", complete)
    _queue(client, session)
    assert run(client, settings)
    current = _get(client, session)
    assert len(calls) == 2 and calls[-1]["correction_code"] == "parser_workbench_invalid_discovery"
    assert current["jobs"][0]["summary"]["discovery_summary"]["model_grouped_count"] == session["split_summary"]["authoring_count"]
    assert current["groups"][0]["content_scope"] == "body_only"


@pytest.mark.usefixtures("registered_vllm_target")
def test_failed_rediscovery_preserves_reviewed_groups(client, settings, monkeypatch):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    _synthetic_authoring(client, session)
    calls = 0

    async def complete(_, key, text, instructions, schema, check):
        nonlocal calls
        calls += 1
        raise TimeoutError()

    monkeypatch.setattr(jobs, "request_completion", complete)
    queued = _queue(client, session)
    while_queued = _get(client, session)
    assert while_queued["status"] == session["status"] and while_queued["groups"] == session["groups"]
    assert run(client, settings)
    current = _get(client, session)
    assert calls == 1
    assert current["status"] == session["status"] and current["groups"] == session["groups"]
    assert current["jobs"][0]["status"] == "failed"
    assert current["jobs"][0]["summary"]["discovery_summary"]["previous_groups_preserved"] is True
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, queued["id"])
        assert "Plain synthetic sample" not in job.result_ciphertext


@pytest.mark.usefixtures("registered_vllm_target")
def test_revoked_profile_finalizes_discovery_summary_without_changing_prior_groups(client, settings, monkeypatch):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    queued = _queue(client, session)
    with client.app.state.session_factory() as db:
        db.get(VLLMProfile, queued["profile_id"]).status = "disabled"
        db.commit()

    async def forbidden(*args):
        pytest.fail("a revoked profile must not receive discovery data")

    monkeypatch.setattr(jobs, "request_completion", forbidden)
    assert run(client, settings)
    current = _get(client, session)
    assert current["groups"] == session["groups"]
    jobs_response = client.get(PREFIX + f"/sessions/{session['id']}/jobs").json()["items"]
    job = jobs_response[-1]
    assert job["status"] == "failed" and job["error_code"] == "parser_verified_profile_required"
    summary = job["summary"]["discovery_summary"]
    assert summary["phase"] == "finished"
    assert summary["previous_groups_preserved"] is True
    assert summary["stop_reason"] == job["error_code"]
    assert current["jobs"][0]["summary"]["discovery_summary"] == summary


@pytest.mark.usefixtures("registered_vllm_target")
def test_inference_queue_timeout_keeps_code_groups_and_does_not_spend_attempt(client, settings, monkeypatch):
    login(client)
    session = create(client)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        frozen, _ = common.documents(row, client.app.state.crypto)
        unknown = next(case for case in frozen["cases"] if case["role"] == "authoring")
        unknown["raw_payload"] = "Unknown capture"
        row.input_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(frozen))
        db.commit()

    @asynccontextmanager
    async def waiting(*args, **kwargs):
        await asyncio.sleep(1)
        yield

    async def forbidden(*args):
        pytest.fail("no slot was reserved")

    monkeypatch.setattr(discovery, "QUEUE_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(discovery, "call_slot", waiting)
    monkeypatch.setattr(jobs, "request_completion", forbidden)
    _queue(client, session)
    assert run(client, settings)
    current = _get(client, session)
    assert len(current["groups"]) == 1
    assert current["unclassified_case_ids"] == [unknown["case_id"]]
    summary = current["jobs"][0]["summary"]
    assert summary["call_count"] == 0
    assert summary["discovery_summary"]["stop_reason"] == "parser_discovery_queue_timeout"


def test_reference_request_rehydrates_and_rejects_changed_admission_metadata():
    from app.services.parser_workbench_jobs_v2 import _authoring_source, hydrate_request
    from app.services.parser_versions import ParserVersionError

    case = {"role": "authoring", "case_id": "one", "waf_vendor": "Synthetic", "source_ref": "frozen-item",
        "payload_sha256": "sample-digest", "raw_payload": "example data"}
    frozen = {"source_storage": common.DATASET_REFERENCE_STORAGE,
              "cases": [case, {"role": "holdout", "case_id": "two"}]}
    request = {"schema_version": "parser-workbench-job-v2", "rule_contract_version": discovery.CONTRACT,
        "samples_source": _authoring_source([case]), "case_map": {"c001": "one"}}
    assert hydrate_request(request, frozen)["samples"] == [
        {"case_id": "c001", "waf_vendor": "Synthetic", "raw_payload": "example data"}]
    with pytest.raises(ParserVersionError, match="parser_workbench_frozen_request_mismatch"):
        hydrate_request(request, {**frozen, "cases": [{**case, "source_ref": "different-item"}]})


@pytest.mark.usefixtures("registered_vllm_target")
def test_hundred_log_discovery_replays_manifests_without_copying_payloads_or_reading_holdouts(client, settings, monkeypatch):
    login(client)
    _, version_id, payloads = _dataset(client, 100)
    session = create_dataset(client, version_id, payloads)
    original = common._decrypt
    loaded = []

    def count_event(crypto, ciphertext):
        document = original(crypto, ciphertext)
        if "payload" in document:
            loaded.append(document["payload"])
        return document

    async def forbidden(*args):
        pytest.fail("known HTTP formats require no model requests")

    monkeypatch.setattr(common, "_decrypt", count_event)
    monkeypatch.setattr(jobs, "request_completion", forbidden)
    queued = _queue(client, session)
    assert loaded == []
    with client.app.state.session_factory() as db:
        workbench = db.get(ParserWorkbench, session["id"])
        frozen, _ = common.documents(workbench, client.app.state.crypto, load_payloads=False)
        admitted = {payloads[case["source_ref"]] for case in frozen["cases"] if case["role"] == "authoring"}
        job = db.get(ParserWorkbenchJob, queued["id"])
        document = original(client.app.state.crypto, job.request_ciphertext)
        assert document["rule_contract_version"] == discovery.CONTRACT
        assert document["samples_source"]["kind"] == common.DATASET_REFERENCE_STORAGE
        assert "samples" not in document
    assert run(client, settings)
    assert set(loaded) == admitted and len(loaded) == len(admitted)
    response = client.get(PREFIX + f"/sessions/{session['id']}?view=summary").json()
    assert response["jobs"][0]["status"] == "completed"
    assert response["jobs"][0]["summary"]["discovery_summary"]["code_grouped_count"] == len(admitted)


@pytest.mark.usefixtures("registered_vllm_target")
def test_v12_authoring_applies_with_reference_only_job_ciphertext(client, settings, monkeypatch):
    login(client)
    _, version_id, payloads = _dataset(client, 5)
    session = create_dataset(client, version_id, payloads)
    session = groups(client, session)

    async def forbidden(*args):
        pytest.fail("known JSON wrapper can compile a local rule")

    monkeypatch.setattr(jobs, "request_completion", forbidden)
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate",
        json={"expected_revision": session["revision"], "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    identifier = response.json()["id"]
    loads = []
    materialize = common.materialize_cases

    def track_authoring_inputs(row, crypto, frozen, cases):
        assert cases and all(case["role"] == "authoring" for case in cases)
        loads.append([case["case_id"] for case in cases])
        return materialize(row, crypto, frozen, cases)

    with monkeypatch.context() as worker:
        worker.setattr(common, "materialize_cases", track_authoring_inputs)
        assert run(client, settings)
    assert len(loads) == 1 and len(loads[0]) == session["split_summary"]["authoring_count"]
    current = _get(client, session)
    assert current["jobs"][0]["status"] == "completed", current["jobs"][0]
    assert current["groups"][0]["generation_status"] == "generated"
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, identifier)
        document = common._decrypt(client.app.state.crypto, job.request_ciphertext)
        assert document["rule_contract_version"] == 12 and "samples" not in document
