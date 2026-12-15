from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from threading import Barrier, BoundedSemaphore, Event

import pytest
from arkitect.types.llm.model import ArkMessage

from backend import config
from backend.data import rag


@pytest.fixture
def retrieve(monkeypatch):
    monkeypatch.setattr(config, "knowledge_provider", "dify")
    monkeypatch.setattr(config, "dify_dataset_id", "catalog")
    monkeypatch.setattr(config, "dify_faq_dataset_id", "faq")
    monkeypatch.setattr(config, "dify_score_threshold_enabled", False)
    monkeypatch.setattr(config, "dify_context_min_score", 0.45)
    monkeypatch.setattr(config, "dify_context_limit", 4)
    monkeypatch.setattr(config, "dify_retrieval_timeout_seconds", 2)
    return lambda: rag.retrieval_knowledge([ArkMessage(role="user", content="支架")], {"conds": ["test"]})


def test_both_datasets_overlap_reviewed_search_and_preserve_order(monkeypatch, retrieve):
    barrier = Barrier(3, timeout=2)
    request_id = ContextVar("request_id")
    request_id.set("current")
    faq_ready = Event()

    def remote(dataset, *args, **kwargs):
        assert request_id.get() == "current"
        barrier.wait()
        if dataset == "catalog":
            assert faq_ready.wait(1)
        else:
            faq_ready.set()
        return [{"content": dataset, "score": 0.9}]

    def local(*args, reviewed_only):
        assert reviewed_only
        barrier.wait()
        return [{"question": "本地问题", "answer": "审核通过"}]

    monkeypatch.setattr(rag, "_dify_retrieve", remote)
    monkeypatch.setattr(rag, "_search_mysql_faq", local)
    prompt, action = retrieve()
    assert "审核通过" in prompt
    assert [row["content"] for row in action.tool_details[0].output] == ["catalog", "faq"]


def test_deadline_keeps_fast_results_and_slow_jobs_keep_their_slots(monkeypatch, retrieve):
    release, started = Event(), Event()
    calls = []
    monkeypatch.setattr(config, "dify_retrieval_timeout_seconds", 0.15)
    monkeypatch.setattr(rag, "_dify_slots", BoundedSemaphore(2))
    monkeypatch.setattr(rag, "_search_mysql_faq", lambda *a, **kw: [{"question": "本地", "answer": "已审核"}])

    def remote(dataset, *args, **kwargs):
        calls.append(dataset)
        if dataset == "catalog":
            started.set()
            assert release.wait(3)
        return [{"content": dataset, "score": 0.9}]

    monkeypatch.setattr(rag, "_dify_retrieve", remote)
    with ThreadPoolExecutor(max_workers=2) as pool:
        monkeypatch.setattr(rag, "_dify_pool", pool)
        try:
            prompt, _ = retrieve()
            assert started.is_set() and "catalog" not in prompt and "faq" in prompt and "已审核" in prompt
            prompt, _ = retrieve()
            assert "已审核" in prompt and calls.count("catalog") == 2 and calls.count("faq") == 1
            assert "已审核" in retrieve()[0] and len(calls) == 3
        finally:
            release.set()
    assert rag._dify_slots.acquire(blocking=False)
    assert rag._dify_slots.acquire(blocking=False)
