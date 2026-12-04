"""Exercise the administrator's code comparison with synthetic captures only."""
from sqlalchemy import func, select

from app.models import AccessAudit, ParserJob, ParserWorkbench, ParserWorkbenchJob
from app.services.parser_code_probe import MAX_REQUEST_BYTES, MAX_SOURCE_BYTES
from test_parser_workbench import PREFIX, login
from test_parser_workbench_dataset_references import _dataset
from test_test_runs import direct

COMPARE = PREFIX + "/compare-code"
CATALOG = PREFIX + "/code-parsers"
V3 = "generic-http-v3"
V5 = "generic-http-v5"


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
    assert [item["engine_version"] for item in catalog["items"]] == [V3, "generic-http-v4", V5]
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
    assert "body" not in before["raw_source_spans"]
    assert after["raw_source_spans"]["body"] == [[len(raw), len(raw)]]
    assert "body" in result["changed_fields"]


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
