import unicodedata

import pytest

from backend.app.services import evaluation_sample


def _context(question="", comment="", values=()):
    return {"question": question, "comment": comment, "values": values}


def _preview(question, comment="", values=()):
    return evaluation_sample.preview(_context(question, comment, values))


def test_preview_redacts_credentials_and_order_numbers():
    question = (
        "Authorization: Bearer abcdef123456，密码：hunter2，token abcdef，"
        "订单号A12345，物流号SF1234567890，conv_0123456789abcdef0123456789abcdef"
    )
    correction = "password: secret123，订单编号B98765"
    redacted = _preview(question, correction)

    assert redacted["question"].count(evaluation_sample.PLACEHOLDER) == 6
    assert redacted["correction"].count(evaluation_sample.PLACEHOLDER) == 2
    for value in ("abcdef123456", "hunter2", "token abcdef", "A12345",
                  "SF1234567890", "conv_0123456789abcdef0123456789abcdef"):
        assert value not in redacted["question"]
    for value in ("secret123", "B98765"):
        assert value not in redacted["correction"]


@pytest.mark.parametrize("text", [
    "密码：hunter2",
    "password=hunter2",
    "Authorization: Bearer abcdef123456",
    "token abcdef",
    "订单号A12345",
    "物流号SF1234567890",
    "conv_0123456789abcdef0123456789abcdef",
    "[已 脱 敏]",
])
def test_submission_rejects_each_sensitive_form(text):
    with pytest.raises(evaluation_sample.SampleInvalid):
        evaluation_sample.build(_context(), f"退款 {text} 怎么处理", "退款", "")


def test_pasted_placeholder_with_spaces_is_normalized_for_preview():
    context = _context("退款 [已 脱 敏] 怎么处理")
    assert evaluation_sample.preview(context)["question"] == "退款 [已脱敏] 怎么处理"
    with pytest.raises(evaluation_sample.SampleInvalid):
        evaluation_sample.build(context, "退款 [已 脱 敏] 怎么处理", "退款", "")


def test_values_ignore_non_string_identifiers():
    redacted = _preview("编号 abcxyz 如何处理", values=("ABCXYZ", None, 42, ["x"]))
    assert "abcxyz" not in redacted["question"]
    assert evaluation_sample.PLACEHOLDER in redacted["question"]

    sample = evaluation_sample.build(
        _context(values=("ABCXYZ", None, 42, ["x"])), "退款多久到账？", "三个工作日", "",
    )
    assert sample["samples"][0]["question"] == "退款多久到账？"


def test_normal_return_inquiry_keeps_nfkc_preview_and_is_accepted():
    text = "退货申请怎么处理？订单还没收到"
    redacted = _preview(text)
    assert redacted["question"] == unicodedata.normalize("NFKC", text)

    sample = evaluation_sample.build(_context(), text, "退货", "")
    assert sample["samples"][0]["question"] == text


@pytest.mark.parametrize("text", [
    "订单退货流程是什么？",
    "退货物流怎么查？",
    "退货单号还没有收到",
])
def test_normal_return_inquiry_is_not_sensitive(text):
    sample = evaluation_sample.build(_context(), text, "退货", "")
    assert sample["samples"][0]["question"] == text
