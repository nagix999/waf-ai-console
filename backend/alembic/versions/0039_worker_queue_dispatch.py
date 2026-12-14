"""Store optional current worker queue diagnostics without rewriting history."""
from alembic import op
import sqlalchemy as sa

revision = "0039_worker_queue_dispatch"
down_revision = "0038_production_model_reserve"
branch_labels = None
depends_on = None

TABLE = "worker_heartbeats"
COLUMN = "queue_dispatch_json"


def upgrade():
    # Fresh 0001 installations already use current model metadata. Existing
    # workers have no observation to backfill, so their new value stays NULL.
    if COLUMN not in {item["name"] for item in sa.inspect(op.get_bind()).get_columns(TABLE)}:
        op.add_column(TABLE, sa.Column(COLUMN, sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    # Only the optional latest diagnostic snapshot is discarded. Preserve the
    # worker identity, kind, heartbeat timestamp and all other application data.
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_column(COLUMN)
