"""Vendor-pool iterations use only frozen synthetic authoring inputs."""
from copy import deepcopy
import json

import pytest
import httpx

from app.models import Analysis, ParserWorkbench, ParserWorkbenchJob
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services import parser_iterative_authoring as iterative
from app.services.parser_versions import ParserVersionError
from test_parser_auto_authoring import rule
from test_parser_code_first_authoring import create, documents, enqueue
from test_parser_workbench import PREFIX, login, sources, run

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_iterative_contract")


@pytest.fixture(autouse=True)
def deterministic_budget(monkeypatch):
    from app.services import parser_rule_engine, parser_authoring_guidance
    class Budget:
        def check(self): pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


def mixed_session(client, wrappers=2, parents=2, body=False, size=18):
    login(client)
    names = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa", "lambda", "mu", "nu", "xi", "omicron", "pi", "rho", "sigma")
    names = (*names, *("capture" + chr(65 + index // 26) + chr(65 + index % 26) for index in range(max(0, size - len(names)))))[:size]
    ids = sources(client, tuple("/" + name for name in names))
    keys = ("request", "alternate", "third")
    with client.app.state.session_factory() as db:
        for index, identifier in enumerate(ids):
            request = f"GET /{names[index]} HTTP/1.1\\r\\nHost: fixture.invalid\\r\\n\\r\\n"
            raw = f"SEND /synthetic/{names[index]}" if body else json.dumps({keys[index % wrappers]: request})
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": ids}})
    assert response.status_code == 201, response.text
    session = response.json()
    buckets = [[] for _ in range(wrappers)]
    for case in session["cases"]:
        if case["role"] == "authoring":
            buckets[0 if body else keys.index(next(iter(json.loads(case["raw_payload"]))))].append(case["case_id"])
    groups = [{"group_id": f"parent{index}", "name": f"Synthetic capture {index}", "waf_vendor": "SyntheticVendor",
        "case_ids": [identifier for bucket in buckets for identifier in bucket[index::parents]],
        "content_scope": "body_only" if body else "http_request", "framing": {"kind": "none"},
        "format_confirmation": {"scope": not body, "framing": True}} for index in range(parents)]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"], "groups": groups})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("wrappers,parents,rounds,calls", [(2, 2, 1, 5), (3, 1, 2, 8)])
def test_failed_vendor_pool_merges_parents_and_can_recover_second_round(client, settings, monkeypatch, wrappers, parents, rounds, calls):
    session, sent, checkpoints = mixed_session(client, wrappers, parents), [], []
    with client.app.state.session_factory() as db:
        _, before_state = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
        before_state = deepcopy(before_state)
    original = jobs._persist_progress
    def persist(*args):
        if args[-1].get("global_progress"):
            checkpoints.append(deepcopy(args[-1]["global_progress"]))
        return original(*args)
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); inputs = json.loads(text); sent.append(inputs)
        if output_model is jobs.DiscoveryOutput:
            return output_model.model_validate({"groups": [{"group_id": "residual", "name": "Synthetic residual",
                "waf_vendor": "SyntheticVendor", "case_ids": [sample["case_id"] for sample in inputs["samples"]],
                "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        return output_model.model_validate(rule("/alternate" if inputs["group"]["group_id"].startswith("iter_") else "/request"))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session, auto=True)
    assert run(client, settings)
    request, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", result["_auto_state"]["decisions"]
    members = [value for group in result["groups"] for value in group["case_ids"]]
    expected = {case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"}
    assert set(members) == expected and len(members) == len(set(members))
    assert result["global_progress"]["total"] == result["global_progress"]["passed"] == len(expected)
    assert result["global_progress"]["remaining"] == 0 and result["_auto_state"]["round"] == rounds
    assert len(result["regroup_history"]) == rounds
    assert metadata["call_count"] == len(sent) == calls and metadata["call_limit"] == parents + 18
    if parents == 2:
        assert set(result["regroup_history"][0]["parent_group_ids"]) == {"parent0", "parent1"}
    assert all(value["total"] == len(expected) and value["passed"] + value["failed"] + value["unchecked"] == len(expected) for value in checkpoints)
    assert all(group["format_confirmation"] == {"scope": False, "framing": False} for group in result["groups"])
    payloads = {sample["raw_payload"] for call in sent for key in ("samples", "protected_samples") for sample in call.get(key, [])}
    assert not payloads & {case["raw_payload"] for case in frozen["cases"] if case["role"] == "holdout"}
    assert not any(key in json.dumps(sent) for key in ("expected_verdict", "reference_verdict", "expectations"))
    assert "fixture.invalid" not in json.dumps(metadata)
    with client.app.state.session_factory() as db:
        workbench = db.get(ParserWorkbench, session["id"])
        job = db.get(ParserWorkbenchJob, identifier)
        # Revalidate the actual frozen application, then reject a lineage that
        # loses its contributing parents. No operation here commits a result.
        iterative.prepare_application(workbench, deepcopy(before_state), deepcopy(result), job, client.app.state.crypto)
        changed = deepcopy(result)
        changed["regroup_history"][0]["children"][0]["origin_group_ids"] = []
        with pytest.raises(ParserVersionError, match="parser_group_membership_invalid"):
            iterative.prepare_application(workbench, deepcopy(before_state), changed, job, client.app.state.crypto)


def test_body_only_pending_groups_can_correct_generic_http_guess_without_false_regression(client, settings, monkeypatch):
    session, sent = mixed_session(client, parents=2, body=True), []
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate({"schema_version": "parser-rule-proposal-v3", "name": "Synthetic body",
            "content_scope": "body_only", "framing": {"kind": "none"},
            "match": {"all": [{"kind": "regex_match", "pattern": r"^SEND /synthetic/[a-z]+$"}]},
            "extract": {"kind": "raw_payload"}, "capture": {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
            "reason_ko": "Synthetic body only", "limitations_ko": "Needs human scope confirmation"})
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed", result
    assert len(sent) == metadata["call_count"] == 2
    assert result["global_progress"]["passed"] == result["global_progress"]["total"]
    assert all(group["format_confirmation"]["scope"] is False for group in result["groups"])


@pytest.mark.parametrize("tamper", [False, True])
def test_completed_provider_output_replay_never_resends_or_spends_another_repair(client, settings, monkeypatch, tamper):
    session, sent, interrupted = create(client, scope="body_only"), [], []
    identifier = enqueue(client, session)
    original = jobs._persist_progress
    def persist(*args):
        original(*args)
        records = args[-1].get("group_attempts", [])
        if records and records[0].get("_provider_output") and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate({"schema_version": "parser-rule-proposal-v3", "name": "Synthetic body",
            "content_scope": "body_only", "framing": {"kind": "none"}, "match": {"all": [{"kind": "regex_match", "pattern": r"^[A-Z]+ "}]},
            "extract": {"kind": "raw_payload"}, "capture": {"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False},
            "reason_ko": "Synthetic", "limitations_ko": ""})
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    _, result, metadata, _, _ = documents(client, session, identifier)
    assert metadata["call_count"] == len(sent) == 1
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        if tamper:
            result["group_attempts"][0]["_provider_output"]["output_hash"] = "changed"
            row.result_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(result))
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert len(sent) == metadata["call_count"] == 1
    assert status == ("failed" if tamper else "completed")
    if not tamper:
        assert result["_auto_state"]["initial_repairs"] == 0
        assert result["group_attempts"][0]["attempts"][-1]["correction"] is False


def test_structural_pool_contains_every_failure_beyond_bounded_feedback_examples(client, settings, monkeypatch):
    session, sent = mixed_session(client, parents=1, size=40), []
    async def completion(profile, key, text, instructions, output_model, check):
        check(); inputs = json.loads(text); sent.append(inputs)
        if output_model is jobs.DiscoveryOutput:
            assert len(inputs["samples"]) > 8
            assert all("alternate" in json.loads(sample["raw_payload"]) for sample in inputs["samples"])
            return output_model.model_validate({"groups": [{"group_id": "residual", "name": "Synthetic alternate", "waf_vendor": "SyntheticVendor",
                "case_ids": [sample["case_id"] for sample in inputs["samples"]], "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        return output_model.model_validate(rule("/request"))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session, auto=True)
    assert run(client, settings)
    _, result, metadata, status, frozen = documents(client, session, identifier)
    assert status == "completed", result["_auto_state"]["decisions"]
    expected = sum(case["role"] == "authoring" for case in frozen["cases"])
    assert result["global_progress"]["total"] == result["global_progress"]["passed"] == expected
    assert metadata["call_count"] == len(sent) == 4


@pytest.mark.parametrize("failure", ["regex", "schema", "network"])
def test_non_structural_model_failures_never_reclassify_logs(client, settings, monkeypatch, failure):
    from app.services.parser_workbench_diagnostics import WorkbenchOutputError
    session, sent = mixed_session(client), []
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        assert output_model is not jobs.DiscoveryOutput
        if failure == "network":
            raise httpx.ConnectError("Synthetic unavailable")
        if failure == "schema":
            raise WorkbenchOutputError("parser_workbench_schema_invalid", "schema", issues=[{"field": "match", "type": "missing"}])
        value = rule("/request")
        value["match"] = {"all": [{"kind": "regex_match", "pattern": "["}]}
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session, auto=True)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "failed" and result["_auto_state"]["round"] == 0 and not result["regroup_history"]
    assert len(sent) == metadata["call_count"] <= 4
    assert result["global_progress"]["unchecked"] == result["global_progress"]["total"]


def test_all_failed_replacement_target_is_preserved_and_never_enters_pool(client, settings, monkeypatch):
    session, sent = mixed_session(client), []
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["groups"][0]["target_rule_id"] = "synthetic-existing-target"
        common.store_state(row, client.app.state.crypto, state)
        db.commit()
    session = client.get(PREFIX + f"/sessions/{session['id']}").json()
    async def completion(profile, key, text, instructions, output_model, check):
        check(); inputs = json.loads(text); sent.append(inputs)
        if output_model is jobs.DiscoveryOutput:
            assert all(sample["previous_group_id"] != "parent0" for sample in inputs["samples"])
            return output_model.model_validate({"groups": [{"group_id": "residual", "name": "Synthetic", "waf_vendor": "SyntheticVendor",
                "case_ids": [sample["case_id"] for sample in inputs["samples"]], "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        return output_model.model_validate(rule("/not-observed"))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session, auto=True)
    assert run(client, settings)
    _, result, metadata, _, _ = documents(client, session, identifier)
    target = next(group for group in result["groups"] if group["group_id"] == "parent0")
    assert target["target_rule_id"] == "synthetic-existing-target"
    assert target["case_ids"] == session["groups"][0]["case_ids"] and "parent0" not in result["replaced_group_ids"]
    assert any(row["code"] == "replacement_requires_review" for row in result["_auto_state"]["decisions"])
    assert metadata["call_count"] == len(sent) <= metadata["call_limit"]


def test_excluded_predicate_match_without_qualified_extraction_is_not_regression(client, settings, monkeypatch):
    from app.services import parser_http_drafts_v2
    session = mixed_session(client)
    cases = [case for case in session["cases"] if case["role"] == "authoring"]
    own = [case["case_id"] for case in cases if "request" in json.loads(case["raw_payload"])]
    outside = [case["case_id"] for case in cases if "alternate" in json.loads(case["raw_payload"])]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [{"group_id": "selected", "name": "Synthetic request", "waf_vendor": "SyntheticVendor", "case_ids": own,
            "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": outside})
    assert response.status_code == 200
    session, sent = response.json(), []
    monkeypatch.setattr(parser_http_drafts_v2, "compile_http_draft_v2", lambda *_args: None)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        value = rule("/request"); value["match"] = {"all": [{"kind": "regex_match", "pattern": r"^\{"}]}
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 1
    assert result["global_progress"]["passed"] == len(own) and result["global_progress"]["remaining"] == len(outside)


def test_unknown_reserved_model_request_is_not_silently_resent_on_recovery(client, settings, monkeypatch):
    session, interrupted, sent = create(client, scope="body_only"), [], []
    identifier = enqueue(client, session)
    original = jobs._persist_progress
    def persist(*args):
        original(*args)
        records = args[-1].get("group_attempts", [])
        if records and records[0].get("calls") and not records[0].get("_provider_output") and not records[0]["attempts"] and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def forbidden(*_args, **_kwargs):
        sent.append(True)
        pytest.fail("A saved reservation with unknown transfer status is not sent again")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "failed" and not sent and metadata["call_count"] == 1
    assert result["group_attempts"][0]["stop_reason"] == result["global_progress"]["stop_reason"] == "remote_interrupted"


def test_second_round_received_grouping_checkpoint_resumes_without_model_rediscovery(client, settings, monkeypatch):
    session, sent, interrupted = mixed_session(client, wrappers=3, parents=1), [], []
    original = jobs._persist_progress
    def persist(*args):
        original(*args)
        state = args[-1].get("_auto_state", {})
        if state.get("round") == 2 and state.get("phase") == "plan" and (state.get("regroup_job") or {}).get("proposal") and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", persist)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); inputs = json.loads(text); sent.append(inputs)
        if output_model is jobs.DiscoveryOutput:
            return output_model.model_validate({"groups": [{"group_id": "residual", "name": "Synthetic residual", "waf_vendor": "SyntheticVendor",
                "case_ids": [sample["case_id"] for sample in inputs["samples"]], "content_scope": "http_request", "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        return output_model.model_validate(rule("/alternate" if inputs["group"]["group_id"].startswith("iter_") else "/request"))
    monkeypatch.setattr(worker, "request_completion", completion)
    identifier = enqueue(client, session, auto=True)
    assert run(client, settings)
    _, result, metadata, _, _ = documents(client, session, identifier)
    assert interrupted and metadata["call_count"] == len(sent) == 8
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    async def forbidden(*_args, **_kwargs):
        pytest.fail("A received second-round partition and code drafts require no further model call")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == 8
    assert result["global_progress"]["round"] == 2 and result["global_progress"]["remaining"] == 0
