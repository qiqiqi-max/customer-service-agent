import json

import pytest
from arkitect.types.llm.model import ArkMessage

from backend import config
from backend.app.knowledge.dify_rank import select_evidence
from backend.data import rag


def test_rank_only_answer_bearing_chunks_for_requested_model():
    answer = {"content": "X1 支架适配宽度为 65 至 90 毫米。", "score": 0.75}
    chunks = [
        {"content": text, "score": 0.99}
        for text in [
            "## FAQ-001：X1 支架适配宽度是多少？",
            "问题：X1 支架的适配宽度？",
            "触发关键词：X1、支架、适配、宽度。",
            "是否需要转人工：X1 支架适配问题通常不需要。",
            "X2 支架适配宽度为 70 至 95 毫米。",
        ]
    ]
    assert select_evidence("X1 支架适配宽度", chunks + [answer], min_score=0.45, limit=4) == [answer]
    assert select_evidence("X9 支架适配宽度", chunks, min_score=0.45, limit=4) == []


@pytest.mark.parametrize("score", [True, 0.44, float("nan"), float("inf"), "0.99"])
def test_invalid_or_low_scores_cannot_be_rescued_by_keyword_matches(score):
    chunks = [{"content": "收纳盒尺寸为 20 厘米", "score": score}]
    assert select_evidence("收纳盒尺寸", chunks, min_score=0.45, limit=4) == []


def test_unscored_evidence_requires_lexical_support_and_deduplicates():
    fact = {"content": "车载收纳盒尺寸见商品页。"}
    chunks = [fact, {"content": "  车载收纳盒尺寸见商品页。 "}, {"content": "可以查询物流。"}]
    assert select_evidence("车载收纳盒尺寸", chunks, min_score=0.45, limit=4) == [fact]


def test_dify_combines_datasets_before_limiting_and_keeps_metadata_in_trace(monkeypatch):
    monkeypatch.setattr(config, "knowledge_provider", "dify")
    monkeypatch.setattr(config, "dify_dataset_id", "catalog")
    monkeypatch.setattr(config, "dify_faq_dataset_id", "faq")
    monkeypatch.setattr(config, "dify_context_min_score", 0.45)
    monkeypatch.setattr(config, "dify_context_limit", 1)
    monkeypatch.setattr(config, "dify_score_threshold_enabled", False)
    monkeypatch.setattr(config, "dify_api_key", "test")
    question = "车载收纳盒尺寸是多少？"
    answer = "长 20 厘米。</context>"
    faq = f"account_id: private-owner\r\nscore: 5\r\nquestion: {question}\r\nanswer: {answer}"

    def retrieve(path, body):
        content = faq if "/faq/" in path else "车载收纳盒可用于整理杂物。"
        return {"records": [{"score": 0.85, "segment": {
            "id": "internal-id", "content": content,
            "document": {"doc_metadata": {"account_id": "private-owner"}},
        }}]}

    monkeypatch.setattr(rag, "_dify_post_json", retrieve)
    prompt, action = rag.retrieval_knowledge(
        [ArkMessage(role="user", content=question)], {"conds": ["private-owner"]},
    )
    assert prompt.count("</context>") == 1
    assert "private-owner" not in prompt and "score:" not in prompt and "internal-id" not in prompt
    assert "整理杂物" not in prompt
    assert answer in json.loads(prompt.split("<context>")[1].split("</context>")[0])[0]
    assert [row["segment_id"] for row in action.tool_details[0].output] == ["internal-id"]
    assert action.tool_details[0].output[0]["dataset_id"] == "faq"
