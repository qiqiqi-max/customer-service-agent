"""Opt-in reply style preferences."""

from alembic import op
from backend.database import customer_preferences

revision = "0010_customer_preferences"
down_revision = "0009_ticket_events"
branch_labels = None
depends_on = None


def upgrade():
    customer_preferences.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table("customer_preferences")
