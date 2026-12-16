"""Build offline evaluation samples from resolved AI replies.

The helpers in this module are deliberately side-effect free: they only compose
and validate the download payload. Persisting samples, editing the original
answer and training a model are outside this service.
"""

import re
import unicodedata

from backend.faq_privacy import redact_faq_text


class SampleInvalid(Exception):
    """The submitted sample cannot leave the internal review console."""


PLACEHOLDER = "[已脱敏]"
VERSION = 1

# Reviewers may paste the placeholder back with spaces between its characters.
_PLACEHOLDER = re.compile(r"\[\s*已\s*脱\s*敏\s*\]")

# redact_faq_text already covers phone numbers, e-mail addresses, order numbers,
# account names and shipping addresses. These patterns add credentials and
# one-time codes, which reviewers must also never copy into an offline sample.
_SECRET_WORDS = (
    r"api[ _-]?key|secret[ _-]?key|access[ _-]?key|password|passwd|pwd|"
    r"token|密钥|秘钥|密码|令牌"
)
_CREDENTIAL = re.compile(
    r"(?:" + _SECRET_WORDS + r")\s*(?:[:=：]|是|为|is\b)\s*[^\s，。；;、,]{4,}"
    r"|(?:" + _SECRET_WORDS + r")\s+[A-Za-z0-9][A-Za-z0-9._~+/=-]{3,}"
    r"|(?:密钥|秘钥|密码|令牌)\s*[A-Za-z0-9][A-Za-z0-9_-]{3,}"
    r"|(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}"
    r"|(?<![A-Za-z0-9])conv_[A-Za-z0-9]{32,}(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9])authorization\s*[:：]\s*bearer\s+[^\s，。；;、,]+",
    re.IGNORECASE,
)
# Order and waybill labels are sensitive even when the value follows the label
# without a colon or a space, for example "订单号A12345".
_ORDER = re.compile(
    r"(?:订单编号|订单号|物流单号|物流号|运单号|快递单号|快递号|退货单号|账号)"
    r"\s*[:：]?\s*[A-Za-z0-9_-]+",
    re.IGNORECASE,
)
_ONE_TIME_CODE = re.compile(
    r"(?:验证码|校验码|动态码|verification[ _-]?code|one[ _-]?time[ _-]?(?:code|password)|otp)"
    r"[^\d]{0,10}\d{4,8}",
    re.IGNORECASE,
)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _fold(text: str) -> str:
    """Compare text without case or whitespace differences."""
    return re.sub(r"\s+", "", _normalize(text)).casefold()


def _string_values(values) -> tuple[str, ...]:
    """Ignore missing identifiers and non-string values from callers."""
    return tuple(value for value in (values or ()) if isinstance(value, str) and value)


def _redact(text: str, values: tuple[str, ...]) -> str:
    cleaned = redact_faq_text(_normalize(text))
    cleaned = _PLACEHOLDER.sub(PLACEHOLDER, cleaned)
    cleaned = _CREDENTIAL.sub(PLACEHOLDER, cleaned)
    cleaned = _ORDER.sub(PLACEHOLDER, cleaned)
    cleaned = _ONE_TIME_CODE.sub(PLACEHOLDER, cleaned)
    for value in sorted(_string_values(values), key=len, reverse=True):
        cleaned = re.sub(re.escape(_normalize(value)), PLACEHOLDER, cleaned, flags=re.IGNORECASE)
    return cleaned


def _clean(text: str, values: tuple[str, ...], limit: int) -> str:
    return _redact(text, values)[:limit].strip()


def _sensitive(text: str, values: tuple[str, ...]) -> bool:
    normalized = _normalize(text)
    return _PLACEHOLDER.search(normalized) is not None or _redact(normalized, values) != normalized


def preview(context: dict) -> dict:
    """Return only the redacted context needed to draft one sample."""
    return {
        "question": _clean(context["question"], context["values"], 500),
        "correction": _clean(context["comment"], context["values"], 500),
    }


def build(context: dict, question: str, required: str, forbidden: str) -> dict:
    """Validate one sample and return the exact downloadable payload."""
    question, required, forbidden = question.strip(), required.strip(), forbidden.strip()
    for value in (question, required, forbidden):
        if _sensitive(value, context["values"]):
            raise SampleInvalid("评测样本包含账号、订单、工单、作者或密钥等敏感信息，请先脱敏。")
    if not question or len(question) > 500:
        raise SampleInvalid("问题长度需为 1-500 个字符。")
    if not required or len(required) > 100:
        raise SampleInvalid("必含文字长度需为 1-100 个字符。")
    if len(forbidden) > 100:
        raise SampleInvalid("禁用文字长度需为 0-100 个字符。")
    if _fold(forbidden) and _fold(forbidden) in _fold(required):
        raise SampleInvalid("必含文字不能包含被禁止的文字。")
    return {"version": VERSION, "samples": [{
        "question": question, "required": required, "forbidden": forbidden,
    }]}
