"""Durable ticket reply queue. Lock ticket before job when both are needed."""

import time
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import insert, or_, select, update

from backend.app.agents.memory import WINDOW
from backend.conversation_store import append_agent_response
from backend.database import conversations, get_engine, init_db, messages, support_tickets, ticket_reply_jobs as jobs
from backend.observability import log_event
from backend.app.services.ticket_events import publish

LEASE_SECONDS = 90
RETRY_DELAYS = (2, 5)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1


def now() -> int:
    return int(time.time())


@dataclass(frozen=True)
class Claim:
    id: int
    ticket_id: str
    message_id: int
    token: str
    attempts: int


@contextmanager
def write_transaction():
    init_db()
    with get_engine().begin() as conn:
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        yield conn


def cancel(conn, ticket_id):
    result = conn.execute(update(jobs).where(
        jobs.c.conversation_id == ticket_id, jobs.c.status.in_(("pending", "running", "retry")),
    ).values(status="cancelled", lease_token=None, lease_until=None, updated_at=now()))
    if result.rowcount:
        log_event("ticket.reply.cancelled", ticket_id=ticket_id, count=result.rowcount)


def refresh_order_context(conn, ticket_id):
    # Invalidate any in-flight lease. Reuse the original message's unique job.
    stamp = now()
    conn.execute(update(jobs).where(
        jobs.c.conversation_id == ticket_id, jobs.c.status.in_(("pending", "running", "retry")),
    ).values(status="pending", attempts=0, lease_token=None, lease_until=None, last_error=None,
             available_at=stamp, updated_at=stamp))


def enqueue(conn, ticket_id, message_id):
    stamp = now()
    conn.execute(insert(jobs).values(
        conversation_id=ticket_id, message_id=message_id, status="pending", attempts=0,
        available_at=stamp, created_at=stamp, updated_at=stamp,
    ))
    log_event("ticket.reply.created", ticket_id=ticket_id, message_id=message_id)


def claim() -> Claim | None:
    with write_transaction() as conn:
        stamp = now()
        eligible = or_(
            jobs.c.status.in_(("pending", "retry")) & (jobs.c.available_at <= stamp),
            (jobs.c.status == "running") & (jobs.c.lease_until <= stamp),
        )
        row = conn.execute(select(jobs).where(eligible).order_by(
            jobs.c.available_at, jobs.c.id
        ).limit(1).with_for_update(skip_locked=True)).mappings().first()
        if not row:
            return None
        item = Claim(row["id"], row["conversation_id"], row["message_id"],
                     uuid4().hex, row["attempts"] + 1)
        result = conn.execute(update(jobs).where(jobs.c.id == item.id, eligible).values(
            status="running", attempts=min(item.attempts, MAX_ATTEMPTS), updated_at=stamp,
            lease_until=stamp + LEASE_SECONDS, lease_token=item.token,
        ))
        if not result.rowcount:
            return None
    event = "recovered" if row["status"] == "running" else "claimed"
    log_event(f"ticket.reply.{event}", ticket_id=item.ticket_id, job_id=item.id, attempt=item.attempts)
    return item


def _owned(item):
    return (jobs.c.id == item.id) & (jobs.c.status == "running") & (jobs.c.lease_token == item.token)


def _context(conn, item, *, history=False):
    ticket = conn.execute(select(
        support_tickets.c.status, support_tickets.c.order_id, conversations.c.account_id,
    ).select_from(support_tickets.join(conversations)).where(
        support_tickets.c.conversation_id == item.ticket_id
    ).with_for_update()).first()
    lease = conn.scalar(select(jobs.c.lease_until).where(_owned(item)).with_for_update())
    if not ticket or not lease or lease <= now():
        return None
    columns = [messages.c.id, messages.c.role]
    if history:
        columns.append(messages.c.content)
    rows = conn.execute(select(*columns).where(
        messages.c.conversation_id == item.ticket_id
    ).order_by(messages.c.id.desc()).limit(WINDOW if history else 1)).all()
    if ticket.status != "open" or not rows or rows[0].id != item.message_id or rows[0].role != "user":
        _transition(conn, item, "cancelled")
        return None
    if not history:
        return True
    return ticket.account_id, [{"role": m.role, "content": m.content} for m in reversed(rows)], ticket.order_id


def prepare(item):
    with write_transaction() as conn:
        return _context(conn, item, history=True)


def _transition(conn, item, status, error=None, delay=0):
    stamp = now()
    conn.execute(update(jobs).where(_owned(item)).values(
        status=status, lease_token=None, lease_until=None, updated_at=stamp,
        available_at=stamp + delay, last_error=error,
    ))
    log_event(f"ticket.reply.{status}", ticket_id=item.ticket_id, job_id=item.id,
              attempt=item.attempts, error_type=error)


def finish(item, response=None, error=None, retryable=False):
    has_reply = bool(response and response.choices and (response.choices[0].message.content or "").strip())
    with write_transaction() as conn:
        if not _context(conn, item):
            return
        if retryable and item.attempts < MAX_ATTEMPTS:
            _transition(conn, item, "retry", error, RETRY_DELAYS[item.attempts - 1])
            return
        if has_reply:
            append_agent_response(conn, item.ticket_id, response, "agent")
            _transition(conn, item, "completed")
        else:
            conn.execute(update(support_tickets).where(
                support_tickets.c.conversation_id == item.ticket_id
            ).values(status="waiting", handoff_reason="agent_unavailable", waiting_since=now()))
            _transition(conn, item, "failed", error or "EmptyReply")
        conn.execute(update(conversations).where(conversations.c.id == item.ticket_id).values(updated_at=now()))
        publish(conn, item.ticket_id)
    if not has_reply:
        log_event("ticket.reply.handoff_required", level="warning", reason="agent_unavailable",
                  attempts=item.attempts, error_type=error or "EmptyReply")
