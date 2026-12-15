"""Single-turn refund confirmation agent."""

from __future__ import annotations

import re

from backend.data.refunds import RefundError

_CONFIRMATION_PATTERN = re.compile(
    r"(?:确认退款|confirm refund)\s+([\w.-]+)",
    re.IGNORECASE,
)


class RefundConfirmation:
    """Confirms a refund for one order within a single conversation turn."""

    def __init__(self, account_id: str, order_id: str) -> None:
        self.account_id = account_id
        self.order_id = order_id
        self._consumed = False

    @classmethod
    def from_messages(cls, account_id: str, messages):
        """Build a confirmation from the last message, if it confirms a refund."""
        if not messages:
            return None

        last = messages[-1]
        if isinstance(last, dict):
            role = last.get("role")
            content = last.get("content")
        else:
            role = getattr(last, "role", None)
            content = getattr(last, "content", None)

        if role != "user" or not isinstance(content, str):
            return None

        match = _CONFIRMATION_PATTERN.fullmatch(content.strip())
        if match is None:
            return None

        return cls(account_id, match.group(1))

    async def submit(self, service, account_id: str, order_id: str, reason: str):
        """Verify the order and submit the refund exactly once."""
        if self._consumed:
            return {"error": "Refund confirmation required"}
        if account_id != self.account_id or order_id != self.order_id:
            return {"error": "Refund confirmation required"}

        # Mark consumed before the first await so concurrent callers in the
        # same event loop cannot submit twice.
        self._consumed = True

        order = await service.get_order(account_id, order_id)
        if not isinstance(order, dict):
            raise RefundError("Order not found")
        if order.get("order_id") != order_id:
            raise RefundError("Order not found")
        if "account_id" in order and order["account_id"] != account_id:
            raise RefundError("Order not found")

        return await service.refund_order(account_id, order_id, reason)
