"""Persist ticket change notifications."""

from alembic import op
from backend.database import ticket_events

revision = "0009_ticket_events"
down_revision = "0008_ticket_reply_jobs"
branch_labels = None
depends_on = None


def upgrade():
    ticket_events.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table("ticket_events")
