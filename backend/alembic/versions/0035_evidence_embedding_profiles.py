"""Add Test-only evidence embedding profiles."""

from alembic import op
import sqlalchemy as sa

revision = "0035_evidence_embedding_profiles"
down_revision = "0034_analysis_concurrency_512"
branch_labels = None
depends_on = None

TABLE = "evidence_embedding_profiles"
ACTIVE_INDEX = "uq_evidence_embedding_profile_active"


def upgrade():
    if sa.inspect(op.get_bind()).has_table(TABLE):
        # Fresh databases create the current ORM tables in revision 0001.
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("base_url", sa.String(500), nullable=False),
        sa.Column("model_name", sa.String(255), nullable=False),
        sa.Column("threshold", sa.Float()),
        sa.Column("api_key_ciphertext", sa.Text()),
        sa.Column("encryption_key_version", sa.String(64)),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("verification_status", sa.String(20), server_default="unverified", nullable=False),
        sa.Column("verification_fingerprint", sa.String(64)),
        sa.Column("verification_error", sa.String(80)),
        sa.Column("last_verified_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", name="uq_evidence_embedding_profile_name"),
        sa.CheckConstraint("revision >= 1", name="ck_evidence_embedding_profile_revision"),
        sa.CheckConstraint("threshold >= -1 AND threshold <= 1", name="ck_evidence_embedding_profile_threshold"),
        sa.CheckConstraint("verification_status IN ('unverified', 'verified', 'failed')",
                           name="ck_evidence_embedding_profile_status"),
        sa.CheckConstraint("NOT is_active OR verification_status = 'verified'",
                           name="ck_evidence_embedding_profile_active_verified"),
    )
    op.create_index(ACTIVE_INDEX, TABLE, ["is_active"], unique=True,
                    sqlite_where=sa.text("is_active = 1"), postgresql_where=sa.text("is_active = true"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM evidence_embedding_profiles)")):
        raise RuntimeError("embedding_profile_downgrade_requires_empty_profiles")
    op.drop_index(ACTIVE_INDEX, table_name=TABLE)
    op.drop_table(TABLE)
