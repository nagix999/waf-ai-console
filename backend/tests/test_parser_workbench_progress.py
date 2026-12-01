"""Synthetic-only authoring progress: no live model or operational payload."""
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.api.parser_workbench import JobCreate
from app.models import AccessAudit, ParserWorkbench, ParserWorkbenchJob, utcnow
from app.services import parser_workbench as common
from app.services.parser_workbench_progress import (
    VERSION, progress_for_job, project_automatic_regrouping, project_progress,
)
from test_parser_workbench import PREFIX, create as create_legacy, login, profile
from test_parser_workbench_v2 import create, groups, v2_rule


def _progress(identifiers=("author1", "author2")):
    return {"schema_version": VERSION, "sequence": 3, "phase": "checking", "group_id": "group1",
        "group_index": 1, "group_total": 1, "attempt": 1, "checked": 2, "total": 2,
        "passed": 1, "failed": 1, "regrouped_group_count": 0, "remaining_call_budget": 2,
        "cases": [{"case_id": identifier, "status": "passed" if index == 0 else "failed",
            "match_status": "matched" if index == 0 else "not_matched", "extraction_status": "success",
            "recognition_status": "qualified", "source_valid": True,
            "code": "parser_rule_qualified" if index == 0 else "parser_rule_not_matched"}
            for index, identifier in enumerate(identifiers)]}


def test_progress_is_a_closed_projection_and_never_a_model_or_human_approval():
    value = _progress()
    value.update(raw_payload="PRIVATE SOURCE", rule={"name": "PRIVATE RULE"}, message="PRIVATE ERROR")
    value["cases"][0].update(value="PRIVATE VALUE", name="PRIVATE NAME", approved=True)
    result = project_progress(value, {"author1", "author2"})
    assert result == _progress()
    assert "PRIVATE" not in json.dumps(result)
    assert "approved" not in json.dumps(result)
    assert value["raw_payload"] == "PRIVATE SOURCE", "projection must not mutate encrypted history"


@pytest.mark.parametrize("key,value", [
    ("phase", []), ("phase", "PRIVATE PHASE"), ("sequence", True), ("sequence", -1),
    ("checked", 3), ("passed", 3), ("total", 101), ("total", True),
    ("group_id", "PRIVATE /payload"), ("group_index", 2), ("group_total", 21),
    ("cases", "PRIVATE CASES"),
])
def test_invalid_or_inconsistent_progress_is_omitted(key, value):
    progress = _progress()
    progress[key] = value
    assert project_progress(progress, {"author1", "author2"}) is None


@pytest.mark.parametrize("patch", [
    {"case_id": "heldout1"}, {"status": []}, {"status": "PRIVATE"},
    {"match_status": {}}, {"extraction_status": "PRIVATE"},
    {"recognition_status": "PRIVATE"}, {"source_valid": "true"},
    {"source_valid": False},
])
def test_case_records_cannot_claim_unqualified_success_or_include_holdout(patch):
    value = _progress()
    value["cases"][0].update(patch)
    assert project_progress(value, {"author1", "author2"}) is None


def test_unknown_failure_codes_are_fixed_and_duplicate_case_ids_are_rejected():
    value = _progress()
    value["cases"][1]["code"] = "PRIVATE MODEL OUTPUT"
    result = project_progress(value, {"author1", "author2"})
    assert result["cases"][1]["code"] == "unrecorded_error"
    value["cases"][1]["case_id"] = value["cases"][0]["case_id"]
    assert project_progress(value, {"author1", "author2"}) is None


def test_progress_revision_and_result_failure_never_break_an_audited_read():
    class Crypto:
        def decrypt_text(self, value):
            if value == "broken":
                raise ValueError("PRIVATE CRYPTO ERROR")
            return value
    job = SimpleNamespace(kind="rule_generation", status="running", session_revision=4,
        metadata_json={"progress_schema_version": VERSION},
        result_ciphertext=json.dumps({"live_progress": _progress()}))
    known = {"author1", "author2"}
    assert progress_for_job(job, Crypto(), current_revision=4, authoring_case_ids=known)
    assert progress_for_job(job, Crypto(), current_revision=5, authoring_case_ids=known) is None
    job.status, job.metadata_json["applied_revision"] = "failed", 5
    assert progress_for_job(job, Crypto(), current_revision=5, authoring_case_ids=known)["phase"] == "failed"
    assert progress_for_job(job, Crypto(), current_revision=6, authoring_case_ids=known) is None
    job.result_ciphertext = "broken"
    assert progress_for_job(job, Crypto(), current_revision=5, authoring_case_ids=known) is None
    job.result_ciphertext = '{"live_progress":'
    assert progress_for_job(job, Crypto(), current_revision=5, authoring_case_ids=known) is None


def _insert_job(client, session, *, created_at=None, status="running", revision=None, value=None):
    with client.app.state.session_factory() as db:
        identifier = db.scalar(select(ParserWorkbenchJob.profile_id).where(ParserWorkbenchJob.workbench_id == session["id"]).limit(1))
    identifier = identifier or profile(client)
    with client.app.state.session_factory() as db:
        workbench = db.get(ParserWorkbench, session["id"])
        frozen, _ = common.documents(workbench, client.app.state.crypto)
        authoring = [case["case_id"] for case in frozen["cases"] if case["role"] == "authoring"]
        progress = _progress(authoring)
        # The default source uses exactly two authoring and two held-out cases.
        assert len(authoring) == 2
        result = {"schema_version": "parser-workbench-result-v2", "kind": "rule_generation",
            "groups": [], "group_attempts": [], "live_progress": value if value is not None else progress}
        job = ParserWorkbenchJob(workbench_id=workbench.id, kind="rule_generation", status=status,
            session_revision=revision or workbench.revision, profile_id=identifier,
            profile_fingerprint="synthetic", request_ciphertext=client.app.state.crypto.encrypt_text("{}"),
            result_ciphertext=client.app.state.crypto.encrypt_text(common.canonical(result)),
            encryption_key_version="test", metadata_json={"progress_schema_version": VERSION},
            created_by="admin", created_at=created_at or utcnow())
        db.add(job)
        db.flush()
        record = {"id": job.id, "result_ciphertext": job.result_ciphertext,
                  "input_ciphertext": workbench.input_ciphertext, "authoring": authoring,
                  "holdout": [case["case_id"] for case in frozen["cases"] if case["role"] == "holdout"]}
        db.commit()
    return record


def test_jobs_progress_is_admin_no_store_audited_and_latest_only(client, service_headers, monkeypatch):
    login(client)
    session = create(client)
    previous = _insert_job(client, session, created_at=utcnow() - timedelta(seconds=10))
    current = _insert_job(client, session)
    crypto = client.app.state.crypto
    original = crypto.decrypt_text
    decrypted = []
    def read(value):
        assert value != previous["result_ciphertext"], "never decrypt historical model result/payload"
        decrypted.append(value)
        return original(value)
    monkeypatch.setattr(crypto, "decrypt_text", read)
    response = client.get(PREFIX + f"/sessions/{session['id']}/jobs")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    items = response.json()["items"]
    assert "progress" not in items[0]["summary"]
    assert items[1]["workbench_id"] == session["id"]
    assert items[1]["summary"]["progress_revision"] == session["revision"]
    assert items[1]["summary"]["progress"]["checked"] == 2
    assert {case["case_id"] for case in items[1]["summary"]["progress"]["cases"]} == set(current["authoring"])
    assert not set(current["holdout"]) & set(response.text.split('"'))
    assert decrypted.count(current["input_ciphertext"]) == 1
    assert decrypted.count(current["result_ciphertext"]) == 1
    with client.app.state.session_factory() as db:
        assert db.scalar(select(AccessAudit.id).where(AccessAudit.action == "list_parser_workbench_jobs"))
        assert "progress" not in db.get(ParserWorkbenchJob, current["id"]).metadata_json
    client.cookies.clear()
    assert client.get(PREFIX + f"/sessions/{session['id']}/jobs").status_code == 401
    assert client.get(PREFIX + f"/sessions/{session['id']}/jobs", headers=service_headers).status_code == 403


def test_stale_job_progress_does_not_decrypt_the_frozen_input(client, monkeypatch):
    login(client)
    session = create(client)
    record = _insert_job(client, session)
    with client.app.state.session_factory() as db:
        db.get(ParserWorkbench, session["id"]).revision += 1
        db.commit()
    crypto = client.app.state.crypto
    original = crypto.decrypt_text
    def read(value):
        assert value not in {record["input_ciphertext"], record["result_ciphertext"]}
        return original(value)
    monkeypatch.setattr(crypto, "decrypt_text", read)
    response = client.get(PREFIX + f"/sessions/{session['id']}/jobs")
    assert response.status_code == 200
    assert "progress" not in response.json()["items"][0]["summary"]


@pytest.mark.parametrize("status,applied,phase", [
    ("failed", False, "failed"), ("completed", True, "completed"), ("failed", True, "partial"),
])
def test_terminal_progress_uses_exact_applied_or_admission_revision(client, status, applied, phase):
    login(client)
    session = create(client)
    record = _insert_job(client, session, status=status)
    current_revision = session["revision"] + int(applied)
    with client.app.state.session_factory() as db:
        workbench = db.get(ParserWorkbench, session["id"])
        workbench.revision = current_revision
        job = db.get(ParserWorkbenchJob, record["id"])
        result = common._decrypt(client.app.state.crypto, job.result_ciphertext)
        if applied:
            job.metadata_json = {**job.metadata_json, "applied_revision": current_revision}
            result["live_progress"]["phase"] = phase
        if status == "completed":
            result["live_progress"].update(passed=2, failed=0)
            result["live_progress"]["cases"][1].update(status="passed", match_status="matched", code="parser_rule_qualified")
        job.result_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(result))
        db.commit()
    response = client.get(PREFIX + f"/sessions/{session['id']}/jobs")
    summary = response.json()["items"][0]["summary"]
    assert response.status_code == 200 and summary["progress"]["phase"] == phase
    assert summary["progress_revision"] == current_revision
    if applied:
        assert summary["applied_revision"] == current_revision
    else:
        assert "applied_revision" not in summary
    with client.app.state.session_factory() as db:
        assert "progress_revision" not in db.get(ParserWorkbenchJob, record["id"]).metadata_json


@pytest.mark.parametrize("locked", [False, True])
def test_jobs_never_include_a_heldout_record_or_plain_metadata_progress(client, locked):
    login(client)
    session = create(client)
    record = _insert_job(client, session)
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["rules_locked"] = locked
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        job = db.get(ParserWorkbenchJob, record["id"])
        value = _progress(record["authoring"])
        value["cases"][0]["case_id"] = record["holdout"][0]
        job.result_ciphertext = client.app.state.crypto.encrypt_text(common.canonical({"live_progress": value}))
        job.metadata_json = {**job.metadata_json, "progress": {"raw_payload": "PRIVATE PLAINTEXT"}}
        db.commit()
    response = client.get(PREFIX + f"/sessions/{session['id']}/jobs")
    assert response.status_code == 200 and "progress" not in response.json()["items"][0]["summary"]
    assert "PRIVATE" not in response.text and record["holdout"][0] not in response.text


def test_automatic_regroup_request_is_opt_in_strict_and_unsupported_on_discovery_or_v1(client):
    base = {"expected_revision": 1, "profile_id": "synthetic", "internal_data_confirmed": True}
    assert JobCreate(**base).auto_regroup_failed is False
    for value in (1, "true", None):
        with pytest.raises(ValidationError):
            JobCreate(**base, auto_regroup_failed=value)
    with pytest.raises(ValidationError):
        JobCreate(**{**base, "internal_data_confirmed": False}, auto_regroup_failed=True)
    login(client)
    legacy = create_legacy(client)
    payload = {**base, "expected_revision": legacy["revision"], "auto_regroup_failed": True}
    for action in ("discover", "generate"):
        response = client.post(PREFIX + f"/sessions/{legacy['id']}/{action}", json=payload)
        assert response.status_code == 422
        assert response.json()["detail"] == "parser_workbench_auto_regroup_not_supported"


def test_automatic_grouping_history_is_closed_and_distinct_from_human_confirmation(client):
    login(client)
    session = create(client)
    value = {"schema_version": "parser-auto-regroup-v1", "job_id": "job1", "round_count": 1,
        "lineage": [{"parent_group_id": "parent", "child_group_ids": ["child"],
            "retained_count": 1, "moved_count": 1, "model_explanation": "PRIVATE MODEL OUTPUT"}],
        "stops": [{"group_id": "parent", "code": "replacement_requires_review", "reason": "PRIVATE RAW"}],
        "approved": True, "raw_payload": "PRIVATE SOURCE"}
    expected = {"schema_version": "parser-auto-regroup-v1", "job_id": "job1", "grouping_source": "automatic", "round_count": 1,
        "lineage": [{"parent_group_id": "parent", "child_group_ids": ["child"], "retained_count": 1, "moved_count": 1}],
        "stops": [{"group_id": "parent", "code": "replacement_requires_review"}]}
    assert project_automatic_regrouping(value) == expected
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        state["automatic_regrouping"] = value
        common.store_state(row, client.app.state.crypto, state)
        db.commit()
    response = client.get(PREFIX + f"/sessions/{session['id']}")
    assert response.status_code == 200 and response.json()["automatic_regrouping"] == expected
    assert "PRIVATE" not in json.dumps(response.json()["automatic_regrouping"])
    assert response.json()["groups_confirmed"] is False


@pytest.mark.parametrize("patch", [
    {"round_count": 2}, {"round_count": True}, {"job_id": "PRIVATE /id"},
    {"stops": [{"code": "PRIVATE ERROR"}]},
    {"lineage": [{"parent_group_id": "p", "child_group_ids": ["p"], "retained_count": 1, "moved_count": 1}]},
    {"lineage": [{"parent_group_id": "p", "child_group_ids": ["c", "c"], "retained_count": 1, "moved_count": 2}]},
    {"lineage": [{"parent_group_id": "p", "child_group_ids": ["c"], "retained_count": 100, "moved_count": 1}]},
])
def test_invalid_grouping_history_is_omitted(patch):
    value = {"schema_version": "parser-auto-regroup-v1", "job_id": "job1", "round_count": 0,
             "lineage": [], "stops": []}
    value.update(patch)
    assert project_automatic_regrouping(value) is None


def test_unsuccessful_automatic_grouping_attempt_keeps_its_fixed_stop_reason():
    value = {"schema_version": "parser-auto-regroup-v1", "job_id": "job1", "round_count": 1,
        "lineage": [], "stops": [{"group_id": None, "code": "context_budget"}]}
    result = project_automatic_regrouping(value)
    assert result["round_count"] == 1 and result["lineage"] == []
    assert result["stops"] == [{"group_id": None, "code": "context_budget"}]
    assert "grouping_source" not in result, "an attempt alone does not change membership provenance"
    assert project_automatic_regrouping(value, membership_is_automatic=True)["grouping_source"] == "automatic"


@pytest.mark.parametrize("later_edit", [None, "expectations", "groups", "confirmation"])
def test_pure_preview_preserves_final_progress_but_a_real_edit_breaks_the_binding(client, later_edit):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    record = _insert_job(client, session, status="completed")
    with client.app.state.session_factory() as db:
        job = db.get(ParserWorkbenchJob, record["id"])
        result = common._decrypt(client.app.state.crypto, job.result_ciphertext)
        result["live_progress"].update(phase="completed", passed=2, failed=0)
        result["live_progress"]["cases"][1].update(status="passed", match_status="matched", code="parser_rule_qualified")
        job.result_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(result))
        job.metadata_json = {**job.metadata_json, "applied_revision": session["revision"]}
        job.session_revision = session["revision"] - 1
        db.commit()
    original_revision = session["revision"]
    original_groups = session["groups"]
    for _ in range(2):
        response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
        assert response.status_code == 200, response.text
        session = response.json()
        assert session["groups"] == original_groups
        current = next(item for item in session["jobs"] if item["id"] == record["id"])
        assert current["summary"]["progress"]["phase"] == "completed"
        assert current["summary"]["progress_revision"] == session["revision"]
        assert current["summary"]["applied_revision"] == original_revision
        assert current["session_revision"] == original_revision - 1
    with client.app.state.session_factory() as db:
        workbench = db.get(ParserWorkbench, session["id"])
        assert workbench.input_ciphertext == record["input_ciphertext"]
        before_get = dict(db.get(ParserWorkbenchJob, record["id"]).metadata_json)
    response = client.get(PREFIX + f"/sessions/{session['id']}/jobs")
    assert response.status_code == 200
    with client.app.state.session_factory() as db:
        assert db.get(ParserWorkbenchJob, record["id"]).metadata_json == before_get
    if later_edit is None:
        return
    payload = {"expected_revision": session["revision"]}
    if later_edit == "expectations":
        response = client.put(PREFIX + f"/sessions/{session['id']}/expectations", json={**payload,
            "items": [{"case_id": record["authoring"][0], "fields": {"method": {"state": "present", "value": "GET"}}}]})
    elif later_edit == "groups":
        response = client.post(PREFIX + f"/sessions/{session['id']}/groups", json={**payload,
            "groups": [{key: value for key, value in group.items() if key in {
                "group_id", "name", "waf_vendor", "case_ids", "rule", "content_scope", "framing", "format_confirmation"}}
                for group in session["groups"]]})
    else:
        response = client.post(PREFIX + f"/sessions/{session['id']}/groups/{session['groups'][0]['group_id']}/confirmation",
            json={**payload, "scope": False, "framing": False})
    assert response.status_code == 200, response.text
    session = response.json()
    response = client.post(PREFIX + f"/sessions/{session['id']}/preview", json={"expected_revision": session["revision"]})
    assert response.status_code == 200, response.text
    assert "progress" not in next(item for item in response.json()["jobs"] if item["id"] == record["id"])["summary"]
    with client.app.state.session_factory() as db:
        assert db.get(ParserWorkbenchJob, record["id"]).metadata_json["progress_view_revision"] == before_get["progress_view_revision"]


def test_manual_group_confirmation_updates_automatic_source_and_preserves_its_history(client):
    login(client)
    session = groups(client, create(client), rule=v2_rule())
    history = {"schema_version": "parser-auto-regroup-v1", "job_id": "job1", "round_count": 1,
        "lineage": [{"parent_group_id": "parent", "child_group_ids": ["format1"],
                     "retained_count": 0, "moved_count": 2}], "stops": []}
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        _, state = common.documents(row, client.app.state.crypto)
        assert "groups_confirmation_source" not in state, "old records gain no provenance key"
        state.update(groups_confirmation_source="automatic_regroup", automatic_regrouping=history)
        state.pop("groups_confirmed_by", None)
        state.pop("groups_confirmed_at", None)
        row.state_ciphertext = client.app.state.crypto.encrypt_text(common.canonical(state))
        db.commit()
    session = groups(client, session, rule=v2_rule())
    with client.app.state.session_factory() as db:
        _, state = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
        assert state["groups_confirmation_source"] == "human"
        assert state["groups_confirmed_by"] == "admin" and state["groups_confirmed_at"]
        assert state["automatic_regrouping"] == history
