import json
from unittest.mock import Mock

import httpx
import numpy as np
import pytest
from sqlalchemy import create_engine, func, select

from backend import config
from backend.app.knowledge import elastic, embedding
from backend.data import rag
from backend.database import faq_documents as faq
from backend.tools import faq_index as index


def row(key, **overrides):
    return dict(dict(id=key, account_id="Case", question=f"保修期限是多久 {key}",
                     answer="一年", status="approved", source="reviewed", created_at=1, score=5),
                **overrides)


@pytest.fixture()
def db(monkeypatch):
    engine = create_engine("sqlite://")
    faq.create(engine)
    monkeypatch.setattr(elastic, "get_engine", lambda: engine)
    monkeypatch.setattr(rag, "get_engine", lambda: engine)
    monkeypatch.setattr(config, "faq_es_url", "http://test")
    monkeypatch.setattr(config, "faq_embedding_enabled", True)
    monkeypatch.setattr(config, "faq_embedding_min_score", 0.65)
    encoder = Mock()
    encoder.encode.return_value = np.ones((1, 512))
    monkeypatch.setattr(embedding, "load", lambda _: encoder)
    yield engine
    engine.dispose()


def response(hits):
    return {"timed_out": False, "_shards": {"failed": 0}, "hits": {"hits": [
        {"_id": str(r["id"]), "_score": score, "_source": {"fingerprint": elastic.fingerprint(r)}}
        for r, score in hits
    ]}}


def test_msearch_is_scoped_and_revalidates_sql(db, monkeypatch):
    rows = [row(1), row(2, account_id="case"), row(3, status="rejected"), row(4, source="runtime"),
            row(5, answer="已经更新"), row(6)]
    with db.begin() as conn:
        conn.execute(faq.insert(), rows)

    def handle(request):
        assert request.url.path.endswith("/_msearch")
        assert request.content.endswith(b"\n")
        _, sparse, _, dense = map(json.loads, request.content.splitlines())
        filters = sparse["query"]["bool"]["filter"]
        assert filters == dense["knn"]["filter"] == [
            {"term": {"account_id": "Case"}}, {"term": {"status": "approved"}},
            {"term": {"source": "reviewed"}},
        ]
        assert dense["knn"]["similarity"] == 0.65
        assert len(dense["knn"]["query_vector"]) == 512
        return httpx.Response(200, json={"responses": [
            response([]), response([(r, 0.9) for r in rows[:4]] + [(row(5), 0.99), (row(6), 0.8)])
        ]})

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(elastic, "client", lambda *args: client)
        results = rag._search_mysql_faq("这东西能保几年", {"conds": ["Case"]}, reviewed_only=True)
    assert results == [row(1)]


def test_rrf_uses_es_order_and_keeps_model_constraint(db, monkeypatch):
    rows = [row(1), row(2), row(3)]
    with db.begin() as conn:
        conn.execute(faq.insert(), rows)
    monkeypatch.setattr(elastic, "request", lambda *args, **kw: {"responses": [
        response([(row(1), 999), (row(2), 2)]), response([(row(3), 0.99), (row(2), 0.9)])
    ]})
    assert rag._search_mysql_faq("保修期限是多久", {"conds": ["Case"]})[0]["id"] == 2
    assert not rag._search_mysql_faq("X9 保修期限是多久", {"conds": ["Case"]})


def test_empty_is_authoritative_but_partial_failure_falls_back(db, monkeypatch):
    with db.begin() as conn:
        conn.execute(faq.insert(), row(1))
    results = [response([]), response([])]
    monkeypatch.setattr(elastic, "request", lambda *args, **kw: {"responses": results})
    assert not rag._search_mysql_faq("保修期限", {"conds": ["Case"]})
    results[1]["timed_out"] = True
    assert rag._search_mysql_faq("保修期限", {"conds": ["Case"]}) == [row(1)]


def test_queue_replays_failed_bulk_and_preserves_concurrent_changes(db, monkeypatch):
    index.install_queue(db)
    index.install_queue(db)
    with db.connect() as conn:
        conn.execute(faq.insert(), row(10))
        conn.rollback()
    with db.begin() as conn:
        conn.execute(faq.insert(), [row(2), row(1), row(3, status="pending")])
    encoder = Mock()
    encoder.documents.side_effect = lambda rows: [np.array([r["id"]]) for r in rows]
    payloads = []

    def send(method, path, *, lines):
        payloads.append(lines)
        if len(payloads) == 2:
            with db.begin() as conn:
                conn.execute(faq.update().where(faq.c.id == 1).values(status="rejected"))
                conn.execute(faq.delete().where(faq.c.id == 2))
        return {"items": [
            {op: {"_id": value["_id"], "status": 429 if len(payloads) == 1 else 200}}
            for line in lines for op, value in line.items() if op in ("index", "delete")
        ]}

    monkeypatch.setattr(elastic, "request", send)
    with pytest.raises(RuntimeError):
        index.sync_batch(db, encoder)
    assert index.sync_batch(db, encoder) == 3
    assert payloads[0] == payloads[1]
    assert payloads[0][1]["vector"] == [2]
    assert payloads[0][3]["vector"] == [1]
    assert payloads[0][-1] == {"delete": {"_id": "3"}}
    assert index.sync_batch(db, encoder) == 2
    assert payloads[-1] == [{"delete": {"_id": "1"}}, {"delete": {"_id": "2"}}]
    with db.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(index.events)) == 0
