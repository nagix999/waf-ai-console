"""Admin capacity reservations only; no model dispatch or real event content."""
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.api.agent_settings import ServerConcurrency
from app.models import (AgentRun, ChangeEvent, ConcurrencyConfiguration,
                        EvidenceEmbeddingProfile, VLLMProfile)
from test_model_profiles import login_admin


URL = "/api/v1/admin/agent-settings/concurrency"
SERVER = "10.0.0.10:8000"


def register(client):
    login_admin(client)
    with client.app.state.session_factory() as db:
        db.add_all(VLLMProfile(name=name, model_name=name, base_url="http://" + SERVER + "/v1")
                   for name in ("Synthetic first", "Synthetic alias"))
        db.commit()
    return client.get(URL).json()


def update(client, current, *, limit=4, reserved=None):
    server = {"server_key": SERVER, "max_calls": limit}
    if reserved is not None:
        server["production_reserved"] = reserved
    return client.put(URL, json={"expected_state_token": current["state_token"],
        "production": 3, "test": 2, "servers": [server]})


def test_reservations_default_to_zero_and_do_not_change_model_assignments(client):
    current = register(client)
    assert len(current["servers"]) == 1
    assert current["servers"][0]["max_calls"] == 1
    assert current["servers"][0]["production_reserved"] == 0
    assert len(current["servers"][0]["profiles"]) == 2
    response = update(client, current, limit=4, reserved=2)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["servers"][0]["max_calls"] == 4
    assert saved["servers"][0]["production_reserved"] == 2
    assert saved["revision"] == current["revision"] + 1
    assert response.headers["cache-control"] == "no-store"
    with client.app.state.session_factory() as db:
        config = db.get(ConcurrencyConfiguration, 1)
        assert config.production_reservations == {SERVER: 2}
        assert config.server_limits == {SERVER: 4}
        assert db.scalar(select(func.count()).select_from(AgentRun)) == 0
        assert list(db.scalars(select(VLLMProfile.status))) == ["draft", "draft"]


def test_omitted_reservation_preserves_effective_value_and_change_history(client):
    initial = register(client)
    first = update(client, initial, limit=4, reserved=2)
    assert first.status_code == 200, first.text
    second = update(client, first.json(), limit=5)
    assert second.status_code == 200, second.text
    assert second.json()["servers"][0]["production_reserved"] == 2
    with client.app.state.session_factory() as db:
        events = list(db.scalars(select(ChangeEvent).where(ChangeEvent.action == "update_concurrency")
                                .order_by(ChangeEvent.created_at)))
        assert len(events) == 2
        assert events[0].before_json["servers"] == [{"server_key": SERVER, "max_calls": 1, "production_reserved": 0}]
        assert events[0].after_json["servers"] == [{"server_key": SERVER, "max_calls": 4, "production_reserved": 2}]
        assert events[1].before_json["servers"] == [{"server_key": SERVER, "max_calls": 4, "production_reserved": 2}]
        assert events[1].after_json["servers"] == [{"server_key": SERVER, "max_calls": 5, "production_reserved": 2}]
        assert db.get(ConcurrencyConfiguration, 1).production_reservations == {SERVER: 2}


@pytest.mark.parametrize("reserved", (None, 2, 3))
def test_lowering_limit_rejects_explicit_or_omitted_invalid_reservation_atomically(client, reserved):
    first = update(client, register(client), limit=4, reserved=2)
    assert first.status_code == 200, first.text
    current = first.json()
    rejected = update(client, current, limit=2, reserved=reserved)
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["detail"] == "concurrency_production_reservation_invalid"
    assert client.get(URL).json() == current
    with client.app.state.session_factory() as db:
        assert db.scalar(select(func.count()).select_from(ChangeEvent)
                         .where(ChangeEvent.action == "update_concurrency")) == 1


@pytest.mark.parametrize("limit,reserved", ((1, 0), (2, 1), (512, 511)))
def test_valid_reservation_boundaries_keep_at_least_one_shared_slot(client, limit, reserved):
    response = update(client, register(client), limit=limit, reserved=reserved)
    assert response.status_code == 200, response.text
    assert response.json()["servers"][0]["production_reserved"] == reserved


def test_explicit_zero_clears_reservation_while_lowering_limit(client):
    first = update(client, register(client), limit=4, reserved=2)
    assert first.status_code == 200, first.text
    second = update(client, first.json(), limit=1, reserved=0)
    assert second.status_code == 200, second.text
    assert second.json()["servers"][0]["production_reserved"] == 0
    with client.app.state.session_factory() as db:
        assert db.get(ConcurrencyConfiguration, 1).production_reservations == {SERVER: 0}


def test_hidden_endpoint_reservations_survive_visible_settings_update(client):
    register(client)
    hidden = "10.0.0.20:8000"
    with client.app.state.session_factory() as db:
        db.add(ConcurrencyConfiguration(id=1, production=1, test=1,
            server_limits={SERVER: 4, hidden: 3}, production_reservations={SERVER: 1, hidden: 2}))
        db.commit()
    response = update(client, client.get(URL).json(), limit=5)
    assert response.status_code == 200, response.text
    with client.app.state.session_factory() as db:
        config = db.get(ConcurrencyConfiguration, 1)
        assert config.production_reservations == {SERVER: 1, hidden: 2}
        assert config.server_limits == {SERVER: 5, hidden: 3}


def test_saved_reservation_participates_in_state_conflict_even_without_revision_change(client):
    first = update(client, register(client), limit=4, reserved=0)
    assert first.status_code == 200, first.text
    stale = first.json()
    with client.app.state.session_factory() as db:
        config = db.get(ConcurrencyConfiguration, 1)
        config.production_reservations = {SERVER: 1}
        db.commit()
    current = client.get(URL).json()
    assert current["state_token"] != stale["state_token"]
    response = update(client, stale, limit=5, reserved=2)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "concurrency_configuration_changed"
    assert client.get(URL).json() == current


def test_embedding_only_endpoint_is_configurable_and_aliases_share_reservation(client):
    login_admin(client)
    with client.app.state.session_factory() as db:
        db.add_all(EvidenceEmbeddingProfile(name=name, base_url="http://" + SERVER + suffix,
                   model_name="BAAI/bge-m3") for name, suffix in (("Synthetic embedding", "/v1"),
                                                               ("Synthetic embedding alias", "/another")))
        db.commit()
    current = client.get(URL).json()
    assert len(current["servers"]) == 1 and len(current["servers"][0]["profiles"]) == 2
    response = update(client, current, limit=3, reserved=1)
    assert response.status_code == 200, response.text
    assert response.json()["servers"][0]["production_reserved"] == 1


@pytest.mark.parametrize("value", (-1, 512, True, False, "1", 1.0, None, [], {}))
def test_reservation_uses_strict_nonnegative_integer_schema(value):
    with pytest.raises(ValidationError):
        ServerConcurrency.model_validate({"server_key": SERVER, "max_calls": 4, "production_reserved": value})


def test_old_client_omission_and_server_list_validation_remain_supported(client):
    current = register(client)
    saved = update(client, current)
    assert saved.status_code == 200, saved.text
    assert saved.json()["servers"][0]["production_reserved"] == 0
    body = {"expected_state_token": saved.json()["state_token"], "production": 3, "test": 2,
            "servers": [{"server_key": "10.0.0.30:8000", "max_calls": 4, "production_reserved": 1}]}
    assert client.put(URL, json=body).json()["detail"] == "concurrency_server_list_changed"
    assert client.get(URL).json() == saved.json()


def test_service_keys_cannot_change_reservations_and_csrf_is_required(client, service_headers):
    assert client.get(URL, headers=service_headers).status_code == 403
    assert client.put(URL, headers=service_headers, json={}).status_code == 403
    current = register(client)
    client.headers.pop("origin", None)
    response = update(client, current, reserved=1)
    assert response.status_code == 403
