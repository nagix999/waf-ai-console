"""Fresh and existing-DB upgrade of the additive runtime completion index."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text, func

from app.config import Settings
from app.models import Analysis


HEAD = "0038_production_model_reserve"
PREVIOUS = "0036_test_embedding_config"
INDEX = "ix_analyses_status_completed"


@pytest.mark.parametrize("existing", (False, True), ids=("fresh", "existing-0036"))
def test_completion_index_upgrade_preserves_history_and_has_bounded_plan(tmp_path, monkeypatch, existing):
    backend = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{tmp_path / 'synthetic-runtime.db'}"
    monkeypatch.setattr("app.config.get_settings", lambda: Settings(_env_file=None, database_url=url))
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    engine = create_engine(url)
    before = None
    try:
        if existing:
            command.upgrade(config, PREVIOUS)
            with engine.begin() as connection:
                # Fresh 0001 uses today's metadata. Remove just the new index
                # to rehearse the real previous revision's analysis structure.
                connection.execute(text(f"DROP INDEX IF EXISTS {INDEX}"))
                connection.execute(text("INSERT INTO analyses (id,source_system,event_id,company_name,src_ip,dest_ip,"
                    "waf_vendor,waf_action,payload_ciphertext,encryption_key_version,extra_fields,status,attempt_count,"
                    "input_truncated,result_json,created_at,updated_at,completed_at) VALUES "
                    "('synthetic','fixture','event','fixture','192.0.2.1','198.51.100.1','generic','D',"
                    "'encrypted-fixture','v1','{}','completed',2,0,:result,"
                    "'2026-12-01 00:00:00','2026-12-14 12:00:00','2026-12-14 12:00:00')"),
                    {"result": '{"synthetic":true}'})
                before = connection.execute(text("SELECT * FROM analyses")).all()
        command.upgrade(config, "head")
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
            assert any(item["name"] == INDEX and item["column_names"] == ["status", "completed_at"]
                       for item in inspect(connection).get_indexes("analyses"))
            at = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
            for scope in ((), (Analysis.analysis_purpose == "production",), (Analysis.service_api_key_id == "synthetic-key",)):
                statement = select(func.count()).select_from(Analysis).where(
                    *scope, Analysis.status == "completed", Analysis.completed_at > at - timedelta(minutes=5),
                    Analysis.completed_at <= at)
                sql = str(statement.compile(dialect=connection.dialect, compile_kwargs={"literal_binds": True}))
                plan = connection.execute(text("EXPLAIN QUERY PLAN " + sql)).all()
                assert any(INDEX in row[3] and "SEARCH" in row[3] for row in plan), plan
                assert not any("SCAN analyses" in row[3] for row in plan), plan
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
            if existing:
                assert connection.execute(text("SELECT * FROM analyses")).all() == before
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert INDEX not in {item["name"] for item in inspect(connection).get_indexes("analyses")}
            if existing:
                assert connection.execute(text("SELECT * FROM analyses")).all() == before
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert INDEX in {item["name"] for item in inspect(connection).get_indexes("analyses")}
    finally:
        engine.dispose()
