"""MySQL-backed shipping tracking access helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List

from sqlalchemy import select

from backend.config import language
from backend.data.orders import OrderStatus
from backend.database import account_id_matches, get_engine, init_db, orders, tracking_events


def get_tracking_info(
    tracking_number: str, *, account_id: str | None = None, order_id: str | None = None,
) -> Dict:
    init_db()
    query = select(tracking_events).where(tracking_events.c.tracking_number == tracking_number)
    if account_id is not None:
        shared_number = orders.c.tracking_number == tracking_events.c.tracking_number
        same_account = account_id_matches(orders.c.account_id, account_id)
        allowed = select(orders.c.order_id).where(
            shared_number, same_account,
            orders.c.status.not_in([OrderStatus.PENDING.value, OrderStatus.REFUNDED.value]),
        )
        if order_id:
            allowed = allowed.where(orders.c.order_id == order_id)
        other_owner = select(orders.c.order_id).where(shared_number, ~same_account)
        query = query.where(allowed.exists(), ~other_owner.exists())
    with get_engine().connect() as conn:
        rows = conn.execute(query.order_by(tracking_events.c.event_time.asc())).mappings().all()

    if not rows:
        return {
            "tracking_number": tracking_number,
            "current_status": "未知" if language == "zh" else "Unknown",
            "events": [],
        }

    events = [_row_to_event(row) for row in rows]
    return {
        "tracking_number": tracking_number,
        "current_status": events[-1]["status"],
        "events": events,
    }


def _row_to_event(row: dict) -> Dict[str, str]:
    data = dict(row)
    event_time = data.get("event_time") or 0
    data["time"] = datetime.fromtimestamp(int(event_time)).strftime("%Y-%m-%d %H:%M:%S")
    data.pop("event_time", None)
    data.pop("id", None)
    data.pop("created_at", None)
    return {k: str(v) for k, v in data.items() if v is not None}
