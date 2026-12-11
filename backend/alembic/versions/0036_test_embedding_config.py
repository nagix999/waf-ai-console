"""Keep Test evidence grouping choices separate from profile registration."""
from alembic import op
import sqlalchemy as sa

revision = "0036_test_embedding_config"
down_revision = "0035_evidence_embedding_profiles"
branch_labels = None
depends_on = None

TABLE = "test_configuration_defaults"
PROFILE = "evidence_embedding_profile_id"
THRESHOLD = "evidence_embedding_threshold"
CHECK_NAME = "ck_test_evidence_embedding_threshold"
THRESHOLD_CHECK = ("evidence_embedding_threshold IS NULL OR (evidence_embedding_threshold >= 0 "
                   "AND evidence_embedding_threshold <= 1 AND evidence_embedding_profile_id IS NOT NULL)")


def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns(TABLE)}
    if PROFILE not in columns:
        if bind.dialect.name == "sqlite":
            op.execute("ALTER TABLE test_configuration_defaults ADD COLUMN evidence_embedding_profile_id "
                       "VARCHAR(36) REFERENCES evidence_embedding_profiles(id) ON DELETE RESTRICT")
        else:
            op.add_column(TABLE, sa.Column(PROFILE, sa.String(36),
                sa.ForeignKey("evidence_embedding_profiles.id", ondelete="RESTRICT")))
    if THRESHOLD not in columns:
        if bind.dialect.name == "sqlite":
            op.execute(f"ALTER TABLE test_configuration_defaults ADD COLUMN {THRESHOLD} FLOAT "
                       f"CONSTRAINT {CHECK_NAME} CHECK ({THRESHOLD_CHECK})")
        else:
            op.add_column(TABLE, sa.Column(THRESHOLD, sa.Float()))
            op.create_check_constraint(CHECK_NAME, TABLE, THRESHOLD_CHECK)


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM test_configuration_defaults "
                           "WHERE evidence_embedding_profile_id IS NOT NULL OR evidence_embedding_threshold IS NOT NULL)")):
        raise RuntimeError("test_embedding_downgrade_requires_pre_upgrade_backup")
    for table, column in (("test_runs", "configuration_snapshot_json"), ("production_promotions", "snapshot_json")):
        records = sa.table(table, sa.column(column, sa.JSON))
        method = records.c[column]["evidence_editor"]["method"].as_string()
        if bind.scalar(sa.select(sa.exists().where(method == "embedding"))):
            raise RuntimeError("embedding_display_history_requires_current_schema")
    fingerprint_fk = next(item for item in sa.inspect(bind).get_foreign_keys(TABLE)
                          if item["constrained_columns"] == [PROFILE])
    convention = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}
    name = fingerprint_fk["name"] or f"fk_{TABLE}_{PROFILE}_evidence_embedding_profiles"
    # This configuration table has no inbound foreign keys and at most one
    # row, so SQLite can recreate it while preserving the earlier settings.
    with op.batch_alter_table(TABLE, naming_convention=convention) as batch:
        batch.drop_constraint(CHECK_NAME, type_="check")
        batch.drop_constraint(name, type_="foreignkey")
        batch.drop_column(THRESHOLD)
        batch.drop_column(PROFILE)
