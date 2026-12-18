"""Exercise the administrator's code comparison with synthetic captures only."""
import json

from sqlalchemy import func, select

from app.models import AccessAudit, Analysis, ParserJob, ParserWorkbench, ParserWorkbenchJob, ValidationDatasetItem, ValidationDatasetVersion
from app.schemas import AnalysisInput
from app.services.analysis import enqueue_analysis
from app.services import parser_code_probe
from app.services.parser_code_probe import MAX_REQUEST_BYTES, MAX_SOURCE_BYTES
from test_parser_workbench import PREFIX, login
from test_parser_workbench_dataset_references import _dataset
from test_test_runs import direct, upload

COMPARE = PREFIX + "/compare-code"
DATASET_COMPARE = COMPARE + "/dataset"
CATALOG = PREFIX + "/code-parsers"
TEST_LOGS = PREFIX + "/code-test-runs/{}/logs"
V3 = "generic-http-v3"
V5 = "generic-http-v5"
V6 = "generic-http-v6"
V7 = "generic-http-v7"


def test_local_comparison_is_admin_only_and_does_not_create_jobs(client, service_headers):
    raw = "GET /주문?q=1 HTTP/1.1#015#12Host: example.invalid#015#12#015#12body /@/"
    payload = {"engine_versions": [V3, V5], "raw_payload": raw}
    assert client.get(CATALOG).status_code == 401
    assert client.post(COMPARE, json=payload).status_code == 401
    assert client.get(CATALOG, headers=service_headers).status_code == 403
    assert client.post(COMPARE, headers=service_headers, json=payload).status_code == 403
    login(client)

    response = client.get(CATALOG)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    catalog = response.json()
    assert [item["engine_version"] for item in catalog["items"]] == [V3, "generic-http-v4", V5, V6, V7]
    assert catalog["items"][-1]["version_id"] is None
    assert catalog["limits"]["source_bytes"] == MAX_SOURCE_BYTES

    response = client.post(COMPARE, json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["source"] is None and result["raw_payload"] == raw
    assert result["source_bytes"] == len(raw.encode())
    before, after = result["results"]
    assert before["parsed"]["protocol"] is None
    assert after["parsed"]["headers"] == {"host": ["example.invalid"]}
    assert after["parsed"]["body"] == "body /@/"
    start, end = after["parsed"]["raw_source_spans"]["protocol"][0]
    assert raw[start:end] == after["parsed"]["protocol"] == "HTTP/1.1"
    assert "protocol" in result["changed_fields"] and after["valid_source_spans"] is True

    with client.app.state.session_factory() as db:
        assert all(db.scalar(select(func.count()).select_from(model)) == 0
                   for model in (ParserJob, ParserWorkbench, ParserWorkbenchJob))
        entry = db.scalar(select(AccessAudit).where(AccessAudit.action == "compare_code_parsers"))
        assert entry.resource_id == "manual" and entry.actor_kind == "admin_session"


def test_comparison_rejects_bad_requests_and_strict_byte_limits(client):
    login(client)
    marker = "do-not-echo-untrusted-input"
    malformed = [
        {"engine_versions": ["vendor-payload-v5"], "raw_payload": marker},
        {"engine_versions": [V3, V3], "raw_payload": marker},
        {"engine_versions": [], "raw_payload": marker},
        {"engine_versions": [V3], "raw_payload": marker, "another": marker},
        {"engine_versions": [V3], "raw_payload": marker, "source": {"test_run_id": "fixture", "case_id": "fixture"}},
    ]
    for payload in malformed:
        response = client.post(COMPARE, json=payload)
        assert response.status_code == 422 and response.json() == {"detail": "parser_code_input_invalid"}
        assert marker not in response.text
    payload = {"engine_versions": [V3], "raw_payload": "가" * (MAX_SOURCE_BYTES // 3 + 1)}
    response = client.post(COMPARE, json=payload)
    assert response.status_code == 413 and response.json() == {"detail": "parser_source_size_limit"}
    response = client.post(COMPARE, content=b" " * (MAX_REQUEST_BYTES + 1))
    assert response.status_code == 413 and response.json() == {"detail": "parser_source_size_limit"}


def test_empty_body_is_distinct_from_unread_body(client):
    login(client)
    raw = "GET /empty HTTP/1.1#015#12#015#12"
    response = client.post(COMPARE, json={"engine_versions": [V3, V5], "raw_payload": raw})
    assert response.status_code == 200, response.text
    result = response.json()
    before, after = [row["parsed"] for row in result["results"]]
    assert before["body"] == after["body"] == ""
    assert (before["body_status"], after["body_status"]) == ("unrecognized", "absent")
    assert "body" not in before["raw_source_spans"]
    assert after["raw_source_spans"]["body"] == [[len(raw), len(raw)]]
    assert "body" in result["changed_fields"]


def test_v6_body_correction_compares_with_the_original_capture(client):
    login(client)
    head = "GET /catalog?q=1 HTTP/1.1#015#12Host: example.invalid"
    for suffix, previous in [("", "unrecognized"), ('#015#12#015#12" /@/', "present")]:
        raw = head + suffix
        response = client.post(COMPARE, json={"engine_versions": [V5, V6], "raw_payload": raw})
        assert response.status_code == 200, response.text
        result = response.json()
        baseline, candidate = result["results"]
        before, after = baseline["parsed"], candidate["parsed"]
        assert result["raw_payload"] == raw and "body" in result["changed_fields"]
        assert (before["body_status"], after["body_status"]) == (previous, "absent")
        assert after["body"] == ""
        assert candidate["comparison_status"] == "success"
        assert (before["query_status"], after["query_status"]) == ("present", "present")
        if not suffix:
            assert baseline["comparison_status"] == after["parse_status"] == "partial"
            assert "headers_terminator_missing" in after["warnings"]


def test_dataset_comparison_checks_exact_membership_and_audits_source(client):
    login(client)
    _, version_id, captures = _dataset(client, 1)
    _, other_version_id, _ = _dataset(client, 1)
    case_id, raw = next(iter(captures.items()))
    source = {"dataset_version_id": version_id, "case_id": case_id}
    response = client.post(COMPARE, json={"engine_versions": [V3], "source": source})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["raw_payload"] == raw and result["changed_fields"] == []
    assert result["source"] == {"kind": "dataset_version", "case_id": case_id, "case_name": "Synthetic case 1"}
    assert "reference_verdict" not in response.text and "Synthetic marker" not in response.text
    response = client.post(COMPARE, json={"engine_versions": [V3],
        "source": {**source, "dataset_version_id": other_version_id}})
    assert response.status_code == 409 and response.json()["detail"] == "parser_source_membership_changed"
    with client.app.state.session_factory() as db:
        entry = db.scalar(select(AccessAudit).where(AccessAudit.action == "read_raw_for_code_parser"))
        assert entry.resource_id == case_id and entry.resource_type == "validation_dataset_item"


def test_whole_dataset_comparison_returns_ordered_counts_and_lazy_detail(client, service_headers, monkeypatch):
    request = {"engine_versions": [V3, V5], "dataset_version_id": "fixture"}
    assert client.post(DATASET_COMPARE, json=request).status_code == 401
    assert client.post(DATASET_COMPARE, headers=service_headers, json=request).status_code == 403
    login(client)
    _, version_id, captures = _dataset(client, 8)
    case_ids = list(captures)
    crypto = client.app.state.crypto
    raw_examples = [
        "GET /fixture HTTP/1.1\r\nHost: example.invalid\r\n\r\n",
        "GET /fixture HTTP/1.1#015#12Host: example.invalid#015#12#015#12sample",
        "unrecognized-fixture",
        "a" * (MAX_SOURCE_BYTES + 1),
        7,
        "\ud800",
    ]
    with client.app.state.session_factory() as db:
        for identifier, raw in zip(case_ids, raw_examples):
            db.get(ValidationDatasetItem, identifier).event_ciphertext = crypto.encrypt_text(json.dumps({
                "payload": raw, "reference_verdict": "true_positive", "signature": "Synthetic marker",
            }))
        db.get(ValidationDatasetItem, case_ids[6]).event_ciphertext = "not-a-valid-encrypted-capture"
        db.get(ValidationDatasetItem, case_ids[7]).event_ciphertext = "x" * (parser_code_probe.workbench.MAX_PREVIEW_CIPHERTEXT_BYTES + 1)
        db.get(ValidationDatasetVersion, version_id).item_version_ids = list(reversed(case_ids))
        db.commit()
    monkeypatch.setattr(parser_code_probe, "DATASET_READ_BATCH_SIZE", 2)

    response = client.post(DATASET_COMPARE, json={**request, "dataset_version_id": version_id})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert all(value not in response.text for value in ("/fixture", "Synthetic marker", "reference_verdict", "ciphertext"))
    result = response.json()
    assert result["dataset_version_id"] == version_id and result["engine_versions"] == [V3, V5]
    assert result["total"] == len(case_ids)
    assert result["counts"] == {
        V3: {"success": 1, "partial": 1, "failed": 1, "unavailable": 5},
        V5: {"success": 2, "partial": 0, "failed": 1, "unavailable": 5},
    }
    assert [row["case_id"] for row in result["items"]] == list(reversed(case_ids))
    assert [row["error_code"] for row in reversed(result["items"])] == [
        None, None, None, "parser_source_size_limit", "parser_source_invalid", "parser_source_invalid",
        "parser_workbench_data_unreadable", "parser_source_size_limit",
    ]
    assert result["items"][0] == {"case_id": case_ids[-1], "case_name": "Synthetic case 8",
        "statuses": {V3: "unavailable", V5: "unavailable"}, "error_code": "parser_source_size_limit"}
    with client.app.state.session_factory() as db:
        audit = db.scalars(select(AccessAudit).where(AccessAudit.action == "compare_code_parser_dataset")).one()
        assert (audit.actor_kind, audit.resource_id, audit.resource_type) == ("admin_session", version_id, "validation_dataset_version")
        actions = db.scalars(select(AccessAudit.action)).all()
        assert "read_raw_for_code_parser" not in actions
        assert all(db.scalar(select(func.count()).select_from(model)) == 0
                   for model in (ParserJob, ParserWorkbench, ParserWorkbenchJob))

    response = client.post(COMPARE, json={"engine_versions": [V3, V5],
        "source": {"dataset_version_id": version_id, "case_id": case_ids[1]}})
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["raw_payload"] == raw_examples[1]
    assert {row["engine_version"]: row["comparison_status"] for row in detail["results"]} == result["items"][-2]["statuses"]


def test_v7_mixed_dataset_uses_one_engine_and_returns_original_positions_only_in_detail(client):
    login(client)
    plain = "GET /orders HTTP/1.1#015#012Host: example.test"
    prefix = "category|device😀|기록||"
    _, version_id, cases = _dataset(client, 2)
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        for identifier, raw in zip(cases, (plain, prefix + plain), strict=True):
            db.get(ValidationDatasetItem, identifier).event_ciphertext = crypto.encrypt_text(json.dumps({"payload": raw}))
        db.commit()
    response = client.post(DATASET_COMPARE, json={"engine_versions": [V6, V7], "dataset_version_id": version_id})
    assert response.status_code == 200
    batch = response.json()
    assert "category|" not in response.text and "request_partition" not in response.text
    assert batch["counts"][V6]["success"] == 1 and batch["counts"][V7]["success"] == 2
    row = next(item for item in batch["items"] if item["statuses"][V6] == "failed")
    detail = client.post(COMPARE, json={"engine_versions": [V7], "source": {
        "dataset_version_id": version_id, "case_id": row["case_id"]}})
    assert detail.status_code == 200 and detail.headers["Cache-Control"] == "no-store"
    data = detail.json()
    result = data["results"][0]
    assert result["valid_source_spans"] and result["comparison_status"] == "success"
    start, end = result["parsed"]["request_partition"]["request_span"]
    assert data["raw_payload"][:start] == prefix and data["raw_payload"][start:end] == plain


def test_recognized_absence_and_unread_fields_have_consistent_detail_and_batch_status(client):
    login(client)
    examples = [
        ("GET /sample HTTP/1.1\r\nHost: example.invalid\r\n", "partial", "success", "absent", "absent"),
        ("POST /sample HTTP/1.1\r\nContent-Length: 4\r\n\r\n", "success", "partial", "absent", "unrecognized"),
        ("GET /sample?q=1 HTTP/1.1\r\nHost: example.invalid\r\nX-Cli", "partial", "partial", "present", "unrecognized"),
        ("unrecognized-fixture", "failed", "failed", "unrecognized", "unrecognized"),
    ]
    _, version_id, captures = _dataset(client, len(examples))
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        for case_id, (raw, *_expected) in zip(captures, examples, strict=True):
            db.get(ValidationDatasetItem, case_id).event_ciphertext = crypto.encrypt_text(json.dumps({"payload": raw}))
        db.commit()

    response = client.post(DATASET_COMPARE, json={"engine_versions": [V6], "dataset_version_id": version_id})
    assert response.status_code == 200, response.text
    batch = response.json()
    assert batch["counts"][V6] == {"success": 1, "partial": 2, "failed": 1, "unavailable": 0}
    for row, case in zip(batch["items"], examples, strict=True):
        raw, runtime_status, comparison_status, query_status, body_status = case
        response = client.post(COMPARE, json={"engine_versions": [V6],
            "source": {"dataset_version_id": version_id, "case_id": row["case_id"]}})
        assert response.status_code == 200, response.text
        result = response.json()["results"][0]
        assert response.json()["raw_payload"] == raw
        assert result["comparison_status"] == row["statuses"][V6] == comparison_status
        parsed = result["parsed"]
        assert (parsed["parse_status"], parsed["query_status"], parsed["body_status"]) == (runtime_status, query_status, body_status)


def test_whole_dataset_comparison_rejects_invalid_input_and_cross_dataset_membership(client):
    login(client)
    _, version_id, captures = _dataset(client, 2)
    _, _, other_captures = _dataset(client, 1)
    request = {"engine_versions": [V5], "dataset_version_id": version_id}
    response = client.post(DATASET_COMPARE, json={**request, "engine_versions": [V5, V5]})
    assert response.status_code == 422 and response.json() == {"detail": "parser_code_input_invalid"}
    response = client.post(DATASET_COMPARE, json={**request, "raw_payload": "synthetic-do-not-echo"})
    assert response.status_code == 422 and response.json() == {"detail": "parser_code_input_invalid"}
    response = client.post(DATASET_COMPARE, json={**request, "dataset_version_id": "fixture-unknown"})
    assert response.status_code == 404 and response.json() == {"detail": "parser_dataset_version_not_found"}

    with client.app.state.session_factory() as db:
        db.get(ValidationDatasetVersion, version_id).item_version_ids = [next(iter(captures)), next(iter(other_captures))]
        db.commit()
    response = client.post(DATASET_COMPARE, json=request)
    assert response.status_code == 409 and response.json() == {"detail": "parser_dataset_version_unavailable"}


def test_whole_dataset_comparison_audits_after_a_concurrent_sqlite_write(client, monkeypatch):
    login(client)
    _, version_id, _ = _dataset(client, 1)
    dataset_version = parser_code_probe.workbench._dataset_version
    parse = parser_code_probe.parse_capture_payload

    def open_read_snapshot(db, identifier):
        db.connection().exec_driver_sql("BEGIN")
        return dataset_version(db, identifier)

    def parse_after_concurrent_write(*args):
        with client.app.state.session_factory() as db:
            db.add(AccessAudit(actor_kind="admin_session", actor_id="fixture", action="synthetic_concurrent_access",
                               resource_type="validation_dataset_version", resource_id=version_id))
            db.commit()
        return parse(*args)

    monkeypatch.setattr(parser_code_probe.workbench, "_dataset_version", open_read_snapshot)
    monkeypatch.setattr(parser_code_probe, "parse_capture_payload", parse_after_concurrent_write)
    response = client.post(DATASET_COMPARE, json={"engine_versions": [V5], "dataset_version_id": version_id})
    assert response.status_code == 200, response.text
    with client.app.state.session_factory() as db:
        actions = db.scalars(select(AccessAudit.action).where(AccessAudit.resource_id == version_id)).all()
        assert set(actions) == {"synthetic_concurrent_access", "compare_code_parser_dataset"}


def test_test_run_comparison_uses_selected_analysis_in_its_current_cohort(client, event_payload):
    login(client)
    first = direct(client, event_payload, case_name="Synthetic HTTP source")
    second = direct(client, event_payload)
    case_id = first["items"][0]["analysis_id"]
    source = {"test_run_id": first["id"], "case_id": case_id}
    response = client.post(COMPARE, json={"engine_versions": [V3], "source": source})
    assert response.status_code == 200, response.text
    assert response.json()["raw_payload"] == event_payload["payload"]
    assert response.json()["source"] == {"kind": "test_run", "case_id": case_id, "case_name": "Synthetic HTTP source"}
    response = client.post(COMPARE, json={"engine_versions": [V3], "source": {**source, "test_run_id": second["id"]}})
    assert response.status_code == 409 and response.json()["detail"] == "parser_source_membership_changed"


def test_code_test_logs_returns_all_current_accepted_cases_without_decrypting_payloads(
        client, event_payload, service_headers, monkeypatch):
    missing = TEST_LOGS.format("synthetic-missing")
    for headers, status in (({}, 401), (service_headers, 403)):
        denied = client.get(missing, headers=headers)
        assert denied.status_code == status and denied.headers["cache-control"] == "no-store"
    login(client)
    response = client.get(missing)
    assert response.status_code == 404 and response.json() == {"detail": "parser_test_run_not_found"}

    raw = "GET /synthetic-private-capture HTTP/1.1\r\nHost: example.invalid\r\n\r\n"
    events = [{**event_payload, "event_id": f"case-{index}", "payload": raw, "case_name": f"합성 로그 {index}",
               "expected_verdict": "false_positive"} for index in range(16)]
    del events[3]["case_name"]
    rejected = {**event_payload, "event_id": "case-rejected", "src_port": "invalid", "case_name": "합성 거절"}
    run = upload(client, [*events[:5], events[0], rejected, *events[5:]])
    assert (run["accepted"], run["duplicates"], run["rejected"]) == (16, 1, 1)
    expected = [{"case_id": item["analysis_id"], "case_name": item["case_name"]}
                for item in run["items"] if item["ingest_status"] == "accepted"]
    previous = expected[0]["case_id"]
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        child, _ = enqueue_analysis(db, crypto, "synthetic-parser-retry",
            AnalysisInput.model_validate({**event_payload, "payload": raw}), analysis_purpose="test")
        child.retry_of_analysis_id = previous
        db.commit()
        retry_id = child.id
    expected[0]["case_id"] = retry_id

    def unexpected_decryption(_ciphertext):
        raise AssertionError("listing test cases must not decrypt payloads")

    path = TEST_LOGS.format(run["id"])
    with monkeypatch.context() as patch:
        patch.setattr(crypto, "decrypt_text", unexpected_decryption)
        response = client.get(path)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json() == {"test_run_id": run["id"], "total": 16, "items": expected}
    assert expected[3]["case_name"] is None
    assert "synthetic-private-capture" not in response.text
    assert "false_positive" not in response.text
    with client.app.state.session_factory() as db:
        entry = db.scalars(select(AccessAudit).where(AccessAudit.action == "list_code_parser_test_logs")).one()
        assert (entry.resource_id, entry.resource_type, entry.actor_kind) == (run["id"], "test_run", "admin_session")

    for case_id, status in ((previous, 409), (retry_id, 200)):
        compared = client.post(COMPARE, json={"engine_versions": [V6],
            "source": {"test_run_id": run["id"], "case_id": case_id}})
        assert compared.status_code == status, compared.text


def test_code_test_logs_does_not_silently_truncate_an_over_limit_test(client, event_payload, monkeypatch):
    login(client)
    run = upload(client, [event_payload, {**event_payload, "event_id": "other-case"}])
    monkeypatch.setattr(parser_code_probe, "MAX_TEST_ITEMS", 1)
    response = client.get(TEST_LOGS.format(run["id"]))
    assert response.status_code == 413 and response.json() == {"detail": "parser_test_run_too_large"}
