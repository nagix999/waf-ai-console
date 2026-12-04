"""Ensure new dataset workbenches preserve immutable intake and lazy log access."""
import json
import string
import uuid

from sqlalchemy import event, select

from app.models import (AccessAudit, ParserWorkbench, ValidationDataset, ValidationDatasetItem,
                        ValidationDatasetVersion, utcnow)
from app.services import parser_workbench as common, parser_workbench_v2 as workbench
from test_parser_workbench import PREFIX, login, raw


def _dataset(client, count):
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        dataset = ValidationDataset(name="Synthetic parser dataset", created_by="admin")
        db.add(dataset)
        db.flush()
        items, payloads = [], {}
        for index in range(count):
            path = f"/fixture/{string.ascii_lowercase[index // 26]}/{string.ascii_lowercase[index % 26]}"
            payload = raw(path)
            item = ValidationDatasetItem(dataset_id=dataset.id, item_id=str(uuid.uuid4()), revision=1,
                event_ciphertext=crypto.encrypt_text(json.dumps({"payload": payload, "waf_vendor": "SyntheticVendor",
                    "reference_verdict": "true_positive", "signature": "Synthetic marker"})),
                schema_snapshot_ciphertext=crypto.encrypt_text("{}"), encryption_key_version=crypto.key_version,
                input_hash=str(index), case_name=f"Synthetic case {index + 1}",
                internal_only=index == 0, created_by="admin")
            db.add(item)
            db.flush()
            items.append(item.id)
            payloads[item.id] = payload
        version = ValidationDatasetVersion(dataset_id=dataset.id, revision=1, name=dataset.name, description="",
            item_version_ids=items, created_by="admin")
        db.add(version)
        db.commit()
        return dataset.id, version.id, payloads


def _create(client, version_id, payloads, *, summary=True, **extra):
    url = PREFIX + "/sessions" + ("?view=summary" if summary else "")
    response = client.post(url, json={"workbench_version": 2,
        "source": {"dataset_version_id": version_id, "case_ids": list(payloads)}, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_hundred_case_summary_is_lazy_and_only_reads_one_visible_payload(client, monkeypatch):
    login(client)
    _, version_id, payloads = _dataset(client, 100)
    baseline_calls = []
    parse = workbench.parse_version_payload

    def counted_parse(raw, *args, **kwargs):
        baseline_calls.append(raw)
        return parse(raw, *args, **kwargs)

    decrypt = common._decrypt
    payload_decrypts = []

    def counted_decrypt(crypto, ciphertext):
        result = decrypt(crypto, ciphertext)
        if "payload" in result:
            payload_decrypts.append(result["payload"])
        return result

    monkeypatch.setattr(workbench, "parse_version_payload", counted_parse)
    monkeypatch.setattr(common, "_decrypt", counted_decrypt)
    session = _create(client, version_id, payloads)
    assert session["view"] == "summary" and len(session["cases"]) == 100
    assert baseline_calls == []
    assert payload_decrypts == list(payloads.values())
    assert all("raw_payload" not in item and "baseline" not in item for item in session["cases"])
    url = PREFIX + f"/sessions/{session['id']}"
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        manifest = decrypt(crypto, row.input_ciphertext)
    assert manifest["source_storage"] == common.DATASET_REFERENCE_STORAGE
    assert manifest["source_summary"]["dataset_version_id"] == version_id
    assert {case["source_ref"] for case in manifest["cases"]} == set(payloads)
    assert all(len(case["payload_sha256"]) == 64 and "raw_payload" not in case for case in manifest["cases"])
    assert "reference_verdict" not in json.dumps(manifest)
    payload_decrypts.clear()
    assert client.get(url + "?view=summary").json()["cases"] == session["cases"]
    assert baseline_calls == [] and payload_decrypts == []

    visible = next(case for case in manifest["cases"] if case["role"] == "authoring")
    hidden = next(case for case in manifest["cases"] if case["role"] == "holdout")
    hidden_response = client.get(url + f"/cases/{hidden['case_id']}?expected_revision=1")
    assert hidden_response.status_code == 422 and hidden_response.json()["detail"] == "parser_holdout_hidden"
    assert client.get(url + f"/cases/{visible['case_id']}?expected_revision=2").status_code == 409
    assert client.get(url + "/cases/unknown?expected_revision=1").status_code == 404
    assert baseline_calls == [] and payload_decrypts == []

    case_url = url + f"/cases/{visible['case_id']}?expected_revision=1"
    with client.app.state.session_factory() as db:
        row = db.get(ParserWorkbench, session["id"])
        assert common.documents(row, crypto, load_payloads=False)[0] == manifest
    response = client.get(case_url)
    assert response.status_code == 200
    result = response.json()
    assert result["case"]["raw_payload"] == payloads[visible["source_ref"]]
    assert set(result) == {"revision", "case", "expectation"} and result["expectation"] is None
    assert payload_decrypts == baseline_calls == [result["case"]["raw_payload"]]
    with client.app.state.session_factory() as db:
        entry = db.scalar(select(AccessAudit).where(AccessAudit.action == "view_parser_workbench_case_raw"))
        assert entry.resource_id == visible["case_id"] and entry.actor_kind == "admin_session"
    client.cookies.clear()
    assert client.get(case_url).status_code == 401


def test_dataset_split_runs_before_the_sqlite_write_transaction(client, monkeypatch):
    login(client)
    _, version_id, payloads = _dataset(client, 3)
    with client.app.state.session_factory() as db:
        engine = db.get_bind()
    transactions = []
    split = workbench.split_cases

    def track_begin(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith("BEGIN"):
            transactions.append(statement)

    def tracked_split(*args, **kwargs):
        assert transactions == ["BEGIN"]
        return split(*args, **kwargs)

    event.listen(engine, "before_cursor_execute", track_begin)
    monkeypatch.setattr(workbench, "split_cases", tracked_split)
    try:
        _create(client, version_id, payloads)
    finally:
        event.remove(engine, "before_cursor_execute", track_begin)
    assert transactions == ["BEGIN", "BEGIN IMMEDIATE"]


def test_existing_manifest_replays_old_immutable_version_after_soft_delete(client):
    login(client)
    dataset_id, version_id, payloads = _dataset(client, 3)
    first = _create(client, version_id, payloads, summary=False)
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        db.get(ValidationDataset, dataset_id).deleted_at = utcnow()
        db.commit()
        row = db.get(ParserWorkbench, first["id"])
        hydrated, _ = common.documents(row, crypto)
    assert {case["source_ref"]: case["raw_payload"] for case in hydrated["cases"]} == payloads
    response = client.get(PREFIX + f"/sessions/{first['id']}")
    assert response.status_code == 200
    assert response.json()["cases"] == first["cases"]
    removed = client.post(PREFIX + "/sessions?view=summary", json={
        "workbench_version": 2, "source": {"dataset_version_id": version_id, "case_ids": list(payloads)}})
    assert removed.status_code == 404 and removed.json()["detail"] == "parser_dataset_version_not_found"


def test_summary_preserves_mutation_revision_and_only_returns_expectation_states(client):
    login(client)
    _, version_id, payloads = _dataset(client, 3)
    session = _create(client, version_id, payloads)
    url = PREFIX + f"/sessions/{session['id']}"
    case = next(case for case in session["cases"] if case["role"] == "authoring")
    response = client.put(url + "/expectations?view=summary", json={"expected_revision": session["revision"],
        "items": [{"case_id": case["case_id"], "fields": {"body": {"state": "present", "value": "synthetic expected"}}}]})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["expectations"] == [{"case_id": case["case_id"], "fields": {"body": {"state": "present"}}}]
    detail = client.get(url + f"/cases/{case['case_id']}?expected_revision={result['revision']}").json()
    assert detail["expectation"]["fields"]["body"]["value"] == "synthetic expected"


def test_manifest_detects_different_payload_under_same_item_id(client):
    login(client)
    _, version_id, payloads = _dataset(client, 3)
    session = _create(client, version_id, payloads)
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        manifest, _ = common.documents(db.get(ParserWorkbench, session["id"]), crypto, load_payloads=False)
        case = next(case for case in manifest["cases"] if case["role"] == "authoring")
        item = db.get(ValidationDatasetItem, case["source_ref"])
        item.event_ciphertext = crypto.encrypt_text(json.dumps({"payload": raw("/changed"),
            "waf_vendor": case["waf_vendor"]}))
        db.commit()
    response = client.get(PREFIX + f"/sessions/{session['id']}/cases/{case['case_id']}?expected_revision=1")
    assert response.status_code == 409 and response.json()["detail"] == "parser_dataset_version_unavailable"


def test_independent_mismatch_reaches_workflow_and_requires_human_review(client, monkeypatch):
    from app.services import parser_independent_validation
    from test_parser_workbench_v2 import groups, v2_rule

    login(client)
    _, version_id, payloads = _dataset(client, 3)
    session = groups(client, _create(client, version_id, payloads), rule=v2_rule())
    url = PREFIX + f"/sessions/{session['id']}"
    monkeypatch.setattr(parser_independent_validation, "check_observed_http",
        lambda *args: [{"field": "protocol", "status": "mismatch"}])

    def validate(revision):
        result = client.post(url + "/validate?view=summary", json={"expected_revision": revision})
        assert result.status_code == 200, result.text
        return result.json()

    session = validate(session["revision"])
    assert session["validation_summary"]["independent_mismatches"] == 3
    blocker = session["workflow_summary"]["next_action"]
    assert session["workflow_summary"]["state"] == "independent_field_mismatch"
    assert blocker["kind"] == "review_mismatch" and blocker["field"] == "protocol"
    chosen = client.get(url + f"/cases/{blocker['case_id']}?expected_revision={session['revision']}").json()
    assert chosen["case"]["independent_checks"] == [{"field": "protocol", "status": "mismatch", "reviewed": False}]
    assert chosen["expectation"] is None

    with client.app.state.session_factory() as db:
        frozen, _ = common.documents(db.get(ParserWorkbench, session["id"]), client.app.state.crypto)
    items = [{"case_id": case["case_id"], "fields": {
        "method": {"state": "present", "value": "GET"},
        "uri": {"state": "present", "value": json.loads(case["raw_payload"])["request"].split()[1].split("?")[0]},
    }} for case in frozen["cases"]]
    with_references = client.put(url + "/expectations?view=summary",
        json={"expected_revision": session["revision"], "items": items}).json()
    session = validate(with_references["revision"])
    assert session["validation_summary"]["independent_unreviewed_mismatches"] == 3
    assert session["validation_summary"]["ready"] is False
    response = client.post(url + "/save-candidate",
        json={"expected_revision": session["revision"], "name": "Must review observed field"})
    assert response.status_code == 409 and response.json()["detail"] == "parser_workbench_validation_required"

    for item in items:
        item["fields"]["protocol"] = {"state": "present", "value": "HTTP/1.1"}
    reviewed = client.put(url + "/expectations?view=summary",
        json={"expected_revision": session["revision"], "items": items}).json()
    session = validate(reviewed["revision"])
    assert session["validation_summary"]["independent_mismatches"] == 3
    assert session["validation_summary"]["independent_unreviewed_mismatches"] == 0
    assert session["validation_summary"]["ready"] is True
