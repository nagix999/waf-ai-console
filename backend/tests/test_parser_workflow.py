"""Synthetic-only administrator task guidance; never a model or Production call."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from app.models import ParserConfiguration, ParserWorkbench
from app.services import parser_workbench as common, parser_workbench_jobs as jobs
from app.services import parser_workbench_v2 as service
from app.services.parser_workflow import build_workflow_summary, validation_is_current
from test_parser_workbench import PREFIX, login
from test_parser_workbench_selection import _expected, _mixed, _select, _validate
from test_parser_workbench_v2 import create, groups, v2_rule


@pytest.fixture(autouse=True)
def workflow_checks_do_not_depend_on_host_scheduling(monkeypatch):
    from app.services import parser_rule_engine

    class Budget:
        def check(self):
            pass

    # These tests check task guidance and hash fences. The 100ms wall-clock
    # parser limit has dedicated engine tests; host pauses must not turn this
    # synthetic lifecycle into an unrelated extraction-failure scenario.
    monkeypatch.setattr(parser_rule_engine, "_Budget", Budget)


def _summary(state=None, *, current=True, frozen=None, **kwargs):
    return build_workflow_summary(SimpleNamespace(revision=3), frozen or {
        "cases": [{"case_id": "author", "role": "authoring"}, {"case_id": "held", "role": "holdout"}]},
        state or _state(), kwargs.pop("jobs", []), current_validation=current, **kwargs)


def _state():
    def item(identifier):
        return {"case_id": identifier, "group_ids": ["http"], "valid_source_spans": True,
            "candidate": {"capture_selection": {"status": "matched", "candidates": [
                {"rule_id": "rule1", "reason_code": "parser_rule_qualified"}]}},
            "rule_diagnostics": [{"rule_id": "rule1", "runtime_eligible": True,
                "match": {"status": "matched"}, "extraction": {"status": "success"},
                "recognition": {"status": "qualified"}, "source": {"valid": True}}],
            "comparisons": []}
    return {"groups_confirmed": True, "rules_locked": True, "groups": [{
        "group_id": "http", "rule_id": "rule1", "case_ids": ["author"],
        "rule": {"content_scope": "http_request", "framing": {"kind": "none"}}}],
        "expectations": [], "validation": {"items": [item("author"), item("held")], "summary": {
            "completed": True, "ready": False, "minimum_holdout_fields_confirmed": False}}}


def _confirmed(state):
    state["expectations"] = [{"case_id": "held", "fields": {field: {"state": "present", "value": value}
        for field, value in (("method", "GET"), ("uri", "/synthetic"))}}]
    state["validation"]["items"][1]["comparisons"] = [{"field": field, "status": "match"}
        for field in ("method", "uri")]
    state["validation"]["summary"].update(ready=True, selected_field_total=2, selected_holdout={"field_total": 2})
    return state


def test_detail_distinguishes_generation_first_check_confirmation_and_save(client, monkeypatch):
    login(client)
    async def forbidden(*args, **kwargs):
        pytest.fail("Workflow guidance must not invoke a model")
    monkeypatch.setattr(jobs, "request_completion", forbidden)
    draft = create(client)
    assert draft["workflow_summary"]["next_action"]["kind"] == "group_logs"
    prepared = groups(client, draft, rule=v2_rule())
    assert prepared["workflow_summary"]["state"] == "validation_not_started"
    assert not prepared["workflow_summary"]["can_save"]
    checked = _validate(client, prepared)
    assert checked["status"] == "validated" and checked["validation_summary"]["completed"]
    assert checked["rules_locked"] and not checked["validation_summary"]["ready"]
    guide = checked["workflow_summary"]
    assert guide["state"] == "expected_values_required", guide
    assert guide["next_action"]["kind"] == "review_expected"
    target = guide["next_action"]["case_id"]
    assert next(case for case in checked["cases"] if case["case_id"] == target)["role"] == "holdout"
    assert not guide["can_save"]
    expected = _expected(client, checked)
    # The old endpoint changes row.status but cannot undo the opened holdout.
    assert expected["status"] == "generated" and expected["rules_locked"]
    assert expected["workflow_summary"]["state"] == "validation_stale", {
        "guide": expected["workflow_summary"], "comparisons": [{"case_id": case["case_id"],
            "comparisons": case.get("comparisons"), "selection": (case.get("candidate") or {}).get("capture_selection")}
            for case in expected["cases"]]}
    ready = _validate(client, expected)
    assert ready["workflow_summary"]["state"] == "ready_to_save"
    assert ready["workflow_summary"]["can_save"]
    with client.app.state.session_factory() as db:
        before = db.get(ParserConfiguration, 1).active_version_id
    response = client.post(PREFIX + f"/sessions/{ready['id']}/save-candidate", json={
        "expected_revision": ready["revision"], "name": "Synthetic reviewed parser"})
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["workflow_summary"]["state"] == "saved"
    assert saved["workflow_summary"]["production_applied"] is False
    assert not saved["workflow_summary"]["can_save"]
    assert saved["workflow_summary"]["next_action"]["kind"] == "create_official_test"
    with client.app.state.session_factory() as db:
        assert db.get(ParserConfiguration, 1).active_version_id == before
        # Read-only reporting must recognize a separately applied candidate,
        # never assume that every saved workbench is outside Production.
        db.get(ParserConfiguration, 1).active_version_id = saved["candidate_version_id"]
        db.commit()
    fetched = client.get(PREFIX + f"/sessions/{saved['id']}")
    assert fetched.json()["workflow_summary"]["production_applied"] is True


def test_only_explicit_selection_excludes_unsuccessful_groups(client):
    login(client)
    session = _mixed(client)
    guide = session["workflow_summary"]
    assert guide["state"] == "generation_pending" and guide["selection"]["selected_count"] == 2
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["groups"][1]["generation_status"] = "failed"
        common.store_state(row, client.app.state.crypto, state)
        db.commit()
    session = client.get(PREFIX + f"/sessions/{session['id']}").json()
    assert session["workflow_summary"]["state"] == "generation_partial"
    selected = _select(client, session)
    guide = selected["workflow_summary"]
    assert guide["selection"]["explicit"] and guide["selection"]["selected_count"] == 1
    assert guide["notices"] == [{"code": "excluded_generation_failed", "count": 1}]
    assert guide["state"] == "validation_not_started" and not guide["can_save"]
    ready = _validate(client, _expected(client, _validate(client, selected)))
    assert ready["workflow_summary"]["can_save"]


def test_wrong_value_is_an_actual_mismatch_not_missing_confirmation(client):
    login(client)
    session = _validate(client, _select(client, _mixed(client)))
    wrong = _validate(client, _expected(client, session, wrong_http=True))
    guide = wrong["workflow_summary"]
    assert guide["state"] == "extraction_mismatch", guide
    assert guide["next_action"]["kind"] == "review_mismatch"
    assert guide["next_action"]["field"] == "uri"
    assert guide["counts"]["extraction_mismatch"] > 0
    assert not guide["can_save"]


def test_current_validation_requires_exact_expectations_selection_and_bundle_hashes(client):
    login(client)
    ready = _validate(client, _expected(client, _validate(client, _select(client, _mixed(client)))))
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, ready["id"])
        frozen, state = common.documents(row, client.app.state.crypto)
        baseline = db.get(service.ParserVersion, row.baseline_version_id)
        bundle_hash = common.digest(service.candidate_bundle(state, baseline, client.app.state.crypto))
    assert validation_is_current(state, frozen, baseline.content_hash, bundle_hash)
    for kind in ("expectations", "selection", "stored_bundle", "current_bundle", "baseline"):
        amended, snapshot = deepcopy(state), deepcopy(frozen)
        current_hash = bundle_hash
        if kind == "expectations":
            amended["expectations"][0]["fields"]["uri"]["value"] = "/changed"
        elif kind == "selection":
            amended["selected_group_ids"] = ["body"]
        elif kind == "stored_bundle":
            amended["validation"]["bundle"]["rules"] = []
        elif kind == "current_bundle":
            current_hash = "changed"
        else:
            snapshot["baseline_content_hash"] = "changed"
        assert not validation_is_current(amended, snapshot, baseline.content_hash, current_hash), kind
    state["selected_group_ids"] = ["http", {}]
    assert not validation_is_current(state, frozen, baseline.content_hash, bundle_hash)


def test_rebuild_failure_cannot_hide_the_detail_needed_for_recovery(client, monkeypatch):
    login(client)
    ready = _validate(client, _expected(client, _validate(client, _select(client, _mixed(client)))))
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, ready["id"])
        before = (row.revision, row.updated_at, deepcopy(row.metadata_json))
    def stale_bundle(*args, **kwargs):
        raise service.ParserVersionError("parser_rule_revision_conflict")
    monkeypatch.setattr(service, "candidate_bundle", stale_bundle)
    response = client.get(PREFIX + f"/sessions/{ready['id']}")
    assert response.status_code == 200, response.text
    guide = response.json()["workflow_summary"]
    assert guide["state"] == "validation_stale" and not guide["can_save"]
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, ready["id"])
        assert (row.revision, row.updated_at, row.metadata_json) == before, "view must not touch the workbench"


def test_missing_qualified_holdout_is_not_mislabeled_as_unconfirmed_values():
    state = _state()
    state["validation"]["items"][1]["candidate"]["capture_selection"]["status"] = "not_matched"
    guide = _summary(state)
    assert guide["state"] == "holdout_match_missing"
    assert guide["counts"].get("expected_values_unconfirmed", 0) == 0
    assert guide["next_action"] == {"kind": "review_rule", "group_id": "http"}
    state["validation"]["items"][1]["candidate"]["capture_selection"]["status"] = "matched"
    guide = _summary(state)
    assert guide["state"] == "expected_values_required"
    assert guide["next_action"]["case_id"] == "held"


def test_expectation_edit_keeps_real_cached_mismatch_ahead_of_refresh_action():
    state = _confirmed(_state())
    state["inspection_cache"] = state.pop("validation")["items"]
    state["inspection_cache"][1]["comparisons"][1]["status"] = "mismatch"
    guide = _summary(state, current=False)
    assert guide["state"] == "extraction_mismatch" and not guide["can_save"]
    assert guide["next_action"] == {"kind": "review_mismatch", "case_id": "held", "field": "uri"}
    state["inspection_cache"][1]["comparisons"][1]["status"] = "match"
    assert _summary(state, current=False)["state"] == "validation_stale"


def test_authoring_preview_mismatch_is_not_labeled_as_an_unqualified_parser():
    state = _state()
    state["rules_locked"] = False
    state["preview"] = {"items": [state.pop("validation")["items"][0]]}
    state["preview"]["items"][0]["comparisons"] = [{"field": "uri", "status": "mismatch"}]
    guide = _summary(state, current=False)
    assert guide["state"] == "extraction_mismatch"
    assert guide["next_action"] == {"kind": "review_mismatch", "case_id": "author", "field": "uri"}
    assert not guide["can_save"]


@pytest.mark.parametrize("field,code,state_name", [
    ("regression_count", "baseline_regression", "regression_detected"),
    ("source_error_count", "source_invalid", "source_invalid"),
    ("edge_case_failures", "edge_case_failed", "boundary_check_failed"),
    ("unexpected_selected_match_count", "unexpected_group_match", "wrong_group_match"),
    ("authoring_unqualified_count", "authoring_unqualified", "authoring_failed"),
])
def test_safety_failures_never_become_a_success_or_values_confirmation(field, code, state_name):
    state = _confirmed(_state())
    state["validation"]["summary"].update(ready=False, **{field: 1})
    guide = _summary(state)
    assert guide["state"] == state_name and guide["counts"][code] == 1
    assert not guide["can_save"]


def test_generation_reports_multiple_independent_failures_without_raw_text():
    state = _state()
    state["rules_locked"] = False
    state["groups"][0].update(generation_status="failed", name="UNTRUSTED PRIVATE NAME")
    state["group_attempts"] = [{"group_id": "http", "status": "failed", "stop_reason": "shared_repair_budget_exhausted",
        "attempts": [{"stage": "authoring", "code": "parser_workbench_authoring_failed",
            "failed_sample_ids": ["held", "author"], "proposal": {"secret": "UNTRUSTED PRIVATE PAYLOAD"},
            "issues": [{"field": "match", "type": "parser_rule_not_matched"},
                       {"field": "recognition", "type": "parser_request_not_qualified"}]}]}]
    guide = _summary(state)
    assert guide["state"] == "generation_failed"
    assert guide["blockers"][0]["failure_kinds"] == ["matching", "recognition"]
    assert guide["blockers"][0]["stop_reason"] == "shared_repair_budget_exhausted"
    assert guide["next_action"]["case_id"] == "author", "never expose hidden holdout targets"
    assert "UNTRUSTED" not in json.dumps(guide)


@pytest.mark.parametrize("kind", ["format_discovery", "rule_generation"])
def test_current_active_job_is_identified_while_stale_job_is_not_infinite_wait(kind):
    job = {"kind": kind, "session_revision": 3, "status": "running"}
    guide = _summary(jobs=[job])
    assert guide["state"] == "generation_running" and guide["next_action"]["kind"] == "wait"
    assert guide["active_job_kind"] == kind
    job["session_revision"] = 2
    assert _summary(jobs=[job])["state"] != "generation_running"


def test_hard_job_failure_is_not_presented_as_unstarted_generation():
    state = _state()
    state["groups"][0].pop("rule")
    job = {"kind": "rule_generation", "session_revision": 3, "status": "failed",
           "error_code": "parser_profile_unavailable"}
    guide = _summary(state, jobs=[job])
    assert guide["state"] == "generation_failed"
    assert guide["counts"]["generation_failed"] == 1
    assert guide["next_action"]["kind"] == "review_generation"
    assert guide["blockers"][-1]["failure_kinds"] == ["execution"]


def test_human_scope_and_framing_approval_are_separate_from_generation():
    state = _state()
    state["rules_locked"] = False
    group = state["groups"][0]
    group["rule"].update(content_scope="body_only", framing={"kind": "bounded"})
    assert _summary(state)["state"] == "scope_confirmation_required"
    group["format_confirmation"] = {"scope": True}
    assert _summary(state)["state"] == "framing_confirmation_required"
    group["format_confirmation"]["framing"] = True
    assert _summary(state)["state"] == "validation_not_started"


def test_zero_fields_and_truncated_blockers_cannot_claim_ready_or_crash():
    state = _confirmed(_state())
    state["validation"]["summary"].update(selected_field_total=0)
    assert not _summary(state)["can_save"]
    state["validation"]["items"][0]["comparisons"] = [
        {"field": "uri", "status": "mismatch"} for _ in range(90)]
    state["validation"]["summary"].update(source_error_count=1)
    guide = _summary(state)
    assert guide["state"] == "source_invalid" and guide["blockers_truncated"]
    assert len(guide["blockers"]) == 80


def test_other_groups_do_not_turn_excluded_fields_into_selected_mismatches():
    state = _confirmed(_state())
    state["selected_group_ids"] = ["http"]
    extra = {"case_id": "otherheld", "group_ids": ["excluded"], "valid_source_spans": True,
             "comparisons": [{"field": "uri", "status": "mismatch"}]}
    state["validation"]["items"].append(extra)
    frozen = {"cases": [{"case_id": "author", "role": "authoring"}, {"case_id": "held", "role": "holdout"},
                        {"case_id": "otherheld", "role": "holdout"}]}
    guide = _summary(state, frozen=frozen)
    assert guide["counts"].get("extraction_mismatch", 0) == 0 and guide["can_save"]
