"""Add customer support tickets linked to conversations."""

from alembic import op
from sqlalchemy import BigInteger, Column, ForeignKey, String, inspect


revision = "0007_support_tickets"
down_revision = "0006_faq_reviews"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if inspect(op.get_bind()).has_table("support_tickets"):
        return
    op.create_table(
        "support_tickets",
        Column("conversation_id", String(100), ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True),
        Column("status", String(16), nullable=False),
        Column("order_id", String(100), nullable=True),
        Column("assignee_id", String(100), nullable=True),
        Column("assigned_at", BigInteger, nullable=True),
        Column("handoff_reason", String(32), nullable=True),
        Column("closed_by", String(100), nullable=True),
        Column("closed_at", BigInteger, nullable=True),
    )
    op.create_index("ix_support_tickets_status", "support_tickets", ["status"])


def downgrade() -> None:
    op.drop_table("support_tickets")
