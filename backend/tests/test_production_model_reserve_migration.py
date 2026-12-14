"""Fresh and prior SQLite schema compatibility for content-free reservations."""
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from migration_test_helpers import run_isolated_migration


HEAD = "0038_production_model_reserve"
PREVIOUS = "0037_analysis_completion_index"
RAW_LIMITS = '{ "10.0.0.10:8000": 4, "10.0.0.20:8000": 3 }'


def database(tmp_path, monkeypatch):
    backend = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{tmp_path / 'synthetic-production-reserve.db'}"
    monkeypatch.setattr("app.config.get_settings", lambda: Settings(_env_file=None, database_url=url))
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    return config, create_engine(url)


def old_coordination_rows(connection):
    return (connection.execute(text("SELECT id,revision,production,test,server_limits "
                                    "FROM concurrency_configuration ORDER BY id")).all(),
            connection.execute(text("SELECT id,server_key,expires_at FROM llm_call_slots ORDER BY id")).all())


def seed_old(connection):
    connection.execute(text("INSERT INTO concurrency_configuration(id,revision,production,test,server_limits) "
                            "VALUES (1,7,10,2,:limits)"), {"limits": RAW_LIMITS})
    for identifier, expires in (("future", datetime(2099, 1, 1, tzinfo=UTC)),
                                ("expired", datetime(2020, 1, 1, tzinfo=UTC))):
        connection.execute(text("INSERT INTO llm_call_slots(id,server_key,expires_at) VALUES (:id,:server,:expires)"),
                           {"id": identifier, "server": "10.0.0.10:8000", "expires": expires})


@pytest.mark.parametrize("existing", (False, True), ids=("fresh", "existing-0037"))
def test_additive_reservation_migration_keeps_rows_and_defaults_old_slots_to_nonproduction(tmp_path, monkeypatch, existing):
    config, engine = database(tmp_path, monkeypatch)
    before = None
    try:
        if existing:
            command.upgrade(config, PREVIOUS)
            with engine.begin() as connection:
                # 0001 uses current metadata. Remove only these new columns
                # before creating old rows, as on a genuine 0037 installation.
                run_isolated_migration(connection, HEAD, "downgrade")
                assert "production_reservations" not in {item["name"] for item in inspect(connection).get_columns("concurrency_configuration")}
                assert "is_production" not in {item["name"] for item in inspect(connection).get_columns("llm_call_slots")}
                seed_old(connection)
                before = old_coordination_rows(connection)
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            columns = {item["name"]: item for item in inspect(connection).get_columns("concurrency_configuration")}
            assert not columns["production_reservations"]["nullable"]
            columns = {item["name"]: item for item in inspect(connection).get_columns("llm_call_slots")}
            assert not columns["is_production"]["nullable"]
            if existing:
                assert old_coordination_rows(connection) == before
                assert json.loads(connection.scalar(text("SELECT production_reservations FROM concurrency_configuration"))) == {}
                assert connection.execute(text("SELECT is_production FROM llm_call_slots ORDER BY id")).all() == [(0,), (0,)]
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert "production_reservations" not in {item["name"] for item in inspect(connection).get_columns("concurrency_configuration")}
            assert "is_production" not in {item["name"] for item in inspect(connection).get_columns("llm_call_slots")}
            if existing:
                assert old_coordination_rows(connection) == before
            assert any(item["name"] == "ix_llm_slots_server_expires" for item in inspect(connection).get_indexes("llm_call_slots"))
            assert any(item["name"] == "ix_analyses_status_completed" for item in inspect(connection).get_indexes("analyses"))
        command.upgrade(config, "head")
        with engine.begin() as connection:
            if not existing:
                seed_old(connection)
            # Database defaults also protect inserts from older code paths that
            # do not yet provide the new fields explicitly.
            assert json.loads(connection.scalar(text("SELECT production_reservations FROM concurrency_configuration"))) == {}
            assert connection.scalar(text("SELECT COUNT(*) FROM llm_call_slots WHERE is_production != 0")) == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize("reservations", ({"10.0.0.10:8000": 1}, {"invalid": True}))
def test_downgrade_refuses_to_silently_drop_active_or_invalid_reservations(tmp_path, monkeypatch, reservations):
    config, engine = database(tmp_path, monkeypatch)
    try:
        command.upgrade(config, "head")
        with engine.begin() as connection:
            seed_old(connection)
            connection.execute(text("UPDATE concurrency_configuration SET production_reservations=:reserved"),
                               {"reserved": json.dumps(reservations)})
            before = old_coordination_rows(connection)
        with pytest.raises(RuntimeError, match="production_reservations_downgrade_requires_pre_upgrade_backup"):
            command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            assert old_coordination_rows(connection) == before
            assert json.loads(connection.scalar(text("SELECT production_reservations FROM concurrency_configuration"))) == reservations
            assert "is_production" in {item["name"] for item in inspect(connection).get_columns("llm_call_slots")}
    finally:
        engine.dispose()


def test_cleared_reservations_can_downgrade_without_losing_old_columns(tmp_path, monkeypatch):
    config, engine = database(tmp_path, monkeypatch)
    try:
        command.upgrade(config, "head")
        with engine.begin() as connection:
            seed_old(connection)
            connection.execute(text("UPDATE concurrency_configuration SET production_reservations=:reserved"),
                               {"reserved": '{"10.0.0.10:8000":0}'})
            before = old_coordination_rows(connection)
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert old_coordination_rows(connection) == before
    finally:
        engine.dispose()


def test_reservation_columns_do_not_accept_null_and_keep_singleton_constraints(tmp_path, monkeypatch):
    config, engine = database(tmp_path, monkeypatch)
    try:
        command.upgrade(config, "head")
        with engine.begin() as connection:
            seed_old(connection)
        for statement in ("UPDATE concurrency_configuration SET production_reservations=NULL",
                          "UPDATE llm_call_slots SET is_production=NULL",
                          "INSERT INTO concurrency_configuration(id,revision,production,test,server_limits) VALUES (2,0,1,1,'{}')"):
            with pytest.raises(IntegrityError):
                with engine.begin() as connection:
                    connection.execute(text(statement))
    finally:
        engine.dispose()
