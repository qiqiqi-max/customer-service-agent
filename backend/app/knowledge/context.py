"""Resolve a follow-up question into a self-contained retrieval query."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from backend.app.knowledge import hybrid

MAX_USER_MESSAGES = 6
_PRODUCT_FIELDS = frozenset({"产品名", "product_name"})

_TOPIC_SWITCH = re.compile(
    r"物流|快递|运单|配送|发货|出库|签收|到货|退款|退货|换货|售后|投诉|转人工|人工客服|发票|开票|订单|地址|"
    r"\b(?:orders?|shipping|delivery|tracking|refunds?|returns?|invoices?|complaints?|address)\b|"
    r"(?<![a-z0-9])(?:ord|trk)[-_]\d+|(?<![a-z0-9])[a-z]{1,6}[-_]?\d{8,}", re.I,
)
_ATTRIBUTE = re.compile(
    r"重量|材质|颜色|规格|使用寿命|安装|使用|清洗|充电|续航|功率|电池|配件|适合|支持\s*(?:iPhone|安卓)|"
    r"\b(?:colou?r|material|install|battery|power|support|fit)\b", re.I,
)


@dataclass(frozen=True)
class Resolution:
    """The retrieval query plus the product context it was resolved from."""

    query: str
    ambiguous: bool = False


def product_names(doc_filter: dict) -> list[str]:
    """Read the tenant's product catalog from an existing document filter."""
    if not isinstance(doc_filter, dict):
        return []
    names = set()
    for item in doc_filter.get("conds") or []:
        if not isinstance(item, dict) or item.get("field") not in _PRODUCT_FIELDS:
            continue
        for value in item.get("conds") or []:
            if isinstance(value, str) and value.strip():
                names.add(value.strip())
    return sorted(names, key=len, reverse=True)


def _entities(text, catalog):
    value = hybrid.normalize(text)
    models = set(hybrid.MODEL.findall(value))
    products = []
    for name in catalog:
        key = hybrid.normalize(name)
        if key not in value or any(key in hybrid.normalize(other) for other in products):
            continue
        if not set(hybrid.MODEL.findall(key)).issubset(models):
            continue
        products.append(name)
    return products, models


def resolve(messages: Sequence, doc_filter: dict) -> Resolution:
    """Only an implicit attribute question inherits the nearest user-named item."""
    users = [m.content.strip() for m in messages if getattr(m, "role", None) == "user"
             and isinstance(m.content, str) and m.content.strip()][-MAX_USER_MESSAGES:]
    if not users:
        return Resolution("")
    current = users[-1]
    if _TOPIC_SWITCH.search(current) or not (hybrid.attributes(current) or _ATTRIBUTE.search(current)):
        return Resolution(current)
    catalog = product_names(doc_filter)
    products, models = _entities(current, catalog)
    if products or models:
        return Resolution(current)

    for previous in reversed(users[:-1]):
        if _TOPIC_SWITCH.search(previous):
            break
        products, models = _entities(previous, catalog)
        if len(products) > 1 or len(models) > 1:
            return Resolution(current, ambiguous=True)
        if products or models:
            refs = list(products)
            if models and not models.issubset(hybrid.MODEL.findall(hybrid.normalize(" ".join(refs)))):
                refs.append(next(iter(models)))
            return Resolution(" ".join([*refs, current]))
    return Resolution(current)


def clarification_prompt(language: str) -> str:
    return (
        "上文涉及多个商品或型号。请先让顾客确认具体商品名称或型号，不要猜测参数或价格。"
        if language == "zh" else
        "Several products or models were mentioned. Ask which one the customer means before giving details."
    )
