"""Bound runtime completion observations without rewriting analysis history."""
from alembic import op
import sqlalchemy as sa

revision = "0037_analysis_completion_index"
down_revision = "0036_test_embedding_config"
branch_labels = None
depends_on = None

INDEX = "ix_analyses_status_completed"


def upgrade():
    # 0001 uses current metadata for fresh installs; existing databases only
    # need this additive index. No event, result or execution row is rewritten.
    if INDEX not in {row["name"] for row in sa.inspect(op.get_bind()).get_indexes("analyses")}:
        op.create_index(INDEX, "analyses", ["status", "completed_at"])


def downgrade():
    op.drop_index(INDEX, table_name="analyses")
