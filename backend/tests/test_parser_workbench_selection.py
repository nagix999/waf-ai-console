"""Synthetic-only partial parser selection and promotion safety regression tests.

No real provider, operational database, deployment or public API mutation is used.
"""
from copy import deepcopy
import json

import pytest
from sqlalchemy import select

from app.models import AccessAudit, Analysis, ParserConfiguration, ParserVersion, ParserWorkbench
from app.parser_rule_schemas_v2 import RuleProposalV2
from app.services import parser_workbench as common, parser_workbench_jobs as jobs
from app.services import parser_workbench_v2 as service
from app.services.parser_rule_versions_v3 import create_rule_bundle_version
from app.services.parser_rule_versions_v4 import read_any_rule_bundle
from app.services.parser_versions import BASELINE_ID
from test_parser_workbench import PREFIX, login, profile, run, sources
from test_parser_workbench_v2 import create, groups, v2_rule


pytestmark = pytest.mark.usefixtures("legacy_parser_authoring_contracts")


def _frozen(client, session):
    with client.app.state.session_factory() as db:
        frozen, _ = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
    return frozen["cases"]


def _rule_body():
    rule = v2_rule(scope="body_only")
    rule.update(match={"all": [{"kind": "starts_with", "value": '{"message":'}]},
                extract={"kind": "raw_payload"})
    return rule


def _mixed(client, *, body_rule=False, http_rule=True, baseline_id=None, unclassified=False):
    names = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota")
    identifiers = sources(client, paths=tuple(f"/{name}" for name in names) * 2)
    with client.app.state.session_factory() as db:
        for name, identifier in zip(names, identifiers[len(names):]):
            db.get(Analysis, identifier).payload_ciphertext = client.app.state.crypto.encrypt_text(
                json.dumps({"message": f"Synthetic {name} /@/ remains a literal"}))
        db.commit()
    payload = {"name": "Partial synthetic parser", "workbench_version": 2,
               "source": {"analysis_ids": identifiers}}
    if baseline_id:
        payload["baseline_version_id"] = baseline_id
    response = client.post(PREFIX + "/sessions", json=payload)
    assert response.status_code == 201, response.text
    session = response.json()
    cases = _frozen(client, session)
    declarations, unclassified_ids = [], []
    for gid, key, scope, rule in (("http", "request", "http_request", v2_rule() if http_rule else None),
                                  ("body", "message", "body_only", _rule_body() if body_rule else None)):
        matching = [case for case in cases if key in json.loads(case["raw_payload"])]
        assert {case["role"] for case in matching} == {"authoring", "holdout"}
        members = [case["case_id"] for case in matching if case["role"] == "authoring"]
        if unclassified and gid == "body":
            unclassified_ids = members
            continue
        declaration = {"group_id": gid, "name": "JSON HTTP" if gid == "http" else "Body text",
            "waf_vendor": "SyntheticVendor", "case_ids": members, "content_scope": scope,
            "framing": {"kind": "none"}, "format_confirmation": {"scope": True, "framing": True}}
        if rule:
            declaration["rule"] = rule
        declarations.append(declaration)
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations,
        "unclassified_case_ids": unclassified_ids})
    assert response.status_code == 200, response.text
    return response.json()


def _select_response(client, session, selected):
    return client.post(PREFIX + f"/sessions/{session['id']}/selection", json={
        "expected_revision": session["revision"], "selected_group_ids": selected})


def _select(client, session, selected=("http",)):
    response = _select_response(client, session, list(selected))
    assert response.status_code == 200, response.text
    return response.json()


def _validate(client, session):
    response = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={
        "expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    return response.json()


def _expected(client, session, *, wrong_http=False, include_holdout=True, include_body=False):
    items = []
    for case in _frozen(client, session):
        if case["role"] == "holdout" and not include_holdout:
            continue
        document = json.loads(case["raw_payload"])
        if "request" in document:
            path = document["request"].split(" ")[1].split("?")[0]
            fields = {"method": {"state": "present", "value": "GET"},
                      "uri": {"state": "present", "value": "/wrong" if wrong_http else path}}
        elif include_body:
            fields = {"body": {"state": "present", "value": case["raw_payload"]}}
        else:
            continue
        items.append({"case_id": case["case_id"], "fields": fields})
    response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={
        "expected_revision": session["revision"], "items": items})
    assert response.status_code == 200, response.text
    return response.json()


def _save(client, session, scope="authoring", name="Synthetic reviewed draft"):
    return client.post(PREFIX + f"/sessions/{session['id']}/save-candidate?view=summary", json={
        "expected_revision": session["revision"], "name": name, "review_scope": scope})


def test_test_only_save_checks_authoring_without_opening_holdout_and_reuses_candidate(client, monkeypatch):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    assert not session["workflow_summary"]["can_save_authoring"]
    blocker = session["workflow_summary"]["authoring_blockers"][0]
    assert blocker["code"] == "authoring_fields_unconfirmed" and blocker["field"] == "method"
    assert next(case["role"] for case in session["cases"] if case["case_id"] == blocker["case_id"]) == "authoring"
    refused = _save(client, session)
    assert refused.status_code == 409 and refused.json()["detail"] == "parser_workbench_authoring_review_required"
    session = _expected(client, session, include_holdout=False)
    assert session["workflow_summary"]["can_save_authoring"]
    materialize = common.materialize_cases
    with monkeypatch.context() as patch:
        def authoring_only(row, crypto, frozen, cases):
            assert all(case["role"] == "authoring" for case in cases)
            return materialize(row, crypto, frozen, cases)
        patch.setattr(common, "materialize_cases", authoring_only)
        response = _save(client, session)
    assert response.status_code == 201, response.text
    saved = response.json()
    candidate_id = saved["candidate_version_id"]
    assert saved["status"] == "saved" and saved["candidate_name"] == "Synthetic reviewed draft"
    assert saved["workflow_summary"]["state"] == "saved_for_test"
    assert saved["workflow_summary"]["saved_authoring"] and not saved["workflow_summary"]["saved_current"]
    assert saved["workflow_summary"]["independent_validation_available"]
    assert not saved["rules_locked"] and saved["validation_summary"] is None
    holdout = next(case for case in saved["cases"] if case["role"] == "holdout")
    detail = client.get(PREFIX + f"/sessions/{saved['id']}/cases/{holdout['case_id']}?expected_revision={saved['revision']}")
    assert detail.status_code == 422 and detail.json()["detail"] == "parser_holdout_hidden"
    with client.app.state.session_factory() as db:
        assert not common.workbench_parser_review_ready(db, candidate_id, BASELINE_ID)
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
        assert db.scalar(select(AccessAudit.id).where(AccessAudit.action == "save_parser_workbench_authoring_candidate"))
    assert _save(client, saved, "independent").status_code == 409

    checked = _validate(client, saved)
    assert checked["workflow_summary"]["saved_authoring"] and checked["rules_locked"]
    ready = _validate(client, _expected(client, checked))
    response = _save(client, ready, "independent")
    assert response.status_code == 201, response.text
    reviewed = response.json()
    assert reviewed["candidate_version_id"] == candidate_id
    assert reviewed["workflow_summary"]["saved_current"] and not reviewed["workflow_summary"]["saved_authoring"]
    assert _save(client, reviewed).status_code == 409
    with client.app.state.session_factory() as db:
        assert common.workbench_parser_review_ready(db, candidate_id, BASELINE_ID)


def test_authoring_save_after_missing_independent_coverage_remains_test_only(client):
    login(client)
    session = create(client)
    prefixes = [case["raw_payload"].partition("?")[0] for case in _frozen(client, session)
                if case["role"] == "authoring"]
    rule = v2_rule()
    rule["match"] = {"any": [{"kind": "starts_with", "value": prefix + "?"} for prefix in prefixes]}
    session = _expected(client, groups(client, session, rule=rule), include_holdout=False)
    checked = _validate(client, session)
    assert checked["workflow_summary"]["state"] == "holdout_match_missing"
    assert checked["workflow_summary"]["can_save_authoring"] and not checked["workflow_summary"]["can_save"]
    response = _save(client, checked)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["rules_locked"] and saved["workflow_summary"]["saved_authoring"]
    assert not saved["validation_summary"]["ready"]
    with client.app.state.session_factory() as db:
        assert not common.workbench_parser_review_ready(db, saved["candidate_version_id"], BASELINE_ID)


def test_authoring_save_rejects_mismatched_review_and_demands_persisted_subset(client):
    login(client)
    session = _expected(client, _mixed(client), include_holdout=False)
    assert session["workflow_summary"]["can_save_authoring"]
    assert session["workflow_summary"]["authoring_selection_required"]
    assert _save(client, session).json()["detail"] == "parser_generated_rules_required"
    session = _select(client, session)
    assert not session["workflow_summary"]["authoring_selection_required"]
    expected = _expected(client, session, wrong_http=True, include_holdout=False)
    response = _save(client, expected)
    assert response.status_code == 409 and response.json()["detail"] == "parser_workbench_authoring_checks_failed"


def test_new_same_family_samples_can_opt_into_authoring_without_independent_review(client):
    login(client)
    payload = {"workbench_version": 2, "source": {"analysis_ids": sources(client, paths=("/catalog",) * 2)}}
    traditional = client.post(PREFIX + "/sessions", json=payload)
    assert traditional.status_code == 422 and traditional.json()["detail"] == "parser_split_requires_distinct_families"
    response = client.post(PREFIX + "/sessions", json={**payload, "allow_authoring_only": True})
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["split_summary"]["authoring_count"] == 2 and created["split_summary"]["holdout_count"] == 0
    assert created["split_summary"]["strategy"] == "authoring-only-v1"
    pending = groups(client, created, rule=v2_rule())
    assert pending["workflow_summary"]["next_action"]["kind"] == "review_expected"
    session = _expected(client, pending)
    assert session["workflow_summary"]["can_save_authoring"]
    assert not session["workflow_summary"]["independent_validation_available"]
    unavailable = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert unavailable.status_code == 422 and unavailable.json()["detail"] == "parser_workbench_holdout_unavailable"
    response = _save(client, session)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["workflow_summary"]["saved_authoring"] and not saved["workflow_summary"]["independent_validation_available"]


def test_selection_is_admin_only_no_store_audited_and_revision_checked(client, service_headers):
    missing = PREFIX + "/sessions/synthetic/selection"
    payload = {"expected_revision": 1, "selected_group_ids": ["http"]}
    assert client.post(missing, json=payload).status_code == 401
    assert client.post(missing, json=payload, headers=service_headers).status_code == 403
    login(client)
    session = _mixed(client)
    assert session["selected_group_ids"] is None
    assert session["selection_summary"]["explicit"] is False
    response = _select_response(client, session, ["http"])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    selected = response.json()
    assert selected["revision"] == session["revision"] + 1
    assert selected["selected_group_ids"] == ["http"]
    assert selected["selection_summary"] == {"explicit": True, "selected_count": 1, "excluded_count": 1}
    same = _select(client, selected)
    assert same["revision"] == selected["revision"]
    stale = _select_response(client, session, ["http"])
    assert stale.status_code == 409 and stale.json()["detail"] == "parser_workbench_revision_conflict"
    with client.app.state.session_factory() as db:
        assert db.scalar(select(AccessAudit.id).where(AccessAudit.action == "select_parser_rules"))
        row = db.get(ParserWorkbench, session["id"])
        assert "selected_group_ids" not in row.state_ciphertext
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


@pytest.mark.parametrize("selection,status,code", [
    ([], 422, None), (["http", "http"], 422, "parser_rule_selection_invalid"),
    (["foreign"], 422, "parser_rule_selection_invalid"),
    (["body"], 409, "parser_generated_rules_required"),
])
def test_selection_rejects_empty_duplicate_foreign_or_missing_rule(client, selection, status, code):
    login(client)
    session = _mixed(client)
    response = _select_response(client, session, selection)
    assert response.status_code == status, response.text
    if code:
        assert response.json()["detail"] == code
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["revision"] == session["revision"] and after["selected_group_ids"] is None
    assert not after["holdout_revealed"]


def test_v1_selection_is_not_silently_upgraded(client):
    from test_parser_workbench import create
    login(client)
    session = create(client)
    response = _select_response(client, session, ["http"])
    assert response.status_code == 422
    assert response.json()["detail"] == "parser_workbench_version_mismatch"


def test_partial_generation_retains_success_and_all_original_cases(client, registered_vllm_target, settings, monkeypatch):
    login(client)
    session = _mixed(client, http_rule=False)
    assert session["generation_summary"]["outcome"] == "pending"
    calls = []

    async def complete(profile, key, text, instructions, output_model, check):
        check()
        group = json.loads(text)["group"]["group_id"]
        calls.append(group)
        value = v2_rule() if group == "http" else _rule_body()
        if group == "body":
            value["match"] = {"all": [{"kind": "starts_with", "value": "never matches"}]}
        return RuleProposalV2.model_validate(value)

    monkeypatch.setattr(jobs, "request_completion", complete)
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={
        "expected_revision": session["revision"], "profile_id": profile(client), "internal_data_confirmed": True})
    assert response.status_code == 202, response.text
    assert run(client, settings)
    after = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert after["generation_summary"] == {"prepared": 1, "failed": 1, "pending": 0, "total": 2, "outcome": "partial"}
    assert calls.count("http") == 1 and calls.count("body") == 3
    assert _select_response(client, after, ["body"]).status_code == 409
    selected = _select(client, after)
    selected = _validate(client, selected)
    assert len(selected["cases"]) == len(session["cases"])
    selected = _expected(client, selected)
    selected = _validate(client, selected)
    summary = selected["validation_summary"]
    assert summary["ready"], summary
    assert summary["excluded_case_count"] > 0 and summary["unimproved_case_count"] > 0
    assert summary["unexpected_selected_match_count"] == 0
    assert summary["selected_field_mismatches"] == 0
    response = client.post(PREFIX + f"/sessions/{selected['id']}/save-candidate", json={
        "expected_revision": selected["revision"], "name": "Selected HTTP only"})
    assert response.status_code == 201, response.text
    saved = response.json()
    with client.app.state.session_factory() as db:
        definition = read_any_rule_bundle(db.get(ParserVersion, saved["candidate_version_id"]), client.app.state.crypto)
        assert len(definition["rules"]) == 1
        assert definition["rules"][0]["rule_id"] == next(g["rule_id"] for g in selected["groups"] if g["group_id"] == "http")
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
    assert len(calls) == 4, "preview, validation and saving must not make another model call"


@pytest.mark.parametrize("unclassified", [False, True])
def test_implicit_selection_keeps_original_all_group_gate(client, unclassified):
    login(client)
    session = _mixed(client, unclassified=unclassified)
    denied = client.post(PREFIX + f"/sessions/{session['id']}/validate", json={"expected_revision": session["revision"]})
    assert denied.status_code == 409 and denied.json()["detail"] == "parser_generated_rules_required"
    session = _select(client, session)
    session = _validate(client, session)
    assert session["rules_locked"] and len(session["cases"]) == 18
    session = _validate(client, _expected(client, session))
    assert session["validation_summary"]["ready"], session["validation_summary"]


def test_selected_fields_and_each_rule_holdout_are_required(client):
    login(client)
    session = _select(client, _mixed(client, body_rule=True), ["http", "body"])
    assert session["generation_summary"]["outcome"] == "all"
    session = _validate(client, session)
    session = _validate(client, _expected(client, session, include_holdout=False, include_body=True))
    assert not session["validation_summary"]["ready"]
    assert not session["validation_summary"]["minimum_holdout_fields_confirmed"]
    session = _validate(client, _expected(client, session))
    assert not session["validation_summary"]["ready"], "each selected rule needs a confirmed holdout"
    session = _validate(client, _expected(client, session, wrong_http=True, include_body=True))
    assert session["validation_summary"]["selected_field_mismatches"] > 0
    assert not session["validation_summary"]["ready"]
    session = _validate(client, _expected(client, session, include_body=True))
    assert session["validation_summary"]["ready"], session["validation_summary"]


def test_selection_change_invalidates_authoring_preview_and_holdout_locks_further_mutations(client):
    login(client)
    session = _mixed(client, body_rule=True)
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["preview"]
    session = _select(client, session)
    assert session["preview"] is None and session["validation_summary"] is None
    session = _validate(client, session)
    response = _select_response(client, session, ["body"])
    assert response.status_code == 409 and response.json()["detail"] == "parser_holdout_rules_locked"
    response = client.post(PREFIX + f"/sessions/{session['id']}/generate", json={
        "expected_revision": session["revision"], "profile_id": "synthetic", "internal_data_confirmed": True})
    assert response.status_code == 409 and response.json()["detail"] == "parser_holdout_rules_locked"


def test_candidate_retains_unselected_baseline_rules(client):
    login(client)
    baseline_rule = {"rule_id": "existing-other-vendor", "rule_version": 1, "waf_vendor": "OtherVendor",
        "name": "Existing other vendor", "definition": v2_rule(), "format_confirmation": {"scope": True, "framing": True}}
    with client.app.state.session_factory() as db:
        baseline = create_rule_bundle_version(db, client.app.state.crypto, {
            "schema_version": "vendor-parser-bundle-v2", "selection_policy_version": "vendor-rule-selection-v2",
            "rules": [baseline_rule]}, name="Existing parser baseline", parent_id=BASELINE_ID)
        baseline_id = baseline.id
        stored_rule = deepcopy(read_any_rule_bundle(baseline, client.app.state.crypto)["rules"][0])
        db.commit()
    session = _select(client, _mixed(client, baseline_id=baseline_id))
    session = _validate(client, session)
    session = _validate(client, _expected(client, session))
    assert session["validation_summary"]["ready"], session["validation_summary"]
    response = client.post(PREFIX + f"/sessions/{session['id']}/save-candidate", json={
        "expected_revision": session["revision"], "name": "Add selected parser"})
    assert response.status_code == 201, response.text
    with client.app.state.session_factory() as db:
        candidate = db.get(ParserVersion, response.json()["candidate_version_id"])
        bundle = read_any_rule_bundle(candidate, client.app.state.crypto)
        assert next(rule for rule in bundle["rules"] if rule["rule_id"] == baseline_rule["rule_id"]) == stored_rule
        assert len(bundle["rules"]) == 2
        assert candidate.parent_id == baseline_id
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


@pytest.mark.parametrize("fault", ["source", "regression", "selected_authoring"])
def test_partial_selection_never_bypasses_source_regression_or_own_qualification(client, monkeypatch, fault):
    login(client)
    session = _select(client, _mixed(client))
    session = _validate(client, session)
    session = _expected(client, session)
    if fault == "regression":
        excluded = [{"case_id": case["case_id"], "fields": {"method": {"state": "present", "value": "GET"}}}
                    for case in _frozen(client, session) if "message" in json.loads(case["raw_payload"])]
        response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={
            "expected_revision": session["revision"], "items": excluded})
        assert response.status_code == 200, response.text
        session = response.json()
    original = service._case_preview

    def broken(case, *args, **kwargs):
        item = original(case, *args, **kwargs)
        if fault == "source" and "message" in json.loads(case["raw_payload"]):
            item["valid_source_spans"] = False
        elif fault == "regression" and "message" in json.loads(case["raw_payload"]):
            item["comparisons"] = [{"field": "method", "expected": {"state": "present", "value": "GET"},
                                    "actual": "POST", "status": "mismatch", "source_spans": []}]
            item["baseline"]["method"] = "GET"
        elif fault == "selected_authoring" and case["role"] == "authoring" and "request" in json.loads(case["raw_payload"]):
            item["group_ids"] = []
        return item

    monkeypatch.setattr(service, "_case_preview", broken)
    session = _validate(client, session)
    summary = session["validation_summary"]
    assert not summary["ready"], summary
    key = {"source": "source_error_count", "regression": "regression_count",
           "selected_authoring": "authoring_unqualified_count"}[fault]
    assert summary[key] > 0, summary


def test_selected_rule_cannot_hijack_excluded_authoring_format(client):
    login(client)
    session = _mixed(client, body_rule=True)
    declarations = [{key: deepcopy(value) for key, value in group.items()
        if key in {"group_id", "name", "waf_vendor", "case_ids", "content_scope", "framing", "format_confirmation", "rule"}}
        for group in session["groups"]]
    # This over-broad body rule reads both formats, but only its assigned samples
    # may count as successful authoring. Excluded HTTP samples remain sentinels.
    declarations[1]["rule"]["match"] = {"all": [{"kind": "starts_with", "value": "{"}]}
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    session = _select(client, response.json(), ["body"])
    session = _validate(client, session)
    session = _validate(client, _expected(client, session, include_body=True))
    summary = session["validation_summary"]
    assert summary["unexpected_selected_match_count"] > 0
    assert not summary["ready"], summary


def _continue(client, parent, identifiers, **extra):
    return client.post(PREFIX + "/sessions", json={"name": "Improve failed formats", "workbench_version": 2,
        "source": {"analysis_ids": identifiers}, "improvement_from_session_id": parent["id"],
        "improvement_parent_revision": parent["revision"], **extra})


def test_improvement_requires_fresh_holdout_and_does_not_reuse_known_families(client):
    login(client)
    parent = _validate(client, _select(client, _mixed(client)))
    known_cases = _frozen(client, parent)
    previous = [case["source_ref"] for case in known_cases]
    response = _continue(client, parent, previous)
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "parser_improvement_fresh_holdout_required"
    fresh = sources(client, paths=("/freshalpha", "/freshbeta", "/freshgamma", "/freshdelta", "/freshepsilon",
                                  "/freshzeta", "/fresheta", "/freshtheta"))
    response = _continue(client, parent, previous + fresh)
    assert response.status_code == 201, response.text
    child = response.json()
    context = child["improvement_context"]
    assert context["parent_session_id"] == parent["id"] and context["parent_name"] == parent["name"]
    assert context["fresh_holdout_count"] > 0 and context["excluded_family_count"] >= len(known_cases)
    known_families = {case["family_id"] for case in known_cases}
    actual = _frozen(client, child)
    assert all(case["role"] == "authoring" for case in actual if case["family_id"] in known_families)
    assert all(case["family_id"] not in known_families for case in actual if case["role"] == "holdout")
    assert child["rules_locked"] is False and child["groups"] == []
    assert all("raw_payload" not in case for case in child["cases"] if case["role"] == "holdout")
    assert client.get(PREFIX + f"/sessions/{parent['id']}").json()["revision"] == parent["revision"]
    # An intermediate job need not include the old samples. Their exposure
    # history must still survive when a later improvement selects them again.
    fresh_child = _continue(client, parent, fresh)
    assert fresh_child.status_code == 201, fresh_child.text
    grandchild = _continue(client, fresh_child.json(), previous)
    assert grandchild.status_code == 422, grandchild.text
    assert grandchild.json()["detail"] == "parser_improvement_fresh_holdout_required"


def test_improvement_does_not_reuse_a_parent_reserved_but_unopened_holdout(client):
    login(client)
    parent = _select(client, _mixed(client))
    assert parent["rules_locked"] is False and parent["holdout_revealed"] is False
    frozen = _frozen(client, parent)
    previous = [case["source_ref"] for case in frozen]
    response = _continue(client, parent, previous)
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "parser_improvement_fresh_holdout_required"
    fresh = sources(client, paths=("/reservedfreshalpha", "/reservedfreshbeta", "/reservedfreshgamma", "/reservedfreshdelta"))
    response = _continue(client, parent, previous + fresh)
    assert response.status_code == 201, response.text
    parent_families = {case["family_id"] for case in frozen}
    assert all(case["role"] == "authoring" for case in _frozen(client, response.json())
               if case["family_id"] in parent_families)


def test_improvement_uses_saved_candidate_as_baseline_and_requires_current_parent(client):
    login(client)
    parent = _validate(client, _select(client, _mixed(client)))
    parent = _validate(client, _expected(client, parent))
    response = client.post(PREFIX + f"/sessions/{parent['id']}/save-candidate", json={
        "expected_revision": parent["revision"], "name": "Known-good partial baseline"})
    assert response.status_code == 201, response.text
    parent = response.json()
    fresh = sources(client, paths=("/continuationalpha", "/continuationbeta", "/continuationgamma", "/continuationdelta"))
    denied = _continue(client, parent, fresh, baseline_version_id=BASELINE_ID)
    assert denied.status_code == 409, denied.text
    assert denied.json()["detail"] == "parser_improvement_baseline_mismatch"
    stale = _continue(client, {**parent, "revision": parent["revision"] - 1}, fresh)
    assert stale.status_code == 409 and stale.json()["detail"] == "parser_workbench_revision_conflict"
    response = _continue(client, parent, fresh)
    assert response.status_code == 201, response.text
    child = response.json()
    assert child["baseline_version_id"] == parent["candidate_version_id"]
    assert len(child["baseline_rules"]) == 1
    with client.app.state.session_factory() as db:
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID


def test_improvement_parent_contract_is_paired_and_v2_only(client):
    from test_parser_workbench import create
    login(client)
    parent = create(client)
    identifiers = sources(client)
    response = _continue(client, parent, identifiers)
    assert response.status_code == 422 and response.json()["detail"] == "parser_workbench_version_mismatch"
    for metadata in ({"improvement_from_session_id": parent["id"]}, {"improvement_parent_revision": parent["revision"]}):
        response = client.post(PREFIX + "/sessions", json={"workbench_version": 2,
            "source": {"analysis_ids": identifiers}, **metadata})
        assert response.status_code == 422, response.text


def test_removing_a_selected_format_resets_selection_without_breaking_the_session(client):
    login(client)
    session = _select(client, _mixed(client, body_rule=True))
    declarations = [{key: deepcopy(value) for key, value in group.items()
        if key in {"group_id", "name", "waf_vendor", "case_ids", "content_scope", "framing", "format_confirmation", "rule"}}
        for group in session["groups"]]
    declarations[0]["group_id"] = "renamed_http"
    response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={
        "expected_revision": session["revision"], "groups": declarations})
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["selected_group_ids"] is None and updated["validation_summary"] is None
    assert not updated["rules_locked"]


@pytest.mark.parametrize("tamper", ["selection", "bundle", "expectations"])
def test_partial_candidate_rechecks_selection_bundle_and_expectation_identity(client, tamper):
    login(client)
    session = _validate(client, _select(client, _mixed(client, body_rule=True)))
    session = _validate(client, _expected(client, session))
    assert session["validation_summary"]["ready"], session["validation_summary"]
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        if tamper == "selection":
            state["selected_group_ids"] = ["body"]
        elif tamper == "bundle":
            state["validation"]["bundle"]["rules"][0]["name"] = "Changed after validation"
        else:
            state["expectations"][0]["fields"]["method"]["value"] = "POST"
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        db.commit()
    response = client.post(PREFIX + f"/sessions/{session['id']}/save-candidate", json={
        "expected_revision": session["revision"], "name": "Must not save changed validation"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "parser_workbench_validation_required"
    with client.app.state.session_factory() as db:
        assert db.get(ParserWorkbench, session["id"]).candidate_version_id is None
        assert db.get(ParserConfiguration, 1).active_version_id == BASELINE_ID
