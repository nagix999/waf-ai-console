"""Nullable diagnostics storage on synthetic fresh and previous SQLite DBs."""
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import WorkerHeartbeat
from migration_test_helpers import run_isolated_migration


HEAD = "0040_production_retention"
PREVIOUS = "0038_production_model_reserve"
COLUMN = "queue_dispatch_json"


def heartbeat_rows(connection):
    return connection.execute(text("SELECT worker_id,worker_kind,observed_at FROM worker_heartbeats ORDER BY worker_id")).all()


def other_rows(connection):
    return (connection.execute(text("SELECT * FROM concurrency_configuration")).all(),
            connection.execute(text("SELECT * FROM llm_call_slots")).all())


@pytest.mark.parametrize("existing", (False, True), ids=("fresh", "existing-0038"))
def test_queue_dispatch_column_upgrade_and_downgrade_preserve_other_data(tmp_path, monkeypatch, existing):
    backend = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{tmp_path / 'synthetic-worker-queue-dispatch.db'}"
    monkeypatch.setattr("app.config.get_settings", lambda: Settings(_env_file=None, database_url=url))
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    engine = create_engine(url)
    before, others = None, None
    try:
        if existing:
            command.upgrade(config, PREVIOUS)
            with engine.begin() as connection:
                # 0001 uses today's metadata. Rehearse an actual 0038 table
                # without changing the stored previous Alembic revision.
                run_isolated_migration(connection, "0039_worker_queue_dispatch", "downgrade")
                assert COLUMN not in {item["name"] for item in inspect(connection).get_columns("worker_heartbeats")}
                connection.execute(text("INSERT INTO worker_heartbeats(worker_id,worker_kind,observed_at) VALUES "
                    "('synthetic-analysis','analysis','2026-12-14 12:00:00.123456'),"
                    "('synthetic-model','model_test','2026-12-14 12:00:01.654321')"))
                connection.execute(text("INSERT INTO concurrency_configuration"
                    "(id,revision,production,test,server_limits,production_reservations) VALUES (1,7,32,2,'{}','{}')"))
                connection.execute(text("INSERT INTO llm_call_slots(id,server_key,expires_at,is_production) VALUES "
                    "('synthetic-live-slot','10.0.0.10:8000','2099-01-01 00:00:00',1)"))
                before, others = heartbeat_rows(connection), other_rows(connection)
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            column = next(item for item in inspect(connection).get_columns("worker_heartbeats") if item["name"] == COLUMN)
            assert column["nullable"] and column["default"] is None
            if existing:
                assert heartbeat_rows(connection) == before
                assert other_rows(connection) == others
                assert connection.scalar(text("SELECT COUNT(*) FROM worker_heartbeats WHERE queue_dispatch_json IS NULL")) == 2
            else:
                assert connection.scalar(text("SELECT COUNT(*) FROM worker_heartbeats")) == 0
                connection.execute(text("INSERT INTO worker_heartbeats(worker_id,worker_kind,observed_at) "
                                        "VALUES ('synthetic-fresh','analysis','2026-12-14 12:00:00')"))
                before, others = heartbeat_rows(connection), other_rows(connection)
            # A rollback may discard current diagnostics, but never the older
            # heartbeat fields or unrelated lease/configuration records.
            connection.execute(text("UPDATE worker_heartbeats SET queue_dispatch_json=:snapshot"),
                               {"snapshot": '{"synthetic_counter":3}'})
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert COLUMN not in {item["name"] for item in inspect(connection).get_columns("worker_heartbeats")}
            assert heartbeat_rows(connection) == before
            assert other_rows(connection) == others
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert heartbeat_rows(connection) == before
            assert other_rows(connection) == others
            assert connection.scalar(text("SELECT COUNT(*) FROM worker_heartbeats WHERE queue_dispatch_json IS NOT NULL")) == 0
    finally:
        engine.dispose()


def test_none_is_sql_null_while_empty_and_recorded_observations_stay_json(client):
    engine = client.app.state.engine
    with Session(engine) as db:
        db.add_all((WorkerHeartbeat(worker_id="synthetic-omitted", worker_kind="analysis"),
                    WorkerHeartbeat(worker_id="synthetic-none", worker_kind="analysis", queue_dispatch_json=None),
                    WorkerHeartbeat(worker_id="synthetic-empty", worker_kind="analysis", queue_dispatch_json={}),
                    WorkerHeartbeat(worker_id="synthetic-recorded", worker_kind="analysis",
                                    queue_dispatch_json={"synthetic_counter": 3})))
        db.commit()
    with engine.connect() as connection:
        null_rows = connection.execute(text("SELECT worker_id FROM worker_heartbeats "
                                            "WHERE queue_dispatch_json IS NULL ORDER BY worker_id")).scalars().all()
        assert null_rows == ["synthetic-none", "synthetic-omitted"]
    with Session(engine) as db:
        assert db.get(WorkerHeartbeat, "synthetic-empty").queue_dispatch_json == {}
        assert db.get(WorkerHeartbeat, "synthetic-recorded").queue_dispatch_json == {"synthetic_counter": 3}
        assert db.get(WorkerHeartbeat, "synthetic-none").queue_dispatch_json is None
