import time

from sqlalchemy import insert

from backend.database import get_engine, init_db, orders, tracking_events
from backend.seed_data import build_demo_order_rows, build_demo_tracking_rows


def seed_demo_account(account_id: str) -> None:
    """Arrange order data explicitly instead of relying on read-side effects."""
    init_db()
    now = int(time.time())
    rows = build_demo_order_rows(account_id, now)
    with get_engine().begin() as conn:
        conn.execute(insert(orders), rows)
        for row in rows:
            if row.get("tracking_number"):
                conn.execute(
                    insert(tracking_events),
                    build_demo_tracking_rows(row["tracking_number"], now),
                )
