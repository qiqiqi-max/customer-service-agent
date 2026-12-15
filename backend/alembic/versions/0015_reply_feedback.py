"""Staff review of individual AI replies, independent of public messages."""

from alembic import op

from backend.database import reply_feedback

revision = "0015_reply_feedback"
down_revision = "0014_ticket_workspace"
branch_labels = None
depends_on = None


def upgrade():
    reply_feedback.create(op.get_bind(), checkfirst=True)


def downgrade():
    op.drop_table("reply_feedback")
