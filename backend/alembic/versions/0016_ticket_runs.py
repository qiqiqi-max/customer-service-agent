"""Link agent runs to the ticket question that triggered them."""

from alembic import op
from sqlalchemy import Column, Integer, inspect

revision = "0016_ticket_runs"
down_revision = "0015_reply_feedback"
branch_labels = None
depends_on = None

COLUMNS = ("question_id", "attempt")


def _existing_columns():
    table = "agent_runs"
    inspector = inspect(op.get_bind())
    if table not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade():
    # 0011 creates agent_runs from the live table definition, so a fresh install
    # may already have these columns while an older database does not.
    existing = _existing_columns()
    for name in COLUMNS:
        if name not in existing:
            op.add_column("agent_runs", Column(name, Integer(), nullable=True))


def downgrade():
    existing = _existing_columns()
    for name in reversed(COLUMNS):
        if name in existing:
            op.drop_column("agent_runs", name)
