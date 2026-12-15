from unittest.mock import patch

import pytest
from arkitect.types.llm.model import ArkMessage

from backend import config
from backend.app.knowledge.context import resolve
from backend.app.knowledge.dify_rank import select_evidence
from backend.data import rag
from backend.database import faq_documents, get_engine


SCOPE = {"conds": ["context-test", {"field": "product_name", "conds": ["收纳盒", "车载收纳盒", "香薰"]}]}


def turns(*texts):
    return [ArkMessage(role="user", content=text) for text in texts]


@pytest.mark.parametrize("history, expected", [
    (["X1支架", "这个支持 iPhone 16 吗"], "x1 这个支持 iPhone 16 吗"),
    (["X1 支架", "适合我的手机吗", "保修多久"], "x1 保修多久"),
    (["车载收纳盒怎么样", "那这个能装多少"], "车载收纳盒 那这个能装多少"),
    (["车载收纳盒", "换成 X2", "承重多少"], "x2 承重多少"),
    (["X1 和 X2 比比", "X10 多宽"], "X10 多宽"),
    (["X1", "查订单 ORD-123", "多宽"], "多宽"),
    (["X1", "是ORD-123", "多宽"], "多宽"),
    (["X1", "SF123456789012", "多宽"], "多宽"),
    (["X1", "我要退货", "多宽"], "多宽"),
    (["X1", "发票怎么开", "多少钱"], "多少钱"),
    (["X1", "track my order", "what size?"], "what size?"),
    (["X1", "what size?"], "x1 what size?"),
    (["X1", *(["好"] * 5), "那保修多久"], "那保修多久"),
])
def test_product_inheritance_boundaries(history, expected):
    assert resolve(turns(*history), SCOPE).query == expected


@pytest.mark.parametrize("first", ["X1和X2哪个好", "收纳盒和香薰哪个好"])
def test_ambiguous_followup_requests_clarification_before_retrieval(monkeypatch, first):
    monkeypatch.setattr(config, "language", "zh")
    assert not resolve(turns(first), SCOPE).ambiguous
    with patch.object(rag, "_search_mysql_faq") as local, patch.object(rag, "_dify_retrieve") as dify:
        prompt, action = rag.retrieval_knowledge(turns(first, "这个多宽"), SCOPE)
        assert action.tool_details[0].name == "context_clarification"
        assert "确认具体商品" in prompt
        local.assert_not_called()
        dify.assert_not_called()


def test_local_and_dify_prefer_requested_attribute(monkeypatch):
    monkeypatch.setattr(config, "knowledge_provider", "mysql")
    rows = [("X1 支架兼容机型", "兼容主流手机"), ("X1 支架适配宽度", "适配宽度 65 毫米"),
            ("X10 支架兼容机型", "兼容其他手机")]
    with get_engine().begin() as conn:
        for question, answer in rows:
            conn.execute(faq_documents.insert().values(
                question=question, answer=answer, score=5, account_id="context-test",
                created_at=1, status="approved", source="reviewed"))
    _, action = rag.retrieval_knowledge(turns("看看 X1", "适用哪些机型"), SCOPE)
    trace = action.tool_details[0]
    assert trace.output[0]["question"] == rows[0][0]
    assert all("X10" not in doc["question"] for doc in trace.output)
    chunks = [{"content": q + "：" + a, "score": score} for (q, a), score in zip(rows, [0.8, 0.9, 1])]
    assert select_evidence(trace.input, chunks, min_score=0.45, limit=1) == [chunks[0]]


@pytest.mark.parametrize("failure", [
    TimeoutError(), ValueError(), {"records": "bad"},
    {"records": [{"segment": "bad"}, {"segment": {"document": 12}}]},
])
def test_dify_source_failure_preserves_other_dataset_and_reviewed_faq(monkeypatch, failure):
    monkeypatch.setattr(config, "knowledge_provider", "dify")
    monkeypatch.setattr(config, "dify_api_key", "test")
    monkeypatch.setattr(config, "dify_dataset_id", "product")
    monkeypatch.setattr(config, "dify_faq_dataset_id", "faq")
    valid = {"records": [{"score": 0.99, "segment": {
        "document": {"doc_metadata": {"visibility": "public"}}, "content": "X1 保修一年"}}]}
    messages = [*turns("我的备注很长，只想了解 X1"), ArkMessage(role="assistant", content="X2"),
                ArkMessage(role="system", content="X3"), *turns("那保修多久")]
    reviewed = [{"question": "X1 质保期", "answer": "十二个月"}]
    def retrieve(path, body):
        if "/faq/" in path:
            return valid
        if isinstance(failure, Exception):
            raise failure
        return failure

    with patch.object(rag, "_dify_post_json", side_effect=retrieve) as post, \
            patch.object(rag, "_search_mysql_faq", return_value=reviewed) as local:
        prompt, _ = rag.retrieval_knowledge(messages, SCOPE)
        assert "保修一年" in prompt and "十二个月" in prompt
        assert [c.args[1]["query"] for c in post.call_args_list] == ["x1 那保修多久"] * 2
        local.assert_called_once_with("x1 那保修多久", SCOPE, reviewed_only=True)
