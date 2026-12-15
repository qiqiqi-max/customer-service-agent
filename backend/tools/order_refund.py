# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# Licensed under the 【火山方舟】原型应用软件自用许可协议
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#     https://www.volcengine.com/docs/82379/1433703
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from typing import Callable

from backend.app.agents.refund_confirmation import RefundConfirmation
from backend.business_services import get_business_service
from pydantic import Field


def get_order_refund_fn(account_id: str, confirmation: RefundConfirmation | None = None) -> Callable:
    async def order_refund(
        order_id: str = Field(
            description="Order ID, must be provided by user", default=""
        ),
        reason: str = Field(
            description="Refund reason, summarized from context", default=""
        ),
    ):
        """
        Submit a confirmed refund request for manual review. This does not issue a refund.
        """
        if confirmation is None:
            return {"error": "Refund confirmation required"}
        return await confirmation.submit(
            get_business_service(), account_id, order_id, reason if isinstance(reason, str) else "",
        )

    return order_refund
