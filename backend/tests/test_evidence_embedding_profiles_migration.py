from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, text

from app.config import Settings
from app.database import build_engine


@pytest.mark.parametrize("existing", [False, True], ids=["fresh", "upgrade-0034"])
def test_embedding_profiles_migration_keeps_existing_database_and_starts_unconfigured(tmp_path, monkeypatch, existing):
    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path / 'embedding-profiles.db'}")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    engine = build_engine(settings.database_url)
    try:
        if existing:
            command.upgrade(config, "0034_analysis_concurrency_512")
            with engine.begin() as connection:
                # Migration 0001 uses current metadata when bootstrapping. Model the real previous schema.
                connection.execute(text("DROP TABLE IF EXISTS evidence_embedding_profiles"))
                connection.execute(text("INSERT INTO worker_heartbeats (worker_id,worker_kind,observed_at) "
                                        "VALUES ('synthetic-embedding-upgrade','analysis','2026-01-01')"))
                assert "evidence_embedding_profiles" not in inspect(connection).get_table_names()

        command.upgrade(config, "head")
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0035_evidence_embedding_profiles"
            assert connection.scalar(text("SELECT count(*) FROM evidence_embedding_profiles")) == 0
            indexes = connection.execute(text("PRAGMA index_list('evidence_embedding_profiles')")).mappings()
            assert any(index["name"] == "uq_evidence_embedding_profile_active" and index["unique"] == index["partial"] == 1
                       for index in indexes)
            assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
            if existing:
                assert connection.scalar(text("SELECT worker_kind FROM worker_heartbeats "
                                              "WHERE worker_id='synthetic-embedding-upgrade'")) == "analysis"
    finally:
        engine.dispose()
