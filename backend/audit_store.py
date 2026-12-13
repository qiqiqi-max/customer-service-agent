"""Persistence helpers for quality reviews and FAQ candidates."""

import json
import time

from sqlalchemy import case, desc, insert, or_, select, update
from backend.conversation_store import managed_conversation_filter

from backend.database import (
    account_id_matches,
    conversations,
    faq_candidates,
    faq_documents,
    get_engine,
    init_db,
    quality_reviews,
    tool_calls,
)


class FAQReviewConflict(Exception):
    pass


def save_quality_review(
    *,
    account_id: str,
    content: str,
    keywords: str | None,
    result: str,
    structured_result: dict,
    conversation_id: str | None = None,
) -> int:
    init_db()
    with get_engine().begin() as conn:
        value = conn.execute(
            insert(quality_reviews).values(
                account_id=account_id,
                conversation_id=conversation_id,
                content=content,
                keywords=keywords or "",
                result=result,
                structured_result=json.dumps(
                    structured_result or {},
                    ensure_ascii=False,
                ),
                created_at=int(time.time()),
            )
        )
        return int(value.inserted_primary_key[0])


def save_faq_candidate(
    *,
    account_id: str,
    question: str,
    answer: str,
    score: int,
    conversation_id: str | None = None,
) -> dict:
    init_db()
    with get_engine().begin() as conn:
        value = conn.execute(
            insert(faq_candidates).values(
                account_id=account_id,
                conversation_id=conversation_id,
                question=question,
                answer=answer,
                score=score,
                status="pending_review",
                created_at=int(time.time()),
            )
        )
        return dict(conn.execute(select(faq_candidates).where(
            faq_candidates.c.id == value.inserted_primary_key[0]
        )).mappings().one())


def review_faq_candidate(
    *,
    account_id: str,
    candidate_id: int,
    reviewer: str,
    publication: tuple[str, str] | None,
) -> dict | None:
    """Commit the decision and published FAQ together, including concurrent reviews."""
    init_db()
    now = int(time.time())
    status = "published" if publication is not None else "rejected"
    values: dict = {"status": status, "reviewed_by": reviewer, "reviewed_at": now}
    if publication is not None:
        values.update(question=publication[0], answer=publication[1])
    scope = (
        faq_candidates.c.id == candidate_id,
        account_id_matches(faq_candidates.c.account_id, account_id),
    )
    with get_engine().begin() as conn:
        changed = conn.execute(update(faq_candidates).where(
            *scope, faq_candidates.c.status == "pending_review"
        ).values(**values)).rowcount
        candidate = conn.execute(select(faq_candidates).where(*scope)).mappings().first()
        if candidate is None:
            return None
        if not changed:
            if candidate["status"] == status and (
                publication is None or (candidate["question"], candidate["answer"]) == publication
            ):
                return dict(candidate)
            raise FAQReviewConflict
        if publication is not None:
            conn.execute(insert(faq_documents).values(
                account_id=account_id,
                question=candidate["question"],
                answer=candidate["answer"],
                score=candidate["score"],
                status="approved",
                source="reviewed",
                created_at=now,
            ))
        return dict(candidate)


def list_tool_calls(
    conversation_id: str,
    account_id: str,
    limit: int = 100,
) -> list[dict]:
    init_db()
    with get_engine().connect() as conn:
        rows = conn.execute(
            select(tool_calls)
            .select_from(
                tool_calls.join(
                    conversations,
                    tool_calls.c.conversation_id == conversations.c.id,
                )
            )
            .where(tool_calls.c.conversation_id == conversation_id)
            .where(~managed_conversation_filter())
            .where(account_id_matches(conversations.c.account_id, account_id))
            .order_by(desc(tool_calls.c.created_at), desc(tool_calls.c.id))
            .limit(limit)
        ).mappings().all()
    return [_decode_json_fields(dict(row), ("input_json", "output_json")) for row in rows]


def list_quality_reviews(
    account_id: str,
    conversation_id: str | None = None,
    limit: int = 50,
) -> list[dict]:
    init_db()
    query = select(quality_reviews).order_by(
        desc(quality_reviews.c.created_at),
        desc(quality_reviews.c.id),
    ).limit(limit)
    query = query.where(account_id_matches(quality_reviews.c.account_id, account_id))
    if conversation_id:
        query = query.where(quality_reviews.c.conversation_id == conversation_id)
    with get_engine().connect() as conn:
        rows = conn.execute(query).mappings().all()
    return [_decode_json_fields(dict(row), ("structured_result",)) for row in rows]


def list_faq_candidates(
    account_id: str | None = None,
    limit: int = 50,
    candidate_id: int | None = None,
) -> list[dict]:
    init_db()
    query = select(faq_candidates).order_by(
        case((faq_candidates.c.status == "pending_review", 0), else_=1),
        desc(faq_candidates.c.created_at),
        desc(faq_candidates.c.id),
    ).limit(limit)
    if account_id:
        query = query.where(account_id_matches(faq_candidates.c.account_id, account_id))
    if candidate_id is not None:
        query = query.where(faq_candidates.c.id == candidate_id)
    with get_engine().connect() as conn:
        rows = conn.execute(query).mappings().all()
    return [dict(row) for row in rows]


def list_pending_faq_work(accounts: frozenset[str], offset: int, limit: int) -> list[dict]:
    if not accounts:
        return []
    init_db()
    query = select(
        faq_candidates.c.id, faq_candidates.c.account_id, faq_candidates.c.question, faq_candidates.c.created_at,
    ).where(
        or_(*(account_id_matches(faq_candidates.c.account_id, account) for account in accounts)),
        faq_candidates.c.status == "pending_review",
    ).order_by(faq_candidates.c.created_at, faq_candidates.c.id).offset(offset).limit(limit)
    with get_engine().connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def _decode_json_fields(item: dict, fields: tuple[str, ...]) -> dict:
    for field in fields:
        try:
            item[field] = json.loads(item.get(field) or "{}")
        except json.JSONDecodeError:
            item[field] = {}
    return item
