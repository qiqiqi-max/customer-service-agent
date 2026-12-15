"""Add employee password logins, revocable sessions and the shared model."""

from alembic import op
import sqlalchemy as sa

revision = "0013_staff_login_model"
down_revision = "0012_unify_support_workflows"
branch_labels = None
depends_on = None


def upgrade():
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "staff_passwords" not in tables:
        op.create_table(
            "staff_passwords",
            sa.Column("staff_id", sa.String(100), primary_key=True),
            sa.Column("identity", sa.String(64), nullable=False),
            sa.Column("password_hash", sa.String(200), nullable=False),
            sa.Column("must_change", sa.Boolean, nullable=False),
            sa.Column("failures", sa.Integer, nullable=False),
            sa.Column("blocked_until", sa.BigInteger, nullable=False),
        )
    if "staff_sessions" not in tables:
        op.create_table(
            "staff_sessions",
            sa.Column("digest", sa.String(64), primary_key=True),
            sa.Column("staff_id", sa.String(100), sa.ForeignKey("staff_passwords.staff_id", ondelete="CASCADE"), nullable=False),
            sa.Column("expires_at", sa.BigInteger, nullable=False, index=True),
        )
    if "shared_model" not in tables:
        op.create_table(
            "shared_model",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("encrypted_config", sa.Text, nullable=False),
            sa.Column("updated_by", sa.String(100), nullable=False),
            sa.Column("updated_at", sa.BigInteger, nullable=False),
        )


def downgrade():
    for table in ("shared_model", "staff_sessions", "staff_passwords"):
        op.drop_table(table)
