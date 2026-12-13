"""Store managed staff identities and key digests."""

from alembic import op
from sqlalchemy import BigInteger, Boolean, Column, String, Text, inspect


revision = "0008_managed_staff"
down_revision = "0007_support_tickets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if inspect(op.get_bind()).has_table("managed_staff"):
        return
    op.create_table(
        "managed_staff",
        Column("id", String(100), primary_key=True),
        Column("credential_digest", String(64), nullable=False, unique=True),
        Column("role", String(20), nullable=False),
        Column("accounts", Text, nullable=False),
        Column("enabled", Boolean, nullable=False),
        Column("created_at", BigInteger, nullable=False),
        Column("created_by", String(100), nullable=False),
        Column("updated_at", BigInteger, nullable=False),
        Column("updated_by", String(100), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("managed_staff")
