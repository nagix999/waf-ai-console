"""Whole-group edits preserve unchanged generated/rejected work in encryption."""
from copy import deepcopy

import pytest

from app.models import ParserWorkbench
from app.services import parser_workbench as common
from app.services.parser_workbench_v2 import _preserve_group_generation
from test_parser_workbench import PREFIX, login
from test_parser_workbench_selection import _mixed, _select, _select_response


def _state(client, session):
    with client.app.state.session_factory() as db:
        _, state = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
    return state


def _body_failure(client, *, with_proposal):
    session = _select(client, _mixed(client, body_rule=True))
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["groups"][0].update(generation_status="generated", generation_notes=["prepared"])
        body = state["groups"][1]
        framing = {"kind": "capture_layout", "line_separator": None, "terminal_marker": "/@/"}
        body.update(content_scope="body_only", framing=framing, generation_status="failed",
            generation_notes=["rejected authoring proposal"], generation_error="parser_authoring_not_qualified")
        if with_proposal:
            body["rule"].update(schema_version="parser-rule-proposal-v3", framing=framing)
        else:
            body.pop("rule")
        state["group_attempts"] = [{"group_id": "body", "status": "failed", "attempts": []}]
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        db.commit()
    return client.get(PREFIX + f"/sessions/{session['id']}").json()


def _declarations(session):
    keys = {"group_id", "name", "waf_vendor", "case_ids", "target_rule_id", "content_scope", "framing", "format_confirmation"}
    return [{key: deepcopy(value) for key, value in group.items() if key in keys}
        | ({"rule": deepcopy(group["rule"])} if group.get("rule") and group.get("generation_status") != "failed" else {})
        for group in session["groups"]]


@pytest.mark.parametrize("with_proposal", [False, True])
def test_editing_another_group_keeps_rejected_draft_failure_and_approved_body_declaration(client, with_proposal):
    login(client)
    session = _body_failure(client, with_proposal=with_proposal)
    before = _state(client, session)
    declarations = _declarations(session)
    declarations[0]["name"] = "Renamed HTTP group"
    declarations[0]["rule"]["name"] = "Edited HTTP parser"
    declarations[0]["format_confirmation"] = {"scope": False, "framing": False}
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations,
        "unclassified_case_ids": session["unclassified_case_ids"]})
    assert response.status_code == 200, response.text
    updated = response.json()
    after = _state(client, updated)
    assert after["groups"][1] == before["groups"][1]
    assert "generation_status" not in after["groups"][0]
    assert "generation_notes" not in after["groups"][0]
    assert after["groups"][0]["format_confirmation"] == {"scope": False, "framing": False}
    assert after["group_attempts"] == before["group_attempts"]
    assert updated["selected_group_ids"] == ["http"]
    assert updated["generation_summary"] == {"prepared": 1, "failed": 1, "pending": 0, "total": 2, "outcome": "partial"}
    assert updated["status"] == "groups_confirmed" and not updated["holdout_revealed"]
    refused = _select_response(client, updated, ["body"])
    assert refused.status_code == 409 and refused.json()["detail"] == "parser_generated_rules_required"


def test_a_group_name_change_preserves_prepared_status_and_unchanged_confirmations(client):
    login(client)
    session = _body_failure(client, with_proposal=True)
    before = _state(client, session)
    declarations = _declarations(session)
    declarations[0]["name"] = "Human readable group name"
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    after = _state(client, response.json())
    assert {key: value for key, value in after["groups"][0].items() if key != "name"} == {
        key: value for key, value in before["groups"][0].items() if key != "name"}
    assert after["groups"][1] == before["groups"][1]


def test_explicitly_correcting_a_rejected_rule_does_not_inherit_failure_or_old_generation_notes(client):
    login(client)
    session = _body_failure(client, with_proposal=True)
    declarations = _declarations(session)
    declarations[1]["rule"] = {**session["groups"][1]["rule"], "name": "Manually corrected body rule"}
    declarations[1]["format_confirmation"] = {"scope": False, "framing": False}
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    body = response.json()["groups"][1]
    assert body["rule"]["name"] == "Manually corrected body rule"
    assert not any(key in body for key in ("generation_status", "generation_error", "generation_notes"))
    assert body["format_confirmation"] == {"scope": False, "framing": False}
    assert not response.json()["holdout_revealed"]


@pytest.mark.parametrize("changed", [
    {"case_ids": ["different-case"]}, {"waf_vendor": "DifferentVendor"},
    {"target_rule_id": "different-rule"}, {"content_scope": "http_partial"},
    {"framing": {"kind": "terminal_marker", "value": "END"}},
    {"format_confirmation": {"scope": False, "framing": True}},
    {"rule": {"schema_version": "explicit-changed-proposal"}},
])
def test_generation_progress_is_not_carried_across_changed_declarations(changed):
    prior = {"case_ids": ["one"], "waf_vendor": "Vendor", "content_scope": "body_only",
        "framing": {"kind": "none"}, "format_confirmation": {"scope": True, "framing": True},
        "generation_status": "failed", "generation_notes": ["earlier result"]}
    group = {key: deepcopy(value) for key, value in prior.items() if not key.startswith("generation_")}
    group.update(changed)
    _preserve_group_generation(group, prior)
    assert "generation_status" not in group and "generation_notes" not in group


def test_omitting_a_successful_rule_does_not_resurrect_it_or_its_generated_status():
    prior = {"rule": {"schema_version": "unused-synthetic"}, "generation_status": "generated"}
    group = {}
    _preserve_group_generation(group, prior)
    assert group == {}
