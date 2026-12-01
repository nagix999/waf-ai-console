"""Synthetic-only payload normalization workbench tests; no model/network."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest
from sqlalchemy import select

from app.models import AccessAudit, ParserConfiguration, ParserWorkbench, ParserWorkbenchJob, utcnow
from app.parser_rule_schemas_v2 import RuleProposalV2
from app.services import parser_workbench as common, parser_workbench_jobs as jobs
from app.services import parser_workbench_jobs_v2 as jobs2, parser_workbench_v2 as service
from app.services.parser_versions import BASELINE_ID
from test_parser_workbench import PREFIX, login, profile, proposal, run, sources


pytestmark = pytest.mark.usefixtures("legacy_parser_authoring_contracts")


def v2_rule(*, scope="http_request", framing=None):
    return {**proposal(), "schema_version": "parser-rule-proposal-v2", "content_scope": scope,
            "framing": framing or {"kind": "none"}}


def create(client):
    response = client.post(PREFIX + "/sessions", json={"name": "Payload normalization",
        "workbench_version": 2, "source": {"analysis_ids": sources(client)}})
    assert response.status_code == 201, response.text
    return response.json()


def groups(client, session, *, rule=None, confirmed=True, unclassified=None):
    authoring = [c["case_id"] for c in session["cases"] if c["role"] == "authoring"]
    unclassified = unclassified or []
    group = {"group_id": "format1", "name": "JSON request", "waf_vendor": "SyntheticVendor",
        "case_ids": [i for i in authoring if i not in unclassified], "content_scope": (rule or {}).get("content_scope", "http_request"),
        "framing": (rule or {}).get("framing", {"kind": "none"}), "format_confirmation": {"scope": confirmed, "framing": confirmed}}
    if rule:
        group["rule"] = rule
    result = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"],
        "groups": [group] if group["case_ids"] else [], "unclassified_case_ids": unclassified})
    assert result.status_code == 200, result.text
    return result.json()


def preview(client, session):
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    return response.json()


def test_v2_preview_is_authoring_only_and_not_a_model_call(client, monkeypatch):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    async def forbidden(*args, **kwargs):
        pytest.fail("view/preview must never call the model")
    monkeypatch.setattr(jobs, "request_completion", forbidden)
    session = preview(client, session)
    assert session["workbench_version"] == 2 and not session["rules_locked"]
    assert session["preview"]["authoring_only"]
    assert len(session["preview"]["items"]) == session["split_summary"]["authoring_count"]
    for item in session["preview"]["items"]:
        assert item["selected_rule_id"] == session["groups"][0]["rule_id"]
        assert item["proposed_rule_ids"] == [item["selected_rule_id"]]
        assert item["rule_diagnostics"][0]["runtime_eligible"]
        assert item["candidate"]["method"] == "GET"
        assert item["field_states"]["uri"] == "extracted"
    assert all("raw_payload" not in c and "candidate" not in c for c in session["cases"] if c["role"] == "holdout")
    with client.app.state.session_factory() as db:
        assert db.scalar(select(AccessAudit.id).where(AccessAudit.action == "preview_parser_authoring"))


def test_v1_cannot_use_v2_preview_or_expected_states(client):
    from test_parser_workbench import create as create_old
    login(client)
    session = create_old(client)
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
    assert response.status_code == 422
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={"expected_revision": session["revision"],
        "items": [{"case_id": session["cases"][0]["case_id"], "fields": {"method": {"state": "uncollected"}}}]})
    assert response.status_code == 422


def test_v2_does_not_require_discovery_for_manual_format(client):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    assert session["status"] == "generated" and session["jobs"] == []
    assert preview(client, session)["preview"]


def test_unclassified_is_explicit_and_blocks_final_validation(client):
    login(client)
    session = create(client)
    authoring = [c["case_id"] for c in session["cases"] if c["role"] == "authoring"]
    session = groups(client, session, unclassified=authoring)
    assert session["unclassified_case_ids"] == authoring
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 409
    assert not client.get(PREFIX + f"/sessions/{session['id']}").json()["holdout_revealed"]


def test_uncollected_requires_body_scope_confirmation_and_hidden_cases_rejected(client):
    login(client)
    session = groups(client, create(client), rule=v2_rule(), confirmed=True)
    case = next(c for c in session["cases"] if c["role"] == "authoring")
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={"expected_revision": session["revision"],
        "items": [{"case_id": case["case_id"], "fields": {"method": {"state": "uncollected"}}}]})
    assert response.status_code == 422 and response.json()["detail"] == "parser_uncollected_not_confirmed"
    hidden = next(c for c in session["cases"] if c["role"] == "holdout")
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={"expected_revision": session["revision"],
        "items": [{"case_id": hidden["case_id"], "fields": {"body": {"state": "present", "value": "guess"}}}]})
    assert response.status_code == 422 and response.json()["detail"] == "parser_holdout_hidden"


def test_v2_discovery_never_sends_holdout_and_can_leave_unclassified(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session = create(client)
    calls = []
    async def complete(profile, key, text, instructions, output_model, check):
        check()
        document = json.loads(text)
        calls.append(document)
        return jobs2.DiscoveryOutput(groups=[], unclassified_case_ids=[s["case_id"] for s in document["samples"]])
    monkeypatch.setattr(jobs, "request_completion", complete)
    response = client.post(PREFIX + f"/sessions/{session['id']}/discover", json={"expected_revision": session["revision"],
        "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["status"] == "discovered" and after["groups"] == []
    assert len(after["unclassified_case_ids"]) == session["split_summary"]["authoring_count"]
    assert len(calls) == 1 and all(s["case_id"].startswith("c") for s in calls[0]["samples"])
    assert all(c["raw_payload"] not in json.dumps(calls) for c in _frozen(client, session) if c["role"] == "holdout")


def _frozen(client, session):
    with client.app.state.session_factory() as db:
        frozen, _ = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
        return frozen["cases"]


def test_failed_complete_proposals_remain_encrypted_and_audited(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session = groups(client, create(client))
    bad = v2_rule()
    bad["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
    async def complete(profile, key, text, instructions, output_model, check):
        check()
        return RuleProposalV2.model_validate(bad)
    monkeypatch.setattr(jobs, "request_completion", complete)
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={"expected_revision": session["revision"],
        "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["jobs"][0]["status"] == "failed"
    assert after["jobs"][0]["summary"]["call_count"] == 3
    attempt = after["group_attempts"][0]
    assert attempt["status"] == "failed" and len(attempt["attempts"]) == 3
    assert attempt["attempts"][0]["proposal"]["match"] == bad["match"]
    assert after["groups"][0]["generation_status"] == "failed"
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, response.json()["id"])
        assert job.result_ciphertext and "GET " not in job.result_ciphertext
        assert "JSON request" not in json.dumps(job.metadata_json)
    # Independent extraction is visible despite a mismatched prefix.
    after = preview(client, after)
    diagnostic = after["preview"]["items"][0]["rule_diagnostics"][0]
    assert diagnostic["match"]["status"] == "not_matched"
    assert diagnostic["extraction"]["status"] == "success"


def test_candidate_saving_uses_human_confirmed_fields_and_leaves_production(client):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    result = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert result.status_code == 200, result.text
    session = result.json()
    assert session["rules_locked"] and not session["validation_summary"]["ready"]
    items = []
    for case in session["cases"]:
        path = json.loads(case["raw_payload"])["request"].split(" ")[1].split("?")[0]
        items.append({"case_id": case["case_id"], "fields": {"method": {"state": "present", "value": "GET"},
                     "uri": {"state": "present", "value": path}}})
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={"expected_revision": session["revision"], "items": items})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["validation_summary"]["ready"], session["validation_summary"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/save-candidate", json={"expected_revision": session["revision"], "name": "Payload candidate"})
    assert response.status_code == 201, response.text
    session = response.json()
    rule_id = session["groups"][0]["rule_id"]
    detail = client.get(PREFIX + f"/rules/{session['candidate_version_id']}/{rule_id}")
    assert detail.status_code == 200 and detail.json()["rule"]["definition"]["schema_version"] == "parser-rule-proposal-v2"
    assert client.get(PREFIX + "/catalog").json()["normalization_contract"]["schema_version"] == "payload-normalization-v1"
    with client.app.state.session_factory() as db:
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
        assert common.workbench_parser_review_ready(db, session["candidate_version_id"], BASELINE_ID)


def _body_session(client, *, terminal=False):
    identifiers = sources(client)
    from app.models import Analysis
    values = [json.dumps({"message": text}) + ("/@/" if terminal else "") for text in (
        "alpha /@/ remains inside", "beta /@/ remains inside", "gamma /@/ remains inside", "delta /@/ remains inside")]
    with client.app.state.session_factory() as db:
        for identifier, value in zip(identifiers, values):
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(value)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    rule = v2_rule(scope="body_only", framing={"kind": "terminal_marker", "value": "/@/"} if terminal else None)
    rule["match"] = {"all": [{"kind": "starts_with", "value": '{"message":'}]}
    rule["extract"] = {"kind": "raw_payload"}
    return response.json(), rule


@pytest.mark.parametrize("terminal", [True, False])
def test_body_only_and_explicit_framing_keep_internal_literal(client, terminal):
    login(client)
    session, rule = _body_session(client, terminal=terminal)
    session = groups(client, session, rule=rule, confirmed=False)
    session = preview(client, session)
    for item in session["preview"]["items"]:
        diagnostic = item["rule_diagnostics"][0]
        assert diagnostic["extraction"]["status"] == "success"
        assert diagnostic["parsed"]["body"].count("/@/") == 1
        assert diagnostic["parsed"]["method"] is None and diagnostic["parsed"]["uri"] is None
        assert diagnostic["runtime_eligible"] is False
        assert diagnostic["confirmation_required"] == (["scope", "framing"] if terminal else ["scope"])
    session = groups(client, session, rule=rule, confirmed=True)
    session = preview(client, session)
    for item in session["preview"]["items"]:
        assert item["field_states"]["method"] == "uncollected"
        assert item["field_states"]["body"] == "extracted"
        assert item["selected_rule_id"] == session["groups"][0]["rule_id"]
        assert item["candidate"]["body"].count("/@/") == 1
        assert not item["candidate"]["body"].endswith("/@/")


def test_body_only_uses_body_expectation_for_holdout_coverage(client):
    login(client)
    session, rule = _body_session(client)
    session = groups(client, session, rule=rule, confirmed=True)
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    fields = [{"case_id": c["case_id"], "fields": {"body": {"state": "present", "value": c["raw_payload"]},
        "method": {"state": "uncollected"}}} for c in session["cases"]]
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={"expected_revision": session["revision"], "items": fields})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    assert response.json()["validation_summary"]["ready"], response.json()["validation_summary"]
    assert response.json()["validation_summary"]["minimum_holdout_fields_confirmed"]


def test_unconfirmed_body_scope_cannot_expose_holdout_via_validation_api(client):
    login(client)
    session, rule = _body_session(client)
    session = groups(client, session, rule=rule, confirmed=False)
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "parser_format_confirmation_required"
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert not after["rules_locked"] and all("raw_payload" not in c for c in after["cases"] if c["role"] == "holdout")


def test_multipart_text_authoring_keeps_body_and_requires_confirmed_scope_before_candidate(
        client, registered_vllm_target, settings, monkeypatch):
    from app.models import Analysis
    login(client)
    identifiers = sources(client)
    values = [f"------WebKitFormBoundary{suffix}\r\n"
        f"Content-Disposition: form-data; name=\"{name}\"\r\n\r\n"
        f"한글 😀 /@/ {text}\r\n" + "A" * padding + ending
        for suffix, name, text, padding, ending in (
            ("alpha", "junk", "first body", 256, ""),
            ("beta", "message", "second body", 128, "\r\n------WebKitFormBoundarybeta--"),
            ("gamma", "file", "third body", 64, "/@/"),
            ("delta", "note", "fourth body", 32, "\r\n"))]
    with client.app.state.session_factory() as db:
        for identifier, raw in zip(identifiers, values):
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(raw)
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2,
        "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    session = response.json()
    frozen = _frozen(client, session)
    authoring_raw = {c["raw_payload"] for c in frozen if c["role"] == "authoring"}
    holdout_raw = {c["raw_payload"] for c in frozen if c["role"] == "holdout"}
    assert authoring_raw and holdout_raw
    calls = []
    body_rule = v2_rule(scope="body_only")
    body_rule.update(name="Multipart body", match={"all": [
        {"kind": "starts_with", "value": "------WebKitFormBoundary"}]},
        extract={"kind": "raw_payload"}, reason_ko="감싸는 표식 없이 본문만 수집합니다.",
        limitations_ko="HTTP 요청 헤더와 multipart의 완전성은 확인하지 않습니다.")

    async def complete(profile, key, text, instructions, output_model, check):
        check()
        document = json.loads(text)
        calls.append((document, instructions))
        assert {s["raw_payload"] for s in document["samples"]} == authoring_raw
        assert "expected_verdict" not in text and "expectations" not in text
        if output_model is jobs2.DiscoveryOutput:
            assert "JSON이 아닐 수" in instructions and "반복 패딩" in instructions
            return jobs2.DiscoveryOutput(groups=[{"group_id": "multipart", "name": "Multipart body",
                "waf_vendor": "SyntheticVendor", "case_ids": [s["case_id"] for s in document["samples"]],
                "content_scope": "body_only", "framing": {"kind": "none"}}], unclassified_case_ids=[])
        assert "raw_payload 전체" in instructions and "part 헤더" in instructions
        return RuleProposalV2.model_validate(body_rule)

    monkeypatch.setattr(jobs, "request_completion", complete)
    profile_id = profile(client)
    response = client.post(PREFIX + f"/sessions/{session['id']}/discover", json={
        "expected_revision": session["revision"], "profile_id": profile_id, "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    session = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert session["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
    declaration = {k: session["groups"][0][k] for k in (
        "group_id", "name", "waf_vendor", "case_ids", "content_scope", "framing", "format_confirmation")}
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": [declaration]})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={
        "expected_revision": session["revision"], "profile_id": profile_id, "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    session = preview(client, client.get(PREFIX + f"/sessions/{session['id']}").json())
    assert session["groups"][0]["generation_status"] == "generated"
    for item in session["preview"]["items"]:
        diagnostic = item["rule_diagnostics"][0]
        assert diagnostic["parsed"]["body"] in authoring_raw
        assert diagnostic["source"]["valid"] and not diagnostic["runtime_eligible"]
        assert diagnostic["confirmation_required"] == ["scope"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={
        "expected_revision": session["revision"]})
    assert response.status_code == 422 and response.json()["detail"] == "parser_format_confirmation_required"
    assert not client.get(PREFIX + f"/sessions/{session['id']}").json()["holdout_revealed"]

    declaration.update(rule=body_rule, format_confirmation={"scope": True, "framing": False})
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": [declaration]})
    assert response.status_code == 200, response.text
    session = preview(client, response.json())
    for item in session["preview"]["items"]:
        assert item["candidate"]["body"] in authoring_raw
        assert item["field_states"]["method"] == "uncollected"
        assert item["candidate"]["headers"] == {}
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={
        "expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["rules_locked"] and not session["validation_summary"]["ready"]
    assert {c["raw_payload"] for c in session["cases"]} == set(values)
    for case in session["cases"]:
        raw = case["raw_payload"]
        assert case["candidate"]["body"] == raw
        assert case["candidate"]["raw_source_spans"] == {"body": [[0, len(raw)]]}
        assert case["candidate"]["headers"] == {} and case["candidate"]["method"] is None
    fields = [{"case_id": c["case_id"], "fields": {
        "body": {"state": "present", "value": c["raw_payload"]},
        **{field: {"state": "uncollected"} for field in ("method", "uri", "protocol", "headers", "query")}}}
        for c in session["cases"]]
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={
        "expected_revision": session["revision"], "items": fields})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={
        "expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["validation_summary"]["ready"], session["validation_summary"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/save-candidate", json={
        "expected_revision": session["revision"], "name": "Multipart body candidate"})
    assert response.status_code == 201, response.text
    assert len(calls) == 2
    assert all(s["raw_payload"] not in holdout_raw for document, _ in calls for s in document["samples"])
    with client.app.state.session_factory() as db:
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


def test_unknown_is_not_counted_as_absent():
    comparisons = service._compare_fields({"method": None, "normalization": {"field_states": {"method": "needs_confirmation"}}},
                                          {"method": {"state": "absent"}})
    assert comparisons[0]["status"] == "mismatch"


def test_request_path_highlight_does_not_include_query():
    from app.services.http_parser import parse_http_payload
    raw = "GET /path?q=one HTTP/1.1\r\nHost: example.invalid\r\n\r\n"
    parsed = parse_http_payload(raw)
    item = service._compare_fields(parsed, {"uri": {"state": "present", "value": "/path"}})[0]
    assert item["status"] == "match"
    assert [raw[s["start"]:s["end"]] for s in item["source_spans"]] == ["/path"]


def test_body_family_split_keeps_near_duplicates_together():
    a = json.dumps({"message": "alpha 123", "request_id": "e1835861-9b82-4a83-8479-915891fe9912"})
    b = json.dumps({"request_id": "f2835861-9b82-4a83-8479-915891fe9913", "message": "alpha 987"})
    c = json.dumps({"message": "different body", "request_id": "e1835861-9b82-4a83-8479-915891fe9912"})
    assert service._family(a, "V") == service._family(b, "V")
    assert service._family(a, "V") != service._family(c, "V")
    cases = [{"case_id": str(i), "raw_payload": value, "waf_vendor": "V", "internal_only": False}
             for i, value in enumerate((a, a, b, c))]
    service.split_cases(cases)
    assert cases[0]["role"] == cases[1]["role"] == cases[2]["role"]
    assert cases[0]["role"] != cases[3]["role"]


def test_partial_generation_retains_success_and_retry_targets_failed_only(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session = create(client)
    cases = [c for c in session["cases"] if c["role"] == "authoring"]
    assert len(cases) >= 2
    declarations = [{"group_id": f"format{i + 1}", "name": f"Format {i + 1}", "waf_vendor": "SyntheticVendor",
        "case_ids": [c["case_id"] for c in (cases[:1] if i == 0 else cases[1:])], "content_scope": "http_request",
        "framing": {"kind": "none"}, "format_confirmation": {"scope": True, "framing": False}} for i in range(2)]
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    session = response.json()
    calls = []
    retry_success = False
    async def complete(profile, key, text, instructions, output_model, check):
        check()
        group_id = json.loads(text)["group"]["group_id"]
        calls.append(group_id)
        rule = v2_rule()
        if group_id == "format2" and not retry_success:
            rule["match"] = {"all": [{"kind": "starts_with", "value": "GET "}]}
        return RuleProposalV2.model_validate(rule)
    monkeypatch.setattr(jobs, "request_completion", complete)
    profile_id = profile(client)
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={"expected_revision": session["revision"],
        "profile_id": profile_id, "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    session = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert session["jobs"][0]["status"] == "failed", session["jobs"]
    assert [g["generation_status"] for g in session["groups"]] == ["generated", "failed"]
    assert calls == ["format1", "format2", "format2", "format2"]
    first = deepcopy(session["groups"][0])
    retry_success = True
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={"expected_revision": session["revision"],
        "profile_id": profile_id, "internal_data_confirmed": True, "group_ids": ["format2"]})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["groups"][0] == first
    assert calls[-1] == "format2" and calls.count("format1") == 1
    assert after["jobs"][0]["status"] == "completed", after["jobs"]


def test_ambiguous_combined_rules_cannot_qualify_via_successful_fallback(client):
    from app.models import Analysis
    login(client)
    identifiers = sources(client)
    with client.app.state.session_factory() as db:
        for i, identifier in enumerate(identifiers):
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(
                f"GET /case{i} HTTP/1.1\r\nHost: example.invalid\r\n\r\n")
        db.commit()
    # Different meaningful paths, not number-only variations in one family.
    with client.app.state.session_factory() as db:
        for path, identifier in zip(("alpha", "beta", "gamma", "delta"), identifiers):
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(
                f"GET /{path} HTTP/1.1\r\nHost: example.invalid\r\n\r\n")
        db.commit()
    response = client.post(PREFIX + "/sessions", json={"workbench_version": 2, "source": {"analysis_ids": identifiers}})
    assert response.status_code == 201, response.text
    session = response.json()
    authoring = [c["case_id"] for c in session["cases"] if c["role"] == "authoring"]
    declarations = []
    for index, scope in enumerate(("http_request", "body_only")):
        rule = v2_rule(scope=scope)
        rule.update(match={"all": [{"kind": "starts_with", "value": "GET "}]}, extract={"kind": "raw_payload"})
        declarations.append({"group_id": f"format{index}", "name": scope, "waf_vendor": "SyntheticVendor",
            "case_ids": authoring[:1] if index == 0 else authoring[1:], "content_scope": scope,
            "framing": {"kind": "none"}, "format_confirmation": {"scope": True, "framing": False}, "rule": rule})
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert all(c["candidate"]["capture_selection"]["status"] == "generic_fallback" for c in session["cases"])
    items = [{"case_id": c["case_id"], "fields": {"method": {"state": "present", "value": "GET"},
        "uri": {"state": "present", "value": c["candidate"]["uri"]}, "body": {"state": "present", "value": ""}}}
        for c in session["cases"]]
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={"expected_revision": session["revision"], "items": items})
    assert response.status_code == 200, response.text
    session = response.json()
    assert all(c.get("candidate") for c in session["cases"]), "expectation edits must retain extraction cache"
    assert session["validation_summary"] is None
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    summary = response.json()["validation_summary"]
    assert not summary["ready"] and summary["authoring_unqualified_count"] > 0 and summary["holdout_rule_count"] == 0


def _stale_job(client, *, kind="generate", two_groups=False):
    session = create(client)
    if two_groups:
        authoring = [c["case_id"] for c in session["cases"] if c["role"] == "authoring"]
        declarations = [{"group_id": f"format{i + 1}", "name": f"Format {i + 1}", "waf_vendor": "SyntheticVendor",
            "case_ids": authoring[:1] if i == 0 else authoring[1:], "content_scope": "http_request",
            "framing": {"kind": "none"}, "format_confirmation": {"scope": True, "framing": False}} for i in range(2)]
        response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={"expected_revision": session["revision"], "groups": declarations})
        assert response.status_code == 200, response.text
        session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/{kind}", json={"expected_revision": session["revision"],
        "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    identifier = response.json()["id"]
    assert jobs._claim(client.app.state.engine, "stale", 60) == identifier
    jobs._reserve_call(client.app.state.engine, identifier, "stale")
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, identifier)
        request = json.loads(client.app.state.crypto.decrypt_text(job.request_ciphertext))
    return session, identifier, request


def _expire(client, identifier):
    with client.app.state.session_factory() as db:
        db.get(ParserWorkbenchJob, identifier).lease_expires_at = utcnow() - timedelta(seconds=1)
        db.commit()


def test_resume_skips_completed_group_and_recomputes_failed_flag(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session, identifier, document = _stale_job(client, two_groups=True)
    first = {**document["groups"][0], "rule": v2_rule(), "generation_status": "generated"}
    progress = {"schema_version": "parser-workbench-result-v2", "kind": "rule_generation", "groups": [first],
        "group_attempts": [{"group_id": "format1", "status": "generated", "attempts": [{"attempt": 1,
            "stage": "authoring", "code": "ok", "proposal": v2_rule(), "failed_sample_ids": []}]}],
        "unclassified_case_ids": [], "failed": True, "request_hash": common.digest(document)}
    jobs2._persist_progress(client.app.state.engine, client.app.state.crypto, identifier, "stale", progress)
    _expire(client, identifier)
    calls = []
    async def complete(profile, key, text, instructions, output_model, check):
        check()
        calls.append(json.loads(text)["group"]["group_id"])
        return RuleProposalV2.model_validate(v2_rule())
    monkeypatch.setattr(jobs, "request_completion", complete)
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert calls == ["format2"]
    assert after["jobs"][0]["status"] == "completed", after["jobs"]
    assert after["jobs"][0]["summary"]["call_count"] == 2
    assert {g["generation_status"] for g in after["groups"]} == {"generated"}


def test_resume_reuses_completed_discovery_without_model_call(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session, identifier, document = _stale_job(client, kind="discover")
    progress = {"schema_version": "parser-workbench-result-v2", "kind": "format_discovery", "groups": [],
        "group_attempts": [], "unclassified_case_ids": list(document["case_map"].values()),
        "failed": False, "requires_confirmation": True, "request_hash": common.digest(document)}
    jobs2._persist_progress(client.app.state.engine, client.app.state.crypto, identifier, "stale", progress)
    _expire(client, identifier)
    async def forbidden(*args, **kwargs):
        pytest.fail("a completed frozen discovery must not be regenerated")
    monkeypatch.setattr(jobs, "request_completion", forbidden)
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["jobs"][0]["status"] == "completed"
    assert after["jobs"][0]["summary"]["call_count"] == 1
    assert after["unclassified_case_ids"] == progress["unclassified_case_ids"]


def test_resume_progress_request_hash_mismatch_fails_closed(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session, identifier, document = _stale_job(client, kind="discover")
    progress = {"schema_version": "parser-workbench-result-v2", "kind": "format_discovery", "groups": [],
        "group_attempts": [], "unclassified_case_ids": [], "failed": False, "request_hash": "0" * 64}
    jobs2._persist_progress(client.app.state.engine, client.app.state.crypto, identifier, "stale", progress)
    _expire(client, identifier)
    async def forbidden(*args, **kwargs):
        pytest.fail("mismatched progress must not send data to a model")
    monkeypatch.setattr(jobs, "request_completion", forbidden)
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["jobs"][0]["status"] == "failed"
    assert after["jobs"][0]["error_code"] == "parser_workbench_frozen_request_mismatch"
    assert after["jobs"][0]["summary"]["call_count"] == 1
    with client.app.state.session_factory() as db:
        assert db.get(ParserWorkbenchJob, identifier).result_ciphertext
