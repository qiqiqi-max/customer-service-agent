"""Durable reply jobs. Leave historical unanswered requests for staff."""

from alembic import op
from sqlalchemy import text

from backend.database import ticket_reply_jobs

revision = "0008_ticket_reply_jobs"
down_revision = "0007_support_tickets"
branch_labels = None
depends_on = None


def upgrade():
    # Initial schema and local init_db may already have created this table.
    ticket_reply_jobs.create(op.get_bind(), checkfirst=True)
    op.execute(text("""
        UPDATE support_tickets
        SET status='waiting', handoff_reason='agent_unavailable'
        WHERE status='open' AND EXISTS (
            SELECT 1 FROM messages m
            WHERE m.conversation_id=support_tickets.conversation_id AND m.role='user'
            AND m.id=(SELECT MAX(n.id) FROM messages n WHERE n.conversation_id=m.conversation_id)
            AND NOT EXISTS (SELECT 1 FROM ticket_reply_jobs j WHERE j.message_id=m.id)
        )
    """))


def downgrade():
    op.drop_table("ticket_reply_jobs")
