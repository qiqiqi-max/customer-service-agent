"""Allowlisted projection of the retrieval and tool records stored with one answer."""

import re

from backend.app.knowledge.dify_rank import evidence_text
from backend.faq_privacy import redact_faq_text

_TOOLS = {"order_check": "订单查询", "pack_track": "物流查询", "package_track": "物流查询",
          "order_refund": "退款申请"}
_PRIVATE = re.compile(r"(?:验证码|密码|银行卡号|api[_ -]?key|token|password|bearer)[:：=\s]+[^\s，。；,;]+", re.I)


def _records(value):
    if isinstance(value, list):
        return (entry for entry in value if isinstance(entry, dict))
    return ()


def _tool_state(output):
    if output is None:
        return "unknown"
    if isinstance(output, dict) and ("error" in output or "error_type" in output
                                     or output.get("status") in ("failed", "cancelled", "error")):
        return "failed"
    if isinstance(output, (dict, list, str)):
        return "result" if output else "empty"
    return "unknown"


def evidence(metadata, ticket):
    usage = metadata.get("bot_usage") if isinstance(metadata, dict) else None
    actions = usage.get("action_details") if isinstance(usage, dict) else None
    sources, tools = [], []
    retrieval = "unknown"

    def clean(value, size):
        if not isinstance(value, str):
            return ""
        text = _PRIVATE.sub("[已脱敏]", redact_faq_text(value))
        for key in ("account_id", "order_id", "id", "assignee_id"):
            if ticket.get(key):
                text = text.replace(ticket[key], "[已脱敏]")
        return text[:size]

    for action in _records(actions):
        for detail in _records(action.get("tool_details")):
            name, output = detail.get("name"), detail.get("output")
            if not isinstance(name, str):
                continue
            if name in _TOOLS and len(tools) < 12:
                tools.append({"name": _TOOLS[name], "state": _tool_state(output)})
            elif name == "context_clarification":
                retrieval = "clarify"
            elif name in ("mysql_retrieval", "dify_retrieval") and isinstance(output, list):
                if not output and retrieval == "unknown":
                    retrieval = "empty"
                for record in _records(output):
                    if len(sources) >= 5:
                        break
                    if record.get("account_id") not in (None, ticket.get("account_id")):
                        continue
                    if name == "mysql_retrieval":
                        title = clean(record.get("question"), 100) or "本地 FAQ"
                        excerpt = clean(record.get("answer"), 300)
                        kind = "faq"
                    else:
                        content = record.get("content")
                        if not isinstance(content, str):
                            continue
                        title = clean(record.get("document_name"), 100) or "Dify 知识库"
                        excerpt = clean(evidence_text(content), 300)
                        kind = "dify"
                    if excerpt:
                        sources.append({"kind": kind, "title": title, "excerpt": excerpt})
    return {"sources": sources, "tools": tools, "retrieval": "hit" if sources else retrieval}
