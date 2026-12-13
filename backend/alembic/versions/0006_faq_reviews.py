"""record FAQ candidate review decisions"""

from alembic import op
from sqlalchemy import BigInteger, Column, String, inspect


revision = "0006_faq_reviews"
down_revision = "0005_refund_actors"
branch_labels = None
depends_on = None


def _columns() -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns("faq_candidates")}


def upgrade() -> None:
    existing = _columns()
    if "reviewed_by" not in existing:
        op.add_column("faq_candidates", Column("reviewed_by", String(100), nullable=True))
    if "reviewed_at" not in existing:
        op.add_column("faq_candidates", Column("reviewed_at", BigInteger, nullable=True))


def downgrade() -> None:
    existing = _columns()
    if "reviewed_at" in existing:
        op.drop_column("faq_candidates", "reviewed_at")
    if "reviewed_by" in existing:
        op.drop_column("faq_candidates", "reviewed_by")
