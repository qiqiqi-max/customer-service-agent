"""Durable, account-scoped SSE invalidations. Never stream message bodies."""

import asyncio
import json
import time
from threading import Lock

from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select

from backend.database import (account_id_matches, conversations, get_engine, init_db,
                              support_tickets, ticket_events as events)


def publish(conn, ticket_id):
    publish_many(conn, [ticket_id])


def publish_many(conn, ticket_ids):
    rows = [{"conversation_id": tid} for tid in dict.fromkeys(ticket_ids)]
    if not rows:
        return
    # Auto-increment alone doesn't guarantee commit order across concurrent writers.
    # SQLite already serializes writes. Keep this the last operation in each transaction.
    if conn.dialect.name == "mysql":
        conn.execute(select(events.c.id).where(events.c.id == 1).with_for_update()).scalar_one()
    conn.execute(events.insert(), rows)


def publish_refund(conn, account_id, refund_id):
    # A refund can be shared by several tickets. Use a current read even if
    # execution opened a MySQL snapshot before the last link committed.
    ids = conn.scalars(
        select(support_tickets.c.conversation_id)
        .select_from(support_tickets.join(conversations))
        .where(support_tickets.c.refund_id == refund_id,
               account_id_matches(conversations.c.account_id, account_id))
        .order_by(support_tickets.c.conversation_id)
        .with_for_update(read=True)
    )
    publish_many(conn, ids)


def head():
    init_db()
    with get_engine().connect() as conn:
        return conn.scalar(select(func.max(events.c.id))) or 1


class HeadCache:
    """Share one idle watermark query per process across subscribers."""
    def __init__(self):
        self.lock = Lock()
        self.engine = None
        self.until = 0
        self.value = 0

    def get(self):
        with self.lock:
            engine = get_engine()
            if self.engine is not engine or time.monotonic() >= self.until:
                self.value = head()
                self.until = time.monotonic() + 0.45
                self.engine = engine
            return self.value


_cache = HeadCache()


def read_events(accounts, cursor, end):
    if not accounts:
        return []
    query = select(events.c.id, events.c.conversation_id).select_from(
        events.join(conversations, conversations.c.id == events.c.conversation_id)
    ).where(
        events.c.id > cursor, events.c.id <= end,
        or_(*(account_id_matches(conversations.c.account_id, account) for account in accounts)),
    ).order_by(events.c.id).limit(100)
    with get_engine().connect() as conn:
        return conn.execute(query).all()


async def stream_events(accounts, cursor, authorize=None):
    end = await asyncio.to_thread(head)
    if cursor is None or cursor > end:
        cursor = end
    ready = False
    heartbeat = time.monotonic()
    while True:
        if authorize is not None and not await asyncio.to_thread(authorize):
            return
        if cursor < end:
            batch = await asyncio.to_thread(read_events, accounts, cursor, end)
            for row in batch:
                cursor = row.id
                data = json.dumps({"ticket_id": row.conversation_id})
                yield f"id: {cursor}\nevent: ticket\ndata: {data}\n\n"
            if len(batch) == 100:
                continue
            cursor = end
        if not ready:
            yield f"id: {cursor}\nevent: ready\ndata: {{}}\n\n"
            ready = True
        if time.monotonic() - heartbeat >= 15:
            yield ": keepalive\n\n"
            heartbeat = time.monotonic()
        await asyncio.sleep(0.5)
        end = await asyncio.to_thread(_cache.get)


def subscribe(accounts, cursor, authorize=None):
    return StreamingResponse(stream_events(accounts, cursor, authorize), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
