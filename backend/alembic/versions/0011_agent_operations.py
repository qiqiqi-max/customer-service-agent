"""Metadata-only traces and one rating per closed ticket."""

from alembic import op
from backend.database import agent_runs, ticket_ratings

revision = "0011_agent_operations"
down_revision = "0010_customer_preferences"
branch_labels = None
depends_on = None


def upgrade():
    for table in (agent_runs, ticket_ratings):
        table.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table("ticket_ratings")
    op.drop_table("agent_runs")
