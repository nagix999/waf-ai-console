"""Opt-in Production retention. No initial policy or deletion on upgrade."""
from alembic import op
import sqlalchemy as sa

revision = "0040_production_retention"
down_revision = "0039_worker_queue_dispatch"
branch_labels = None
depends_on = None

INDEXES = [
    ("validation_dataset_items", "ix_validation_items_original", "original_analysis_id"),
    ("validation_dataset_working_items", "ix_validation_working_original", "original_analysis_id"),
    ("test_run_items", "ix_test_run_items_label", "label_id"),
]


def upgrade():
    # Fresh installations use the current model metadata in 0001.
    from app.models import RetentionPolicy, RetentionRun, RetentionDaily, ExpiredProductionEvent
    bind = op.get_bind()
    for model in (RetentionPolicy, RetentionRun, RetentionDaily, ExpiredProductionEvent):
        model.__table__.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)
    for table, name, column in INDEXES:
        if name not in {idx["name"] for idx in inspector.get_indexes(table)}:
            op.create_index(name, table, [column])


def downgrade():
    for table, name, _ in INDEXES:
        op.drop_index(name, table_name=table)
    for name in ("expired_production_events", "retention_daily", "retention_runs", "retention_policy"):
        op.drop_table(name)
