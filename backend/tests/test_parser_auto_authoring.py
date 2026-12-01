"""Synthetic automatic authoring; all model responses are local stubs."""
from copy import deepcopy
import json

import pytest

from app.models import Analysis, ParserWorkbench, ParserWorkbenchJob, ParserConfiguration
from app.services import parser_auto_authoring as automatic
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services.parser_versions import ParserVersionError, BASELINE_ID
from app.services.provider_options import CompletionRejected
from test_parser_workbench import PREFIX, login, sources, profile, proposal, run

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_authoring_contracts")


@pytest.fixture(autouse=True)
def deterministic_inspection_budget(monkeypatch):
    from app.services import parser_rule_engine
    class Budget:
        def check(self):
            pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)


def session(client, *, same_structure=False, count=8, unique_keys=False, plain_bodies=False):
    login(client)
    words = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta",
             "iota", "kappa", "lambda", "mu", "nu", "xi", "omicron", "pi", "rho", "sigma",
             "tau", "upsilon", "phi", "chi", "psi", "omega", "amber", "birch", "cedar", "dawn", "elm", "fern")
    ids = sources(client, tuple("/" + word for word in words[:count]))
    with client.app.state.session_factory() as db:
        for index, identifier in enumerate(ids):
            key = f"capture_{index}" if unique_keys else "request" if same_structure or index % 2 == 0 else "alternate"
            raw = json.dumps({key: f"GET /{words[index]} HTTP/1.1\\r\\nHost: fixture.invalid\\r\\n\\r\\n"})
            if plain_bodies and index % 2:
                raw = "capture body " + words[index]
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": ids}})
    assert response.status_code == 201, response.text
    item = response.json()
    members = [case["case_id"] for case in item["cases"] if case["role"] == "authoring"]
    response = client.post(PREFIX + f"/sessions/{item['id']}/groups", json={"expected_revision": item["revision"],
        "groups": [{"group_id": "original", "name": "Synthetic mixed capture", "waf_vendor": "SyntheticVendor",
            "case_ids": members, "content_scope": "http_request", "framing": {"kind": "none"},
            "format_confirmation": {"scope": True, "framing": True}}]})
    assert response.status_code == 200, response.text
    return response.json()


def enqueue(client, item, *, automatic=True):
    response = client.post(PREFIX + f"/sessions/{item['id']}/generate", json={"expected_revision": item["revision"],
        "profile_id": profile(client), "internal_data_confirmed": True, "auto_regroup_failed": automatic})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def rule(pointer="/request"):
    return {**proposal(), "schema_version": "parser-rule-proposal-v3", "content_scope": "http_request",
        "framing": {"kind": "none"}, "match": {"all": [{"kind": "json_string_exists", "json_pointer": pointer}]},
        "extract": {"kind": "json_string", "json_pointer": pointer},
        "capture": {"line_endings": "escaped_crlf", "request_line_whitespace": "strict", "skip_leading_blank_lines": False}}


def detail(client, item):
    response = client.get(PREFIX + f"/sessions/{item['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def completion(calls, *, mode="split"):
    async def complete(profile_row, key, text, instructions, output_model, check):
        check()
        value = json.loads(text)
        calls.append(deepcopy(value))
        if output_model is jobs.DiscoveryOutput:
            if mode == "invalid_partition":
                members = ["c100"]
            else:
                members = [sample["case_id"] for sample in value["samples"]]
            return output_model.model_validate({"groups": [{"group_id": "model_name", "name": "Other wrapper",
                "waf_vendor": "SyntheticVendor", "case_ids": members, "content_scope": "http_request",
                "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        if mode == "schema":
            return output_model.model_validate({"extra": "synthetic invalid output"})
        if mode == "refusal" and len(calls) == 3:
            raise CompletionRejected("vllm_refusal")
        pointer = "/alternate" if value["group"]["group_id"].startswith("auto_") else "/request"
        result = rule(pointer)
        if mode == "value_only":
            result["match"] = {"all": [{"kind": "starts_with", "value": value["samples"][0]["raw_payload"].split(" HTTP")[0]}]}
        return output_model.model_validate(result)
    return complete


def test_auto_splits_only_failures_rechecks_parent_and_preserves_human_gates(client, settings, monkeypatch):
    item, calls = session(client), []
    assert len(item["cases"]) == 8
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    assert run(client, settings)
    result = detail(client, item)
    with client.app.state.session_factory() as db:
        recorded = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
    assert len(calls) == 5, recorded["_auto_state"]["decisions"]
    assert len(result["groups"]) == 2 and all(group["generation_status"] == "generated" for group in result["groups"])
    assert all(group["format_confirmation"] == {"scope": False, "framing": False} for group in result["groups"])
    assert {case_id for group in result["groups"] for case_id in group["case_ids"]} == {
        case["case_id"] for case in item["cases"] if case["role"] == "authoring"}
    assert not result["rules_locked"] and not result["workflow_summary"]["can_save"]
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        request = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        progress = common._decrypt(client.app.state.crypto, row.result_ciphertext)
        assert request["rule_contract_version"] == 6 and request["automatic_regroup_policy"] == automatic.POLICY
        assert row.metadata_json["call_limit"] == 11 and row.metadata_json["call_count"] == 5
        assert row.metadata_json["applied_revision"] == result["revision"]
        assert progress["live_progress"]["phase"] == "completed"
        assert progress["live_progress"]["checked"] == progress["live_progress"]["total"] == 5
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
        _, state = common.documents(db.get(ParserWorkbench, item["id"]), client.app.state.crypto)
        assert state["groups_confirmation_source"] == "automatic_regroup"
        assert "groups_confirmed_by" not in state and state["format_revisions"][-1]["confirmation"]["groups_confirmed_by"]
        assert state["automatic_regrouping"]["lineage"][0]["moved_count"] > 0
        assert "fixture.invalid" not in json.dumps(row.metadata_json)
        frozen, _ = common.documents(db.get(ParserWorkbench, item["id"]), client.app.state.crypto)
        heldout = {case["raw_payload"] for case in frozen["cases"] if case["role"] == "holdout"}
    assert not heldout & {sample["raw_payload"] for call in calls for sample in call["samples"]}
    assert not any("expected_verdict" in call or "expectations" in call for call in calls)
    assert {sample["parent_group_id"] for sample in calls[3]["samples"]} == {"original"}


@pytest.mark.parametrize("mode", ["schema", "refusal"])
def test_schema_and_later_refusal_do_not_trigger_regroup_from_old_diagnostics(client, settings, monkeypatch, mode):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls, mode=mode))
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 3 and len(result["groups"]) == 1
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
    assert not progress["_auto_state"]["regroup_attempted"] and not progress["regroup_history"]
    assert progress["live_progress"]["phase"] == "failed"


def test_all_failed_case_results_are_retained_beyond_eight_diagnostic_examples(client, settings, monkeypatch):
    item, calls = session(client, same_structure=True, count=30), []
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls, mode="value_only"))
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
    rows = progress["_auto_state"]["authoring_results"]["original"]
    assert len(rows) > 8 and sum(row["status"] == "failed" for row in rows) > 8
    assert len(progress["group_attempts"][0]["attempts"][0]["failed_sample_ids"]) == 8
    assert len(progress["groups"]) == 1 and not progress["regroup_history"]
    assert {decision["reason"] for decision in progress["_auto_state"]["decisions"]} == {"no_structural_change"}
    assert len(calls) == 4, "No recursive value-only partition or child model call"


def test_invalid_regroup_partition_keeps_original_membership(client, settings, monkeypatch):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls, mode="invalid_partition"))
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 4 and result["groups"][0]["case_ids"] == item["groups"][0]["case_ids"]
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
    assert progress["_auto_state"]["decisions"][-1]["reason"] == "invalid_regroup_proposal"


def test_resume_after_atomic_partition_never_loses_cases_or_repeats_regroup(client, settings, monkeypatch):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    original, interrupted = jobs._persist_progress, []
    def checkpoint(*args):
        original(*args)
        progress = args[-1]
        if progress["_auto_state"]["phase"] == "children" and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", checkpoint)
    assert run(client, settings)
    assert len(calls) == 4
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        progress = common._decrypt(client.app.state.crypto, row.result_ciphertext)
        members = [case for group in progress["groups"] for case in group["case_ids"]]
        assert set(members) == set(item["groups"][0]["case_ids"]) and len(members) == len(set(members))
        row.status, row.completed_at, row.error_code = "pending", None, None
        db.commit()
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 5 and all(group["generation_status"] == "generated" for group in result["groups"])
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.metadata_json["call_count"] == 5


@pytest.mark.parametrize("checkpoint_phase,expected_calls", [("initial", 1), ("child", 5)])
def test_resume_verified_success_before_done_marker_does_not_repeat_model(client, settings, monkeypatch, checkpoint_phase, expected_calls):
    item, calls = session(client, same_structure=checkpoint_phase == "initial"), []
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    original, interrupted = jobs._persist_progress, []
    def checkpoint(*args):
        original(*args)
        progress = args[-1]
        state = progress["_auto_state"]
        candidates = [group for group in progress["groups"] if group.get("generation_status") == "generated"
            and (group["group_id"] == "original" if checkpoint_phase == "initial" else group["group_id"].startswith("auto_"))]
        if candidates and not interrupted and (state["phase"] == "initial" if checkpoint_phase == "initial" else state["phase"] == "children"):
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", checkpoint)
    assert run(client, settings)
    assert interrupted and len(calls) == expected_calls
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        row.status, row.completed_at, row.error_code = "pending", None, None
        db.commit()
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == expected_calls and all(group["generation_status"] == "generated" for group in result["groups"])
    with client.app.state.session_factory() as db:
        assert db.get(ParserWorkbenchJob, identifier).metadata_json["call_count"] == expected_calls


def test_opt_out_keeps_contract_five_and_original_budget(client):
    item = session(client)
    identifier = enqueue(client, item, automatic=False)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        request = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        assert request["rule_contract_version"] == 5 and row.metadata_json["call_limit"] == 3
        assert "automatic_regroup_policy" not in request and "progress_schema_version" not in row.metadata_json


def test_successful_initial_group_does_not_spend_automatic_budget(client, settings, monkeypatch):
    item, calls = session(client, same_structure=True), []
    identifier = enqueue(client, item)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    assert run(client, settings)
    assert len(calls) == 1
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        progress = common._decrypt(client.app.state.crypto, row.result_ciphertext)
    assert not progress["_auto_state"]["regroup_attempted"]
    assert progress["live_progress"]["phase"] == "completed" and progress["live_progress"]["passed"] == 5
    assert progress["live_progress"]["group_id"] is None and progress["live_progress"]["group_index"] == 0


def test_regroup_context_limit_keeps_completed_drafts_without_dropping_samples(client, settings, monkeypatch):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    original = worker._correction_payload
    def budget(profile_row, inputs, instructions, failure=None):
        if automatic.REGROUP_GUIDANCE in instructions:
            raise ParserVersionError("parser_workbench_context_limit")
        return original(profile_row, inputs, instructions, failure)
    monkeypatch.setattr(worker, "_correction_payload", budget)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 3 and result["groups"][0]["case_ids"] == item["groups"][0]["case_ids"]
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        progress = common._decrypt(client.app.state.crypto, row.result_ciphertext)
    assert row.metadata_json["call_count"] == 3
    assert progress["_auto_state"]["decisions"][-1]["reason"] == "context_budget"


def test_child_context_limit_keeps_successful_parent_available(client, settings, monkeypatch):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    original = worker._correction_payload
    def budget(profile_row, inputs, instructions, failure=None):
        if inputs.get("group", {}).get("group_id", "").startswith("auto_"):
            raise ParserVersionError("parser_workbench_context_limit")
        return original(profile_row, inputs, instructions, failure)
    monkeypatch.setattr(worker, "_correction_payload", budget)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 4 and len(result["groups"]) == 2
    assert next(group for group in result["groups"] if group["group_id"] == "original")["generation_status"] == "generated"
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
    assert progress["live_progress"]["phase"] == "partial"
    assert progress["_auto_state"]["decisions"][-1]["reason"] == "context_budget"


def test_five_children_share_eight_additional_calls_and_unclassified_cases_are_preserved(client, settings, monkeypatch):
    item, calls, pointer = session(client, unique_keys=True, count=30), [], []
    identifier = enqueue(client, item)
    async def complete(profile_row, key, text, instructions, output_model, check):
        value = json.loads(text)
        calls.append(value)
        if output_model is jobs.DiscoveryOutput:
            groups = [{"group_id": f"child{index}", "name": "Separate JSON wrapper", "waf_vendor": "SyntheticVendor",
                "case_ids": [sample["case_id"]], "content_scope": "http_request", "framing": {"kind": "none"}}
                for index, sample in enumerate(value["samples"][:5])]
            return output_model.model_validate({"groups": groups,
                "unclassified_case_ids": [sample["case_id"] for sample in value["samples"][5:]]})
        if value["group"]["group_id"].startswith("auto_"):
            return output_model.model_validate({"invalid": True})
        if not pointer:
            pointer.append("/" + next(iter(json.loads(value["samples"][0]["raw_payload"]))))
        return output_model.model_validate(rule(pointer[0]))
    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 11, "Three initial calls and one regroup, five children, two shared child repairs"
    assert len(result["groups"]) == 6 and result["groups"][0]["generation_status"] == "failed"
    assert {member for group in result["groups"] for member in group["case_ids"]} == set(item["groups"][0]["case_ids"])
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        progress = common._decrypt(client.app.state.crypto, row.result_ciphertext)
    assert row.metadata_json["call_count"] == row.metadata_json["call_limit"] == 11
    assert progress["_auto_state"]["auto_repairs"] == progress["_auto_state"]["initial_repairs"] == 2
    assert progress["live_progress"]["total"] == len(item["groups"][0]["case_ids"])
    assert sum(case["status"] == "pending" for case in progress["live_progress"]["cases"]) == 5


def test_replacement_target_with_no_qualified_residual_is_not_automatically_replaced(client, settings, monkeypatch):
    item, calls = session(client), []
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, item["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["groups"][0]["target_rule_id"] = "synthetic-existing-target"
        common.store_state(row, client.app.state.crypto, state)
        db.commit()
    item = detail(client, item)
    identifier = enqueue(client, item)
    async def complete(profile_row, key, text, instructions, output_model, check):
        calls.append(json.loads(text))
        return output_model.model_validate(rule("/not_observed"))
    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 3 and len(result["groups"]) == 1
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
    assert progress["_auto_state"]["decisions"][-1]["reason"] == "replacement_requires_review"


def test_live_checks_checkpoint_full_case_status_in_batches(client, settings, monkeypatch):
    item, calls, checkpoints = session(client, same_structure=True, count=30), [], []
    identifier = enqueue(client, item)
    original = jobs._persist_progress
    def capture(*args):
        progress = args[-1]
        checkpoints.append(deepcopy(progress.get("live_progress")))
        return original(*args)
    monkeypatch.setattr(jobs, "_persist_progress", capture)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    assert run(client, settings)
    checked = [record for record in checkpoints if record and record["phase"] == "checking"]
    assert {5, 10, 15} <= {record["checked"] for record in checked}
    assert len(checked) < len(item["groups"][0]["case_ids"])
    assert all(record["checked"] == record["passed"] + record["failed"] for record in checked)
    assert all({case["case_id"] for case in record["cases"]} <= set(item["groups"][0]["case_ids"]) for record in checked)
    assert len(calls) == 1


def test_all_failed_parent_is_atomically_replaced_by_two_structural_children(client, settings, monkeypatch):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    async def complete(profile_row, key, text, instructions, output_model, check):
        value = json.loads(text)
        calls.append(value)
        if output_model is jobs.DiscoveryOutput:
            groups = []
            for pointer in ("request", "alternate"):
                members = [sample["case_id"] for sample in value["samples"] if pointer in json.loads(sample["raw_payload"])]
                groups.append({"group_id": pointer, "name": "Separate wrapper", "waf_vendor": "SyntheticVendor",
                    "case_ids": members, "content_scope": "http_request", "framing": {"kind": "none"}})
            return output_model.model_validate({"groups": groups, "unclassified_case_ids": []})
        pointer = "/missing" if value["group"]["group_id"] == "original" else "/" + next(iter(json.loads(value["samples"][0]["raw_payload"])))
        return output_model.model_validate(rule(pointer))
    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 6 and len(result["groups"]) == 2
    assert all(group["group_id"] != "original" and group["generation_status"] == "generated" for group in result["groups"])
    assert {case for group in result["groups"] for case in group["case_ids"]} == set(item["groups"][0]["case_ids"])
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
    assert progress["replaced_group_ids"] == ["original"]
    assert progress["live_progress"]["phase"] == "completed" and progress["live_progress"]["total"] == 5


def test_json_wrapper_and_plain_body_split_after_parser_json_invalid_requires_scope_review(client, settings, monkeypatch):
    item, calls = session(client, plain_bodies=True), []
    identifier = enqueue(client, item)
    async def complete(profile_row, key, text, instructions, output_model, check):
        value = json.loads(text)
        calls.append(value)
        if output_model is jobs.DiscoveryOutput:
            assert all(sample["raw_payload"].startswith("capture body ") for sample in value["samples"])
            return output_model.model_validate({"groups": [{"group_id": "body", "name": "Plain body capture",
                "waf_vendor": "SyntheticVendor", "case_ids": [sample["case_id"] for sample in value["samples"]],
                "content_scope": "body_only", "framing": {"kind": "none"}}], "unclassified_case_ids": []})
        result = rule()
        if value["group"]["group_id"].startswith("auto_"):
            result.update(content_scope="body_only", match={"all": [{"kind": "starts_with", "value": "capture body "}]},
                extract={"kind": "raw_payload"}, capture={"line_endings": "actual", "request_line_whitespace": "strict", "skip_leading_blank_lines": False})
        return output_model.model_validate(result)
    monkeypatch.setattr(worker, "request_completion", complete)
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 5 and len(result["groups"]) == 2
    child = next(group for group in result["groups"] if group["group_id"] != "original")
    assert child["rule"]["content_scope"] == "body_only" and child["generation_status"] == "generated"
    assert child["format_confirmation"]["scope"] is False
    assert result["workflow_summary"]["state"] == "scope_confirmation_required" and not result["workflow_summary"]["can_save"]


@pytest.mark.parametrize("limit,reason", [("groups", "group_limit"), ("rules", "rule_limit")])
def test_regroup_respects_group_and_baseline_union_capacity_without_deleting_rules(client, settings, monkeypatch, limit, reason):
    item, calls = session(client), []
    identifier = enqueue(client, item)
    if limit == "groups":
        monkeypatch.setattr(common, "MAX_GROUPS", 1)
    else:
        monkeypatch.setattr(automatic, "MAX_RULES", 1)
    monkeypatch.setattr(worker, "request_completion", completion(calls))
    assert run(client, settings)
    result = detail(client, item)
    assert len(calls) == 4 and result["groups"][0]["case_ids"] == item["groups"][0]["case_ids"]
    with client.app.state.session_factory() as db:
        progress = common._decrypt(client.app.state.crypto, db.get(ParserWorkbenchJob, identifier).result_ciphertext)
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
    assert progress["_auto_state"]["decisions"][-1]["reason"] == reason


def test_structure_observation_handles_long_whitespace_without_multiline_backtracking():
    padding = "\n " * 32768
    assert automatic.structure_key(padding)[2] is False
    assert automatic._has_request_line(padding + "GET /synthetic HTTP/1.1") is False
    assert automatic._has_request_line("GET /synthetic HTTP/1.1\nHost: fixture.invalid\n\n" + padding) is True
    assert automatic._has_request_line("A" * 65536 + " /synthetic HTTP/1.1") is False


@pytest.mark.parametrize("wrapped", [False, True])
def test_body_delimiters_and_embedded_fake_request_do_not_change_structure(wrapped):
    body = "ordinary application message"
    changed = body + "\n/@/ #015#012\\r\\nGET /fake HTTP/1.1\nHost: body.invalid\n\n"
    encode = (lambda value: json.dumps({"message": value})) if wrapped else (lambda value: value)
    assert automatic.structure_key(encode(body)) == automatic.structure_key(encode(changed))
    fake = "GET /fake HTTP/1.1\nHost: body.invalid\n\nnot an actual request capture"
    assert automatic.structure_key(encode(body), content_scope="body_only") == automatic.structure_key(encode(fake), content_scope="body_only")


@pytest.mark.parametrize("wrapped", [False, True])
def test_only_http_head_separator_changes_partition_key_not_http_body(wrapped):
    head = "POST /submit HTTP/1.1\r\nHost: fixture.invalid\r\nContent-Type: text/plain\r\n\r\n"
    encode = (lambda value: json.dumps({"request": value})) if wrapped else (lambda value: value)
    original = automatic.structure_key(encode(head + "plain body"))
    body_only_change = automatic.structure_key(encode(head + "plain body\n/@/ #015#012\\r\\nGET /body HTTP/1.1\nHost: body.invalid\n\n"))
    stored_head = automatic.structure_key(encode(head.replace("\r\n", "#015#012") + "plain body"))
    lf_head = automatic.structure_key(encode(head.replace("\r\n", "\n") + "plain body"))
    assert original == body_only_change
    assert original != stored_head and original != lf_head and stored_head != lf_head
