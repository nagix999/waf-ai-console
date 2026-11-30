"""Revision-bound inline review without replacing encrypted group state.

Synthetic samples only; these tests do not call a model or activate Production.
"""
from copy import deepcopy

import pytest
from sqlalchemy import select

from app.models import AccessAudit, ParserConfiguration, ParserWorkbench
from app.services import parser_workbench as common
from app.services.parser_versions import BASELINE_ID
from test_parser_capture_layout_versions import layout_bundle
from test_parser_capture_layout_workbench import create as create_layout
from test_parser_workbench import PREFIX, create as create_v1, login, profile, proposal
from test_parser_workbench_selection import _mixed, _select, _validate
from test_parser_workbench_v2 import create, groups, preview, v2_rule


def _url(session, group_id="http"):
    return PREFIX + f"/sessions/{session['id']}/groups/{group_id}/confirmation"


def _confirm(client, session, group_id="http", **confirmation):
    return client.post(_url(session, group_id), json={"expected_revision": session["revision"],
        "scope": confirmation.get("scope", True), "framing": confirmation.get("framing", False)})


def _stored(client, session):
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        return state, deepcopy(row.metadata_json), row.status


def test_inline_confirmation_is_admin_only_no_store_and_audited(client, service_headers):
    unknown = {"id": "synthetic", "revision": 1}
    assert _confirm(client, unknown).status_code == 401
    assert client.post(_url(unknown), json={"expected_revision": 1, "scope": True,
        "framing": True}, headers=service_headers).status_code == 403
    login(client)
    session = _mixed(client)
    response = _confirm(client, session)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["revision"] == session["revision"] + 1
    with client.app.state.session_factory() as db:
        assert db.scalar(select(AccessAudit.id).where(AccessAudit.action == "confirm_parser_group"))
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


def test_inline_confirmation_preserves_other_groups_rules_progress_selection_and_answers(client):
    login(client)
    session = _select(client, _mixed(client, body_rule=True), ("http", "body"))
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["groups"][0]["generation_status"] = "succeeded"
        state["groups"][0]["generation_notes"] = ["bounded synthetic progress"]
        state["group_attempts"] = [{"group_id": "body", "status": "succeeded"}]
        state["expectations"] = [{"case_id": state["groups"][0]["case_ids"][0],
            "fields": {"method": {"state": "present", "value": "GET"}}, "confirmed_by": "admin"}]
        state.update(preview={"synthetic": True}, validation={"summary": {"ready": True}},
                     inspection_cache=[{"synthetic": True}])
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        row.metadata_json = {**row.metadata_json, "validation_ready": True}
        db.commit()
    before, metadata, status = _stored(client, session)
    response = _confirm(client, session, scope=False, framing=False)
    assert response.status_code == 200, response.text
    updated = response.json()
    after, updated_metadata, updated_status = _stored(client, updated)
    assert updated_status == status
    assert after["groups"][1] == before["groups"][1]
    assert {k: v for k, v in after["groups"][0].items() if k != "format_confirmation"} == {
        k: v for k, v in before["groups"][0].items() if k != "format_confirmation"}
    assert after["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
    for key in ("selected_group_ids", "expectations", "group_attempts", "unclassified_case_ids"):
        assert after[key] == before[key]
    assert after["preview"] is after["validation"] is after["inspection_cache"] is None
    assert updated_metadata == {**metadata, "validation_ready": False}
    assert not updated["holdout_revealed"]


def test_unchanged_inline_confirmation_is_a_noop_and_keeps_preview(client):
    login(client)
    session = preview(client, groups(client, create(client), rule=v2_rule()))
    before = _stored(client, session)
    response = _confirm(client, session, "format1", scope=True, framing=True)
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == session["revision"]
    assert _stored(client, session) == before


def test_inline_confirmation_rejects_stale_revision_unknown_and_legacy_sessions(client):
    login(client)
    session = _mixed(client)
    updated = _confirm(client, session).json()
    stale = _confirm(client, session)
    assert stale.status_code == 409 and stale.json()["detail"] == "parser_workbench_revision_conflict"
    missing = _confirm(client, updated, "unknown")
    assert missing.status_code == 404 and missing.json()["detail"] == "parser_group_not_found"
    legacy = _confirm(client, create_v1(client))
    assert legacy.status_code == 422 and legacy.json()["detail"] == "parser_workbench_version_mismatch"


def test_inline_confirmation_cannot_reopen_locked_holdout_or_modify_selection(client):
    login(client)
    session = _validate(client, _select(client, _mixed(client)))
    assert session["rules_locked"] and session["holdout_revealed"]
    before = _stored(client, session)
    response = _confirm(client, session)
    assert response.status_code == 409 and response.json()["detail"] == "parser_holdout_rules_locked"
    assert _stored(client, session) == before


def test_inline_confirmation_rejects_active_jobs_without_a_model_call(client, registered_vllm_target):
    login(client)
    session = _mixed(client)
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={
        "expected_revision": session["revision"], "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    session = client.get(PREFIX + f"/sessions/{session['id']}").json()
    before = _stored(client, session)
    response = _confirm(client, session)
    assert response.status_code == 409 and response.json()["detail"] == "parser_workbench_job_in_progress"
    assert _stored(client, session) == before


@pytest.mark.parametrize("failure", ["missing_rule", "failed_rule", "unconfirmed_groups"])
def test_inline_confirmation_never_approves_unprepared_groups(client, failure):
    login(client)
    session = _mixed(client, body_rule=True)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        if failure == "missing_rule":
            state["groups"][0].pop("rule")
        elif failure == "failed_rule":
            state["groups"][0]["generation_status"] = "failed"
        else:
            state["groups_confirmed"] = False
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        db.commit()
    before = _stored(client, session)
    response = _confirm(client, session)
    assert response.status_code == 409 and response.json()["detail"] == "parser_generated_rules_required"
    assert _stored(client, session) == before


@pytest.mark.parametrize("change", [
    {"scope": 1}, {"framing": "true"}, {"expected_revision": True},
    {"scope": None}, {"rule": {}}, {"content_scope": "body_only"},
    {"framing": {"kind": "none"}},
])
def test_inline_confirmation_schema_does_not_accept_rule_edits_or_coerced_approval(client, change):
    login(client)
    session = _mixed(client)
    before = _stored(client, session)
    payload = {"expected_revision": session["revision"], "scope": True, "framing": True, **change}
    response = client.post(_url(session), json=payload)
    assert response.status_code == 422, response.text
    assert _stored(client, session) == before


def test_inline_scope_approval_does_not_auto_confirm_extraction_answers(client):
    login(client)
    session = _mixed(client, body_rule=True)
    session = _confirm(client, session, "body", scope=False, framing=False).json()
    response = _confirm(client, session, "body", scope=True, framing=False)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["expectations"] == []
    assert updated["groups"][0] == session["groups"][0]
    assert not updated["holdout_revealed"]
    body_case = next(case for case in updated["cases"] if case["role"] == "authoring"
        and case["case_id"] in updated["groups"][1]["case_ids"])
    # This is a separate explicit human action; all fields fit one transaction.
    expected = client.put(PREFIX + f"/sessions/{updated['id']}/expectations", json={
        "expected_revision": updated["revision"], "items": [{"case_id": body_case["case_id"], "fields": {
            "body": {"state": "present", "value": body_case["raw_payload"]},
            "method": {"state": "uncollected"}, "uri": {"state": "uncollected"},
            "protocol": {"state": "uncollected"}, "headers": {"state": "uncollected"},
            "query": {"state": "uncollected"}}}]})
    assert expected.status_code == 200, expected.text
    answer = expected.json()["expectations"][0]
    assert answer["confirmed_by"] == "admin" and len(answer["fields"]) == 6
    assert not expected.json()["holdout_revealed"]


def test_inline_layout_confirmation_needs_a_fresh_preview_and_keeps_holdout_hidden(client):
    login(client)
    rule = deepcopy(layout_bundle()["rules"][0]["definition"])
    session = preview(client, groups(client, create_layout(client), rule=rule, confirmed=False))
    diagnostic = session["preview"]["items"][0]["rule_diagnostics"][0]
    assert diagnostic["confirmation_required"] == ["framing"]
    assert diagnostic["runtime_eligible"] is False
    response = _confirm(client, session, "format1", scope=False, framing=True)
    assert response.status_code == 200, response.text
    approved = response.json()
    assert approved["preview"] is None and approved["expectations"] == []
    inspected = preview(client, approved)
    for item in inspected["preview"]["items"]:
        diagnostic = item["rule_diagnostics"][0]
        assert diagnostic["runtime_eligible"] is True
        assert diagnostic["confirmation_required"] == []
        assert item["candidate"]["body"] == ""
    assert not inspected["rules_locked"] and not inspected["holdout_revealed"]
    assert all("raw_payload" not in case for case in inspected["cases"] if case["role"] == "holdout")


@pytest.mark.parametrize("contract", ["unknown-rule-contract", "parser-rule-proposal-v1"])
def test_inline_review_does_not_approve_an_unsupported_stored_group_rule_contract(client, contract):
    login(client)
    session = _mixed(client)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        if contract == "parser-rule-proposal-v1":
            state["groups"][0]["rule"] = proposal()
        else:
            state["groups"][0]["rule"]["schema_version"] = contract
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        db.commit()
    before = _stored(client, session)
    response = _confirm(client, session)
    assert response.status_code == 409 and response.json()["detail"] == "parser_stored_data_invalid"
    assert _stored(client, session) == before
