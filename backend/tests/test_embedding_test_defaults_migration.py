"""Apply and remove the Test setting columns against the previous SQLite schema."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.config import Settings
from app.database import build_engine


def test_test_embedding_migration_roundtrips_existing_0035_data(tmp_path, monkeypatch):
    settings = Settings(database_url=f"sqlite+pysqlite:///{tmp_path / 'test-embedding.db'}")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    engine = build_engine(settings.database_url)
    table = "test_configuration_defaults"
    fields = {"evidence_embedding_profile_id", "evidence_embedding_threshold"}
    previous = "0035_evidence_embedding_profiles"
    try:
        command.upgrade(config, "head")
        command.downgrade(config, previous)
        with engine.begin() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == previous
            assert not fields.intersection(column["name"] for column in inspect(db).get_columns(table))
            db.execute(text("INSERT INTO evidence_embedding_profiles "
                "(id, name, base_url, model_name, created_at, updated_at) VALUES "
                "('fixture-model', 'Fixture model', 'http://10.0.0.10:8000/v1', 'BAAI/bge-m3', '2026-01-01', '2026-01-01')"))
        command.upgrade(config, "head")
        with engine.connect() as db:
            assert fields <= {column["name"] for column in inspect(db).get_columns(table)}
            assert db.scalar(text("SELECT name FROM evidence_embedding_profiles WHERE id='fixture-model'")) == "Fixture model"
            assert db.execute(text("PRAGMA foreign_key_check")).all() == []
        command.downgrade(config, previous)
        with engine.connect() as db:
            assert not fields.intersection(column["name"] for column in inspect(db).get_columns(table))
            assert db.scalar(text("SELECT name FROM evidence_embedding_profiles WHERE id='fixture-model'")) == "Fixture model"
            assert db.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()
