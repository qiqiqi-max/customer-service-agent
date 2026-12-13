import json

import pytest
from arkitect.types.llm.model import ArkMessage
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import backend.config as config
import backend.main as main
from backend.data import rag
from backend.database import faq_documents, get_engine


ACCOUNT = "faq-evaluation"
AGENT = {"X-API-Key": "faq-agent"}
REVIEWER = {"X-API-Key": "faq-reviewer"}
QUESTION = "退货退款多久能到账？"
ANSWER = "退款审核通过后通常在三个工作日内退回原支付账户。"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "knowledge_provider", "mysql")
    monkeypatch.setattr(config, "mock_mode", False)
    monkeypatch.setenv("STAFF_ACCESS_JSON", json.dumps([
        {"id": "sample-agent", "api_key": "faq-agent", "accounts": [ACCOUNT]},
        {"id": "sample-reviewer", "api_key": "faq-reviewer", "accounts": [ACCOUNT], "can_review_faq": True},
        {"id": "sample-other", "api_key": "faq-other", "accounts": ["other-faq"], "can_review_faq": True},
    ]))
    with TestClient(main.create_server().app) as test_client:
        yield test_client


def submit(client, question=QUESTION, answer=ANSWER, path="/api/faqs"):
    return client.post(path, headers=AGENT, json={
        "account_id": ACCOUNT, "question": question, "answer": answer, "score": 5,
    })


def retrieve(question, account=ACCOUNT):
    return rag.retrieval_knowledge(
        [ArkMessage(role="user", content=question)],
        {"conds": [{"field": "account_id", "conds": [account]}]},
    )


def test_candidate_is_redacted_and_excluded_from_retrieval_until_reviewed(client):
    response = submit(client, answer=ANSWER + " 请联系 13800138000 或 example@example.invalid。")
    assert response.status_code == 200
    candidate = response.json()["candidate"]
    assert candidate["status"] == "pending_review"
    assert "13800138000" not in candidate["answer"]
    assert "example@example.invalid" not in candidate["answer"]
    assert ANSWER not in retrieve(QUESTION)[0]

    path = f"/api/faq-candidates/{candidate['id']}/review"
    review = {"account_id": ACCOUNT, "action": "publish", "question": QUESTION, "answer": ANSWER}
    assert client.post(path, headers=AGENT, json=review).status_code == 403
    assert client.post(path, headers={"X-API-Key": "faq-other"}, json=review).status_code == 403
    published = client.post(path, headers=REVIEWER, json=review)
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert published.json()["reviewed_by"] == "sample-reviewer"
    assert client.post(path, headers=REVIEWER, json=review).status_code == 200
    with get_engine().connect() as conn:
        count = conn.scalar(select(func.count()).select_from(faq_documents).where(
            faq_documents.c.account_id == ACCOUNT, faq_documents.c.question == QUESTION
        ))
    assert count == 1


def test_legacy_submission_joins_queue_and_rejection_keeps_it_out_of_search(client):
    question = "如何核对退款凭证编号？"
    response = submit(client, question, "通过售后记录查看退款凭证。",
                      path="/api/v3/bots/chat/completions/save_faq")
    assert response.status_code == 200
    candidate = response.json()["candidate"]
    path = f"/api/faq-candidates/{candidate['id']}/review"
    rejected = client.post(path, headers=REVIEWER, json={"account_id": ACCOUNT, "action": "reject"})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert client.post(path, headers=REVIEWER, json={
        "account_id": ACCOUNT, "action": "publish", "question": question, "answer": "查看凭证。",
    }).status_code == 409
    assert retrieve(question)[1].tool_details[0].output == []


def test_chinese_faq_evaluation_covers_paraphrases_evidence_and_no_hit(client, monkeypatch):
    account = ACCOUNT
    question = "纸质发票抬头怎么修改？"
    answer = "请在开票前到订单详情修改发票抬头。"
    pending = submit(client, question, answer).json()["candidate"]
    result = client.post(f"/api/faq-candidates/{pending['id']}/review", headers=REVIEWER, json={
        "account_id": account, "action": "publish", "question": question, "answer": answer,
    })
    assert result.status_code == 200
    for query in (question, "我想更改发票抬头，请问怎么办？"):
        prompt, details = retrieve(query)
        hit = details.tool_details[0].output[0]
        assert hit["question"] == question
        assert hit["answer"] == answer and answer in prompt
        assert hit["id"]
    for query, scope in (("附近哪里可以维修导航仪？", account), (question, "unrelated-account"), ("%", account)):
        prompt, details = retrieve(query, scope)
        assert details.tool_details[0].output == []
        assert answer not in prompt and "不要编造" in prompt
    monkeypatch.setattr(config, "knowledge_provider", "dify")
    monkeypatch.setattr(config, "dify_dataset_id", "")
    monkeypatch.setattr(config, "dify_faq_dataset_id", "")
    assert answer in retrieve(question)[0]


def test_reviewer_cannot_publish_new_sensitive_content(client):
    pending = submit(client, "如何查看物流进度？", "到订单页查看。").json()["candidate"]
    response = client.post(f"/api/faq-candidates/{pending['id']}/review", headers=REVIEWER, json={
        "account_id": ACCOUNT, "action": "publish", "question": "如何查看物流进度？",
        "answer": "您的电话是 138-0013-8000。",
    })
    assert response.status_code == 422
    assert "138-0013-8000" not in response.text


def test_faq_submission_and_review_redact_customer_reference_from_agent_reply(client):
    answer = f"已查到账号 {ACCOUNT} 下共有三笔订单。"
    pending = submit(client, "如何查看我的订单？", answer).json()["candidate"]
    assert ACCOUNT not in pending["answer"]
    response = client.post(f"/api/faq-candidates/{pending['id']}/review", headers=REVIEWER, json={
        "account_id": ACCOUNT, "action": "publish", "question": pending["question"], "answer": answer,
    })
    assert response.status_code == 422
    assert ACCOUNT not in response.text
