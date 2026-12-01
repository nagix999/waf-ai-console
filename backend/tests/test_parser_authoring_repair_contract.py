"""New correction and explicit partial drafts; no live model or operational data."""
from copy import deepcopy
import json

import pytest

from app.models import ParserWorkbenchJob
from app.services import parser_auto_authoring as automatic
from app.services import parser_http_drafts as previous
from app.services import parser_http_drafts_v2 as compiler
from app.services import parser_workbench as common, parser_workbench_jobs as worker
from app.services import parser_workbench_jobs_v2 as jobs
from app.services.parser_versions import ParserVersionError
from test_parser_authoring_match_contract import proposal
from test_parser_code_first_authoring import create, detail, documents, enqueue
from test_parser_workbench import PREFIX, run

pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_parser_code_first_contract")


@pytest.fixture(autouse=True)
def deterministic_budget(monkeypatch):
    from app.services import parser_authoring_guidance, parser_rule_engine
    class Budget:
        def check(self):
            pass
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)


@pytest.mark.parametrize("separator", ["\r\n", r"\r\n", "#015#012"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_explicit_partial_http_uses_code_with_no_provider_attempt(client, settings, monkeypatch, separator, wrapped):
    session = create(client, scope="http_partial", separator=separator, wrapped=wrapped, complete_head=False)
    identifier = enqueue(client, session)
    async def forbidden(*_args, **_kwargs):
        pytest.fail("Source-verified partial HTTP must not call a model")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert request["rule_contract_version"] == 9 and request["code_first_policy"] == automatic.CODE_FIRST_POLICY_V2
    assert status == "completed" and metadata["call_count"] == 0
    assert result["groups"][0]["content_scope"] == "http_partial"
    assert result["group_attempts"][0]["calls"] == []
    assert result["group_attempts"][0]["attempts"][0]["attempt"] is None
    assert result["live_progress"]["passed"] == len(session["groups"][0]["case_ids"])
    assert all("headers_terminator_missing" in row["warning_codes"] for row in result["live_progress"]["cases"])
    current = detail(client, session)
    preview = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": current["revision"]})
    assert preview.status_code == 200
    for case in preview.json()["cases"]:
        if case["role"] == "authoring":
            parsed = case["rule_diagnostics"][0]["parsed"]
            assert parsed["protocol"] == "HTTP/1.1"
            assert parsed["normalization"]["field_states"]["body"] == "needs_confirmation"


def test_dedicated_match_repair_keeps_actual_model_output_and_server_preservation_separate(client, settings, monkeypatch):
    session, sent = create(client), []
    identifier = enqueue(client, session)
    monkeypatch.setattr(previous, "compile_http_draft", lambda *_args: None)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        value = proposal(conflicting=len(sent) == 1)
        if len(sent) > 1:
            value["content_scope"] = "body_only"
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 2
    final = result["groups"][0]["rule"]
    last = result["group_attempts"][0]["attempts"][-1]
    assert final["content_scope"] == last["proposal"]["content_scope"] == "http_request"
    assert last["model_proposal"]["content_scope"] == "body_only"
    assert set(last["server_preserved_fields"]) == {"extract", "capture", "content_scope", "framing"}
    assert final["match"] == last["model_proposal"]["match"] == proposal()["match"]
    assert "model_proposal" not in json.dumps(metadata) and "match_repair_plan" not in json.dumps(metadata)


def test_rejected_partial_code_draft_still_sends_every_original_to_existing_model_fallback(client, settings, monkeypatch):
    session, sent = create(client, scope="http_partial", complete_head=False), []
    identifier = enqueue(client, session)
    bad = proposal()
    bad["content_scope"] = "http_partial"
    bad["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
    monkeypatch.setattr(compiler, "compile_http_draft_v2", lambda *_args: {"proposal": deepcopy(bad)})
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        value = proposal()
        value["content_scope"] = "http_partial"
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 1
    assert sent[0]["samples"] == request["samples"]
    record = result["group_attempts"][0]
    assert record["code_draft_outcome"] == "rejected" and record["proposal_source"] == "model"
    assert record["attempts"][0]["attempt"] is None and record["attempts"][1]["attempt"] == 1
    assert result["live_progress"]["passed"] == len(request["samples"])


@pytest.mark.parametrize("wrapped", [False, True])
def test_sparse_stored_header_fallback_preserves_raw_and_json_inputs(client, settings, monkeypatch, wrapped):
    session, sent = create(client, scope="http_partial", separator="#015#012", wrapped=wrapped,
        complete_head=False, header_fields=1), []
    identifier = enqueue(client, session)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        value = proposal()
        value["content_scope"] = "http_partial"
        value["framing"] = {"kind": "capture_layout", "line_separator": "#015#012", "terminal_marker": None}
        if wrapped:
            value["match"] = {"all": [{"kind": "json_string_exists", "json_pointer": "/capture"}]}
            value["extract"] = {"kind": "json_string", "json_pointer": "/capture"}
        return output_model.model_validate(value)
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    request, result, metadata, status, _ = documents(client, session, identifier)
    assert status == "completed" and metadata["call_count"] == len(sent) == 1
    assert sent[0]["samples"] == request["samples"]
    assert result["group_attempts"][0]["code_draft_outcome"] == "not_applicable"
    assert result["groups"][0]["proposal_source"] == "model"
    assert result["groups"][0]["format_confirmation"]["framing"] is False


@pytest.mark.parametrize("change", ["missing_repair", "unknown_repair", "older_compiler"])
def test_new_contract_rejects_unfrozen_repair_and_compiler_policies_before_local_adoption(client, settings, monkeypatch, change):
    session = create(client, scope="http_partial", complete_head=False)
    identifier = enqueue(client, session)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        request = common._decrypt(client.app.state.crypto, row.request_ciphertext)
        if change == "missing_repair":
            request.pop("match_repair_policy")
        elif change == "unknown_repair":
            request["match_repair_policy"]["version"] = "unrecognized"
        else:
            request["code_first_policy"] = deepcopy(automatic.CODE_FIRST_POLICY)
        row.request_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(request))
        db.commit()
    async def forbidden(*_args, **_kwargs):
        pytest.fail("A changed policy cannot reserve a model call")
    monkeypatch.setattr(worker, "request_completion", forbidden)
    assert run(client, settings)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        assert row.status == "failed" and row.error_code == "parser_workbench_frozen_request_mismatch"
        assert row.metadata_json["call_count"] == 0


@pytest.mark.parametrize("tamper", [False, True])
def test_match_repair_checkpoint_resumes_without_new_local_work_or_extra_repair_budget(client, settings, monkeypatch, tamper):
    session, sent, interrupted = create(client), [], []
    identifier = enqueue(client, session)
    monkeypatch.setattr(previous, "compile_http_draft", lambda *_args: None)
    original = jobs._persist_progress
    def checkpoint(*args):
        original(*args)
        result = args[-1]
        records = result.get("group_attempts", [])
        if records and records[0].get("_match_repair_plan") and not interrupted:
            interrupted.append(True)
            raise ParserVersionError("parser_workbench_lease_lost")
    monkeypatch.setattr(jobs, "_persist_progress", checkpoint)
    async def completion(profile, key, text, instructions, output_model, check):
        check(); sent.append(json.loads(text))
        return output_model.model_validate(proposal(conflicting=len(sent) == 1))
    monkeypatch.setattr(worker, "request_completion", completion)
    assert run(client, settings)
    _, first, metadata, _, _ = documents(client, session, identifier)
    assert metadata["call_count"] == len(sent) == 1 and first["_auto_state"]["initial_repairs"] == 1
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbenchJob, identifier)
        if tamper:
            result = common._decrypt(client.app.state.crypto, row.result_ciphertext)
            result["group_attempts"][0]["_match_repair_plan"]["context_hash"] = "changed"
            row.result_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(result))
        row.status, row.error_code, row.completed_at = "pending", None, None
        db.commit()
    monkeypatch.setattr(compiler, "common_http_match_hint", lambda *_args: pytest.fail("Saved repair context must be reused"))
    assert run(client, settings)
    _, result, metadata, status, _ = documents(client, session, identifier)
    if tamper:
        assert status == "failed" and metadata["call_count"] == len(sent) == 1
    else:
        assert status == "completed" and metadata["call_count"] == len(sent) == 2
        assert result["_auto_state"]["initial_repairs"] == 1
