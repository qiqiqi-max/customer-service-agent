"""Private notes, per-employee read cursors and queue triage."""

from alembic import op
import sqlalchemy as sa

from backend.database import ticket_notes, ticket_reads

revision = "0014_ticket_workspace"
down_revision = "0013_staff_login_model"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    columns = {c["name"] for c in sa.inspect(conn).get_columns("support_tickets")}
    if "priority" not in columns:
        op.add_column("support_tickets", sa.Column("priority", sa.String(10), nullable=False, server_default="normal"))
    if "waiting_since" not in columns:
        op.add_column("support_tickets", sa.Column("waiting_since", sa.BigInteger(), nullable=True))
    # Legacy tickets have no separate clock. Use last activity for outstanding requests only.
    op.execute("""
        UPDATE support_tickets SET waiting_since = (
            SELECT updated_at FROM conversations WHERE id = support_tickets.conversation_id
        ) WHERE waiting_since IS NULL AND (status = 'waiting' OR (status = 'assigned' AND (
            SELECT role FROM messages WHERE conversation_id = support_tickets.conversation_id
            ORDER BY id DESC LIMIT 1
        ) = 'user'))
    """)
    for table in (ticket_notes, ticket_reads):
        table.create(conn, checkfirst=True)


def downgrade():
    op.drop_table("ticket_reads")
    op.drop_table("ticket_notes")
    op.drop_column("support_tickets", "waiting_since")
    op.drop_column("support_tickets", "priority")
