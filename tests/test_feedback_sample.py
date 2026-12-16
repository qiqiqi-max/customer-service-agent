import json
import unicodedata

from sqlalchemy import func, select, update

from backend.conversation_store import append_message
from backend.database import get_engine, messages, reply_feedback
from backend.evaluations import replay
from tests.test_after_sales_api import OTHER_SUPERVISOR, SUPERVISOR, sales_client
from tests.test_reply_review import _answered
from tests.test_support_tickets import ACCOUNT, AGENT, CUSTOMER, OUTSIDER, TEAMMATE


def resolved_answer(client, comment="请补充退款到账说明，不要承诺具体日期。"):
    tid, mid = _answered(client)
    assert client.post(f"/api/support/tickets/{tid}/claim", headers=AGENT).is_success
    path = f"/api/support/tickets/{tid}/ai-review/{mid}"
    assert client.post(path, headers=AGENT, json={
        "revision": 0, "verdict": "needs_fix", "reason": "wording", "comment": comment,
    }).is_success
    assert client.post(path, headers=AGENT, json={"verdict": "resolved", "revision": 1}).is_success
    return tid, mid


def test_resolved_reply_exports_one_sample_without_storing_it(sales_client, tmp_path):
    client = sales_client
    tid, mid = _answered(client)
    page = f"/api/support/tickets/{tid}/ai-review"
    submit = f"{page}/{mid}"
    preview = f"{submit}/sample-preview"
    sample = f"{submit}/sample"

    assert client.get(page, headers=SUPERVISOR).json()["can_export"] is True
    assert client.get(page, headers=TEAMMATE).json()["can_export"] is False
    assert client.post(preview, headers=SUPERVISOR, json={"revision": 0}).status_code == 409
    assert client.post(sample, headers=SUPERVISOR, json={
        "revision": 0, "question": "问题", "required": "答案", "forbidden": "",
    }).status_code == 409

    assert client.post(f"/api/support/tickets/{tid}/claim", headers=AGENT).is_success
    comment = "请说明退款到账时间，不要承诺具体日期。"
    change = {"revision": 0, "verdict": "needs_fix", "reason": "wording", "comment": comment}
    assert client.post(submit, headers=AGENT, json=change).is_success
    assert client.post(preview, headers=SUPERVISOR, json={"revision": 1}).status_code == 409
    assert client.post(submit, headers=AGENT, json={"verdict": "resolved", "revision": 1}).is_success

    body = {"revision": 2, "question": "退款多久到账？", "required": "评测标记必含",
            "forbidden": "评测标记禁用"}
    for actor in (AGENT, TEAMMATE):
        assert client.post(preview, headers=actor, json={"revision": 2}).status_code == 403
        assert client.post(sample, headers=actor, json=body).status_code == 403

    assert client.post(preview, headers=SUPERVISOR, json={"revision": 1}).status_code == 409
    context = client.post(preview, headers=SUPERVISOR, json={"revision": 2})
    assert context.status_code == 200
    assert context.headers["cache-control"] == "no-store"
    assert set(context.json()) == {"question", "correction"}
    assert context.json()["question"] == "物流进度如何?"
    assert context.json()["correction"] == unicodedata.normalize("NFKC", comment)

    response = client.post(sample, headers=SUPERVISOR, json=body)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith("attachment;")
    document = response.json()
    assert set(document) == {"version", "samples"}
    assert document == {"version": 1, "samples": [{
        "question": body["question"], "required": body["required"], "forbidden": body["forbidden"],
    }]}
    with get_engine().connect() as conn:
        stored = conn.scalar(select(func.count()).select_from(reply_feedback).where(
            reply_feedback.c.message_id == mid,
        ))
    assert stored == 1
    public = client.get(f"/api/customer/tickets/{tid}", headers=CUSTOMER).json()
    assert all(body["required"] not in row["content"] for row in public["messages"])

    samples_path = tmp_path / "replay-samples.json"
    samples_path.write_bytes(response.content)
    answers_bad = tmp_path / "answers-forbidden.json"
    answers_bad.write_text(
        json.dumps([f"{body['required']}，{body['forbidden']}。"], ensure_ascii=False),
        encoding="utf-8",
    )
    answers_ok = tmp_path / "answers-compliant.json"
    answers_ok.write_text(
        json.dumps([f"退款会{body['required']}。"], ensure_ascii=False),
        encoding="utf-8",
    )
    bad_output = tmp_path / "report-forbidden.json"
    ok_output = tmp_path / "report-compliant.json"
    assert replay.main(["--samples", str(samples_path), "--answers", str(answers_bad),
                        "--output", str(bad_output)]) == 1
    assert replay.main(["--samples", str(samples_path), "--answers", str(answers_ok),
                        "--output", str(ok_output)]) == 0

    bad_report = json.loads(bad_output.read_text(encoding="utf-8"))
    ok_report = json.loads(ok_output.read_text(encoding="utf-8"))
    assert bad_report["mode"] == ok_report["mode"] == "offline"
    assert bad_report["sample_set_sha256"] == ok_report["sample_set_sha256"]
    assert (bad_report["passed"], bad_report["total"]) == (0, 1)
    assert (ok_report["passed"], ok_report["total"]) == (1, 1)
    assert bad_report["cases"][0]["reason"] == "forbidden_present"
    assert ok_report["cases"][0]["reason"] is None
    assert bad_output.read_bytes() != ok_output.read_bytes()
    for path in (bad_output, ok_output):
        content = path.read_text(encoding="utf-8")
        for field in ("question", "required", "forbidden"):
            assert body[field] not in content


def test_sample_endpoints_recheck_scope_source_and_ticket(sales_client):
    client = sales_client
    tid, mid = resolved_answer(client)
    _, foreign = resolved_answer(client)
    with get_engine().begin() as conn:
        staff_message = append_message(conn, tid, "assistant", "人工回复", {"source": "staff"})
    public = client.get(f"/api/customer/tickets/{tid}", headers=CUSTOMER).json()
    customer_message = public["messages"][0]["id"]
    path = f"/api/support/tickets/{tid}/ai-review/{mid}"
    preview = path + "/sample-preview"
    sample = path + "/sample"
    body = {"revision": 2, "question": "退款多久到账？", "required": "三个工作日", "forbidden": ""}

    for actor, status in [(CUSTOMER, 401), (OUTSIDER, 403), (OTHER_SUPERVISOR, 404)]:
        assert client.post(preview, headers=actor, json={"revision": 2}).status_code == status
        assert client.post(sample, headers=actor, json=body).status_code == status
    for actor in (AGENT, TEAMMATE):
        assert client.post(preview, headers=actor, json={"revision": 2}).status_code == 403
        assert client.post(sample, headers=actor, json=body).status_code == 403
    for other in (foreign, staff_message, customer_message):
        assert client.post(f"/api/support/tickets/{tid}/ai-review/{other}/sample-preview",
                           headers=SUPERVISOR, json={"revision": 2}).status_code == 404
        assert client.post(f"/api/support/tickets/{tid}/ai-review/{other}/sample",
                           headers=SUPERVISOR, json=body).status_code == 404
    assert client.post(preview, headers=SUPERVISOR, json={"revision": 1}).status_code == 409
    assert client.post(sample, headers=SUPERVISOR, json={**body, "revision": 1}).status_code == 409
    context = client.post(preview, headers=SUPERVISOR, json={"revision": 2})
    assert context.status_code == 200
    assert context.headers["cache-control"] == "no-store"
    exported = client.post(sample, headers=SUPERVISOR, json=body)
    assert exported.status_code == 200
    assert exported.headers["cache-control"] == "no-store"

    assert client.post(f"/api/support/tickets/{tid}/transfer", headers=AGENT, json={
        "staff_id": "support-teammate", "reason": "请继续核实",
    }).is_success
    for actor in (AGENT, TEAMMATE):
        assert client.post(preview, headers=actor, json={"revision": 2}).status_code == 403
        assert client.post(sample, headers=actor, json=body).status_code == 403
    assert client.post(preview, headers=SUPERVISOR, json={"revision": 2}).status_code == 200
    assert client.post(f"/api/support/tickets/{tid}/close", headers=TEAMMATE).is_success
    for actor in (AGENT, TEAMMATE):
        assert client.post(preview, headers=actor, json={"revision": 2}).status_code == 403
    assert client.post(preview, headers=SUPERVISOR, json={"revision": 2}).status_code == 200


def test_sample_preview_and_submission_reject_private_content(sales_client):
    client = sales_client
    tid, mid = resolved_answer(
        client, comment=f"请联系 {ACCOUNT} 并核对验证码 654321，再说明退款时间。",
    )
    public = client.get(f"/api/customer/tickets/{tid}", headers=CUSTOMER).json()
    question_id = public["messages"][0]["id"]
    with get_engine().begin() as conn:
        conn.execute(update(messages).where(messages.c.id == question_id).values(
            content=f"账号 {ACCOUNT} 电话 13800138000 的退款进度如何？",
        ))
    path = f"/api/support/tickets/{tid}/ai-review/{mid}"
    preview = client.post(path + "/sample-preview", headers=SUPERVISOR, json={"revision": 2})
    assert preview.status_code == 200
    assert preview.headers["cache-control"] == "no-store"
    context = preview.json()
    assert set(context) == {"question", "correction"}
    for value in (ACCOUNT, "13800138000", "654321"):
        assert value not in context["question"] + context["correction"]
    assert "[已脱敏]" in context["question"] and "[已脱敏]" in context["correction"]

    sample = path + "/sample"
    base = {"revision": 2, "question": "退款多久到账？", "required": "三个工作日", "forbidden": "当天"}
    cases = [
        {"question": f"账号 {ACCOUNT} 如何退款？"},
        {"required": "电话 13800138000"},
        {"forbidden": "sk-live-1234567890"},
        {"question": "退款 [已脱敏] 怎么处理？"},
        {"required": "退款 三个 工作日", "forbidden": "退款三个工作日"},
        {"required": "退款３天", "forbidden": "退款 3 天"},
    ]
    for override in cases:
        response = client.post(sample, headers=SUPERVISOR, json={**base, **override})
        assert response.status_code == 422
        for value in override.values():
            assert value not in response.text
    for override in ({"question": ""}, {"required": "   "},
                     {"question": "a" * 501}, {"required": "a" * 101}, {"forbidden": "a" * 101}):
        response = client.post(sample, headers=SUPERVISOR, json={**base, **override})
        assert response.status_code == 422
        assert "a" * 101 not in response.text
