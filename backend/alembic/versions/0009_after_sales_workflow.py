"""Link support tickets to canonical refunds and record failure reviews."""

from alembic import op
from sqlalchemy import BigInteger, Column, String, Text, inspect


revision = "0009_after_sales_workflow"
down_revision = "0008_managed_staff"
branch_labels = None
depends_on = None

REFUND_COLUMNS = {
    "requested_by": String(100),
    "reviewed_by": String(100),
    "reviewed_at": BigInteger(),
    "review_note": Text(),
}
TICKET_REFUND_FK = "fk_support_tickets_refund_id"
TICKET_REFUND_INDEX = "ix_support_tickets_refund_id"


def _column_names(table: str) -> set[str]:
    return {column["name"] for column in inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    existing = _column_names("refund_requests")
    for name, column_type in REFUND_COLUMNS.items():
        if name not in existing:
            op.add_column("refund_requests", Column(name, column_type, nullable=True))

    inspector = inspect(op.get_bind())
    add_column = "refund_id" not in _column_names("support_tickets")
    add_fk = all(key["name"] != TICKET_REFUND_FK for key in inspector.get_foreign_keys("support_tickets"))
    add_index = all(index["name"] != TICKET_REFUND_INDEX for index in inspector.get_indexes("support_tickets"))
    if add_column or add_fk or add_index:
        with op.batch_alter_table("support_tickets") as batch:
            if add_column:
                batch.add_column(Column("refund_id", String(100), nullable=True))
            if add_index:
                batch.create_index(TICKET_REFUND_INDEX, ["refund_id"])
            if add_fk:
                batch.create_foreign_key(TICKET_REFUND_FK, "refund_requests", ["refund_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("support_tickets") as batch:
        batch.drop_constraint(TICKET_REFUND_FK, type_="foreignkey")
        batch.drop_index(TICKET_REFUND_INDEX)
        batch.drop_column("refund_id")

    with op.batch_alter_table("refund_requests") as batch:
        for name in REFUND_COLUMNS:
            batch.drop_column(name)
