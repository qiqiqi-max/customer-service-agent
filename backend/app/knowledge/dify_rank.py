"""Select evidence from Dify results after tenant and visibility checks."""

import math
import re

from backend.app.knowledge import hybrid

# Dify may split a FAQ heading, its answer and the keyword index into separate chunks.
_INDEX = re.compile(
    r"^(?:触发关键词|关键词|适用场景|是否需要转人工|问题|keywords?|applicable scenarios?|question)\s*:"
    r"|^faq[-\s]*\d+\b"
)
_ANSWER = re.compile(r"(?:标准回答|答案|回答|answer)\s*:\s*\S")
_FAQ_HEADER = re.compile(r"^\s*account_id:[^\n]*\nscore:[^\n]*\n(?=question:)", re.I)
# Product names alone can swamp the actual question in a similarity search.
_TOPICS = (
    ("尺寸", "长宽高", "厘米", "毫米", "容积", "容量", "大小", "多宽", "多高", "多长"),
    ("退货", "退款", "换货", "售后", "质量问题", "凭证", "退换"),
    ("物流", "快递", "发货", "运单", "配送", "签收"),
    ("价格", "优惠", "多少钱", "折扣", "售价", "预算"),
    ("适配", "兼容", "型号", "车型", "支持哪些"),
    ("充不上", "充不了", "无法充", "不充电", "对位", "供电", "手机壳"),
)


def _topics(text):
    return {group for group in _TOPICS if any(term in text for term in group)}


def evidence_text(content: str) -> str:
    """Drop bookkeeping fields from FAQ exports before both ranking and prompting."""
    return _FAQ_HEADER.sub("", content).strip()


def _index_only(text):
    if _ANSWER.search(text):
        return False
    lines = [line.lstrip("#* \t-") for line in text.splitlines() if line.strip()]
    return all(_INDEX.match(line) or line.endswith(":") for line in lines)


def select_evidence(query: str, chunks: list[dict], *, min_score: float, limit: int) -> list[dict]:
    """Rank both datasets together. Never pad a weak result set up to the limit."""
    query = hybrid.normalize(query[:512])
    if not query or limit <= 0:
        return []
    terms = set(hybrid.tokens(query))
    models = set(hybrid.MODEL.findall(query))
    topics = _topics(query)
    candidates = []
    for chunk in chunks:
        content = chunk.get("content")
        if not isinstance(content, str):
            continue
        text = hybrid.normalize(evidence_text(content))
        if not text or _index_only(text):
            continue
        if models and not models.issubset(hybrid.MODEL.findall(text)):
            continue
        words = set(hybrid.tokens(text))
        overlap = len(terms & words)
        raw = chunk.get("score")
        if raw is None:
            # Older installations may omit scores. Require independent lexical evidence.
            if query not in text and overlap < 2:
                continue
            raw = min_score
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or raw < min_score:
            continue
        score = raw + 0.10 * overlap / max(1, len(terms))
        if topics & _topics(text):
            score += 0.14
        candidates.append((score, text, words, chunk))

    candidates.sort(key=lambda item: item[0], reverse=True)
    selected = []
    for score, text, words, chunk in candidates:
        if len(selected) >= limit or score < candidates[0][0] - 0.13:
            break
        if any(text == prior or (len(words) >= 5 and len(words & seen) / len(words | seen) >= 0.8)
               for prior, seen, _ in selected):
            continue
        selected.append((text, words, chunk))
    return [chunk for _, _, chunk in selected]
