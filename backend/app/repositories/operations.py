"""Account-scoped operational aggregates. Dates use Shanghai calendar days."""

import json
import math
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import Integer, case, cast, func, select

from backend.database import (account_id_matches, agent_runs as runs, conversations as chats,
                      get_engine, init_db, support_tickets as tickets, ticket_ratings as ratings)

SHANGHAI = timezone(timedelta(hours=8))


def count_if(condition):
    return func.count(case((condition, 1)))


def overview(account_id, days):
    init_db()
    today = datetime.fromtimestamp(time.time(), SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    first = today - timedelta(days=days - 1)
    since = int(first.timestamp())
    scope = account_id_matches(chats.c.account_id, account_id)
    bucket = cast(func.floor((chats.c.created_at - since) / 86400), Integer)
    run_scope = (runs.c.created_at >= since) & scope
    source = runs.join(chats)
    with get_engine().connect() as conn:
        trend = dict(conn.execute(select(bucket, func.count()).where(
            scope, chats.c.created_at >= since
        ).group_by(bucket)).all())
        counts = conn.execute(select(
            func.count().label("total"),
            count_if(tickets.c.status == "closed").label("closed"),
            count_if(tickets.c.status != "open").label("handoffs"),
            func.count(ratings.c.score).label("ratings"),
            func.avg(ratings.c.score).label("average"),
        ).select_from(chats.join(tickets).outerjoin(ratings)).where(
            scope, chats.c.created_at >= since
        )).mappings().one()
        waiting = conn.scalar(select(func.count()).select_from(chats.join(tickets)).where(
            scope, tickets.c.status == "waiting"))
        metrics = conn.execute(select(
            func.count().label("runs"), count_if(runs.c.status == "ok").label("success"),
            func.count(runs.c.first_token_ms).label("streamed"),
            func.count(runs.c.input_tokens).label("metered"),
            func.sum(runs.c.input_tokens + runs.c.output_tokens).label("tokens"),
            func.count(runs.c.cost_cny).label("priced"),
            func.sum(runs.c.cost_cny).label("cost_cny"),
        ).select_from(source).where(run_scope)).mappings().one()

        def p95(column, total):
            if not total:
                return None
            return conn.scalar(select(column).select_from(source).where(
                run_scope, column.is_not(None)
            ).order_by(column).offset(math.ceil(total * 0.95) - 1).limit(1))

        recent = conn.execute(select(runs).select_from(source).where(run_scope)
                              .order_by(runs.c.id.desc()).limit(30)).mappings().all()
        return {
            "tickets": {**counts, "waiting": waiting},
            "metrics": {**metrics, "p95_ms": p95(runs.c.duration_ms, metrics["runs"]),
                        "first_token_p95_ms": p95(runs.c.first_token_ms, metrics["streamed"])},
            "trend": [{"date": (first + timedelta(days=i)).date().isoformat(), "count": trend.get(i, 0)}
                      for i in range(days)],
            "recent": [{**row, "stages": json.loads(row["stages"])} for row in recent],
        }
