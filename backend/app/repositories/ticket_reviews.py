"""Post-close analysis uses ticket-scoped data, never the general chat write path."""

import json
import time

from sqlalchemy import select

from backend.database import faq_candidates, get_engine, messages, quality_reviews, ticket_ratings
from backend.faq_privacy import redact_faq_text
from backend.quality_rules import inspect_replies
from backend.app.repositories import tickets


def _quality(conn, ticket_id):
    rows = conn.execute(tickets._messages(ticket_id).where(
        messages.c.role == "assistant"
    ).order_by(messages.c.id)).mappings()
    return inspect_replies(tickets._public_message(row) for row in rows)


def record_review(conn, ticket):
    """The caller holds the ticket lock and has checked the close transition."""
    quality = _quality(conn, ticket["id"])
    counts = quality["counts"]
    summary = (f"工单规则质检 · AI {counts['agent']} 条，人工 {counts['staff']} 条，"
               f"风险命中 {quality['hit_count']} 处")
    conn.execute(quality_reviews.insert().values(
        account_id=ticket["account_id"], conversation_id=ticket["id"],
        keywords="", content="", result=summary, created_at=int(time.time()),
        structured_result=json.dumps(quality, ensure_ascii=False),
    ))


def _candidate(conn, ticket_id):
    row = conn.execute(select(faq_candidates.c.id, faq_candidates.c.status).where(
        faq_candidates.c.conversation_id == ticket_id,
    ).order_by(faq_candidates.c.id.desc()).limit(1)).mappings().first()
    return dict(row) if row else None


def _require_closed(ticket):
    if ticket["status"] != "closed":
        raise tickets.TicketConflict("请先结单，再进行工单复盘。")


def read_review(ticket_id, accounts):
    with get_engine().connect() as conn:
        ticket = tickets._get_ticket(conn, ticket_id, accounts)
        _require_closed(ticket)
        stored = conn.scalar(select(quality_reviews.c.structured_result).where(
            quality_reviews.c.conversation_id == ticket_id,
        ).order_by(quality_reviews.c.id.desc()).limit(1))
        # Historical tickets predate automatic reviews. Reading them has no side effects.
        return {"quality": json.loads(stored) if stored else _quality(conn, ticket_id),
                "candidate": _candidate(conn, ticket_id)}


def _pair(conn, ticket, question_id, answer_id):
    records = [tickets._public_message(row) for row in conn.execute(
        tickets._messages(ticket["id"]).where(messages.c.id.in_([question_id, answer_id]))
        .order_by(messages.c.id)
    ).mappings()]
    if (len(records) != 2 or question_id >= answer_id or records[0]["source"] != "customer"
            or records[1]["source"] not in ("agent", "staff")):
        raise tickets.TicketConflict("请选择同一工单中的客户问题和后续回复。")

    def clean(text, limit):
        text = redact_faq_text(text)
        for value in (ticket["order_id"], ticket["account_id"], ticket["id"], records[1].get("author_id")):
            if value:
                text = text.replace(value, "[已脱敏]")
        return text[:limit].strip()

    pair = {"question": clean(records[0]["content"], 100), "answer": clean(records[1]["content"], 500)}
    if not all(pair.values()):
        raise tickets.TicketConflict("问题和回复均不能为空。")
    return pair


def ticket_faq(ticket_id, accounts, staff_id, question_id, answer_id, submit):
    if not submit:
        with get_engine().connect() as conn:
            ticket = tickets._get_ticket(conn, ticket_id, accounts)
            _require_closed(ticket)
            return _pair(conn, ticket, question_id, answer_id)

    with tickets.write_transaction() as conn:
        scope = tickets._current_staff_scope(conn, accounts, staff_id)
        ticket = tickets._get_ticket(conn, ticket_id, scope, lock=True)
        _require_closed(ticket)
        pair = _pair(conn, ticket, question_id, answer_id)
        existing = _candidate(conn, ticket_id)
        if existing and existing["status"] != "rejected":
            return existing
        rating = conn.scalar(select(ticket_ratings.c.score).where(ticket_ratings.c.conversation_id == ticket_id))
        result = conn.execute(faq_candidates.insert().values(
            **pair, conversation_id=ticket_id, account_id=ticket["account_id"],
            score=rating or 3, status="pending_review", created_at=int(time.time()),
        ))
        return {"id": result.inserted_primary_key[0], "status": "pending_review"}
