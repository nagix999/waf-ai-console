"""System timestamps change presentation only. Event contents are opaque."""
from datetime import UTC, datetime, timedelta
import logging

from app.dashboard_schemas import DashboardWindow
from app.models import Analysis
from app.operational_logging import KstLogFormatter
from app.time_display import as_kst


def test_json_serialization_crosses_midnight_once_and_preserves_datetime_contract():
    instant = datetime(2026, 12, 31, 15, 0, 0, 123456, tzinfo=UTC)
    stamp = "2027-01-01T00:00:00.123456+09:00"
    window = DashboardWindow(days=1, created_from=instant.replace(tzinfo=None), created_to=instant + timedelta(days=1))
    assert window.model_dump()["created_from"] == instant
    assert window.model_dump(mode="json")["created_from"] == stamp
    assert as_kst(datetime.fromisoformat(stamp)).isoformat() == stamp
    assert DashboardWindow.model_json_schema(mode="serialization")["properties"]["created_from"]["format"] == "date-time"


def test_event_input_is_not_rewritten_and_sqlite_retains_utc(client, event_payload, service_headers):
    raw = "2026-12-31T15:00:00Z"
    event = dict(event_payload, future_vendor_field=raw, payload="fixture " + raw)
    created = client.post("/api/v1/analyses?wait_seconds=0", headers=service_headers, json=event)
    assert created.status_code == 202
    body = created.json()
    assert body["created_at"].endswith("+09:00")
    assert body["completed_at"] is None
    with client.app.state.session_factory() as db:
        row = db.get(Analysis, body["id"])
        assert row.created_at.replace(tzinfo=UTC) == datetime.fromisoformat(body["created_at"])
        assert row.extra_fields["future_vendor_field"] == raw
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-password"}).status_code == 200
    original = client.get(f"/api/v1/analyses/{body['id']}/event").json()
    assert original["payload"] == event["payload"] and original["extra_fields"]["future_vendor_field"] == raw
    assert client.get("/api/v1/audit-logs").json()[0]["created_at"].endswith("+09:00")
    runtime = client.get("/api/v1/admin/runtime/status").json()
    assert runtime["updated_at"].endswith("+09:00")
    assert runtime["request_volume_series"][0]["from"].endswith("+09:00")
    assert runtime["recent_analyses"][0]["created_at"] == body["created_at"]


def test_log_time_is_kst_with_original_format_and_level():
    record = logging.LogRecord("uvicorn", logging.INFO, "", 0, "synthetic %s", ("request",), None)
    record.created = datetime(2026, 12, 18, 4, 23, tzinfo=UTC).timestamp()
    formatter = KstLogFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
    assert formatter.format(record) == "2026-12-18T13:23:00.000+09:00 uvicorn INFO synthetic request"
