"""Add opt-in Production model capacity without reclassifying existing calls."""
from alembic import op
import sqlalchemy as sa

revision = "0038_production_model_reserve"
down_revision = "0037_analysis_completion_index"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "production_reservations" not in {item["name"] for item in inspector.get_columns("concurrency_configuration")}:
        op.add_column("concurrency_configuration", sa.Column("production_reservations", sa.JSON(),
            nullable=False, server_default=sa.text("'{}'")))
    if "is_production" not in {item["name"] for item in inspector.get_columns("llm_call_slots")}:
        # Already dispatched calls have no trusted purpose provenance. They
        # continue consuming total capacity, but never gain reserved capacity.
        op.add_column("llm_call_slots", sa.Column("is_production", sa.Boolean(),
            nullable=False, server_default=sa.false()))


def downgrade():
    bind = op.get_bind()
    configuration = sa.table("concurrency_configuration", sa.column("production_reservations", sa.JSON()))
    for reservations in bind.scalars(sa.select(configuration.c.production_reservations)):
        if (not isinstance(reservations, dict)
                or any(type(value) is not int or value != 0 for value in reservations.values())):
            raise RuntimeError("production_reservations_downgrade_requires_pre_upgrade_backup")
    # Both small coordination tables have no inbound foreign keys. Batch mode
    # also supports SQLite versions without native DROP COLUMN.
    with op.batch_alter_table("llm_call_slots") as batch:
        batch.drop_column("is_production")
    with op.batch_alter_table("concurrency_configuration") as batch:
        batch.drop_column("production_reservations")
