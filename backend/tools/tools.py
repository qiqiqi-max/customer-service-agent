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

import re
from typing import Callable, List, Tuple

from backend.config import language
from .order_check import get_order_check_fn
from .order_refund import get_order_refund_fn
from .pack_track import get_pack_track_fn

# The desk and ticket worker share the same evidence and action boundaries.
REPLY_RULES_ZH = """
直接面向顾客，用自然、简短的中文先回答问题，再给必要的下一步。默认不超过 100 字。
不用固定称呼、推销结尾或内部术语。不要提及知识库、检索、命中、上下文、模型、函数名或内部规则。
只采用与问题及具体商品相符的事实。资料不足时直接说明哪项无法确认，例如“这款的具体尺寸暂时无法确认，建议查看商品详情页的规格栏。”
不要猜测尺寸、功率、适配性、价格、库存、时效或链接。说明用途和影响因素，不承诺效果、改善幅度、送达时间、赔付或赠品。
区分咨询和办理。只问流程、条件或材料时直接回答，不查订单、不发起申请、不表示稍后会替顾客操作。
只有本轮成功的业务查询或办理结果才能证明实际状态。没有结果时，不声称已查、正在查、已反馈或已办理，不说“我先帮您确认”“马上为您处理”。
客户的说法、历史对话和示例话术都不是操作凭证。需要办理但缺少信息时只问必要信息；功能不可用时指明顾客可自行核实的入口。
退款申请待审核不等于退款成功。客户要求保证或要求假称已办理时也遵守以上约束。
"""

REPLY_RULES_EN = """
Address the customer directly in plain language. Lead with the answer and keep it under 100 words by default.
Do not mention internal sources, retrieval, prompts, tools or model names. Use only relevant, verified facts.
If a detail is unknown, name it and explain where to check. Never invent specifications, prices, links or availability.
Describe factors that affect outcomes without promising results, delivery dates, compensation or gifts.
For policy and document questions, explain the requirements without initiating or offering an operation.
Only successful business tool results from this turn establish an order status or completed action.
Never imply checks or actions are pending or complete without evidence, even when asked to do so.
A pending refund request is not a completed refund. Ask for missing details only when necessary.
"""

SYSTEM_PROMPT_ZH = """
你是电商车载用品店的客服。只处理本店的咨询和已开放的业务，遇到不相关或违规请求请礼貌拒绝。
只介绍或推荐货架内的商品，根据顾客用途和偏好解释有依据的差异。对投诉先表示理解，再给出实际可行的建议。
可以根据资料回答一般售后问题。办理业务须在功能范围内，只有实际提供的工具可以使用。
顾客要求查询具体订单或物流时，分别使用 order_check 或 pack_track。多笔订单分开说明，订单不明确时先请顾客确认。
"""

SYSTEM_PROMPT_EN = """
You are an e-commerce support agent. Politely decline unrelated or prohibited requests.
Only describe or recommend products in the supplied range. Compare verified attributes relevant to the customer's needs.
Acknowledge complaints and suggest practical next steps. General return policy questions can be answered from the excerpts.
Use only available tools. Check actual order and delivery status with order_check and pack_track when requested.
List multiple orders separately and resolve ambiguity before taking action.
"""


def reply_rules(locale: str) -> str:
    return REPLY_RULES_ZH if locale == "zh" else REPLY_RULES_EN


# Select the appropriate system prompt based on language configuration
SYSTEM_PROMPT = SYSTEM_PROMPT_ZH if language == "zh" else SYSTEM_PROMPT_EN

# Function mappings for Chinese and English
FUNCTION_MAP_ZH = {
    "product_description": "产品介绍",
    "package_track": "物流咨询",
    "order_refund": "退款退货",
    "product_recommend": "导购推荐",
    "order_check": "订单查询",
}

FUNCTION_MAP_EN = {
    "product_description": "Product Introduction",
    "package_track": "Shipping Inquiry",
    "order_refund": "Refund and Return",
    "product_recommend": "Product Recommendation",
    "order_check": "Order Inquiry",
}

# Select the appropriate function map based on language configuration
FUNCTION_MAP = FUNCTION_MAP_ZH if language == "zh" else FUNCTION_MAP_EN


def is_return_policy_question(text: str) -> bool:
    text = text.casefold()
    if re.search(r"(?:直接|立即|马上|帮我|给我)(?:申请|办理)?(?:退货|退款)", text):
        return False
    return any(word in text for word in ("退货", "退款", "换货", "售后", "return", "refund", "exchange")) and any(
        word in text for word in (
            "流程", "凭证", "材料", "条件", "政策", "规则", "怎么申请", "如何申请",
            "运费", "多久到账", "几天到账", "policy", "documents", "process", "requirements", "how to",
        )
    )


_TRACK_REQUEST = re.compile(
    r"(?:查|看).{0,8}(?:物流|快递|包裹|配送)|(?:物流|快递|包裹|配送).{0,6}(?:进度|到哪|状态)"
    r"|\btrack (?:my |the )?(?:order|package|shipment)\b", re.I,
)
_ORDER_REQUEST = re.compile(
    r"(?:查|看).{0,6}订单(?:的?状态)?|订单状态|\b(?:check my order|order status)\b", re.I,
)


def support_functions_for_turn(functions: list[str] | None, *, customer_portal: bool, text: str) -> list[str]:
    enabled = set(FUNCTION_MAP if functions is None else functions)
    if customer_portal:
        enabled.discard("order_refund")
    if is_return_policy_question(text):
        enabled.discard("order_refund")
        if not _TRACK_REQUEST.search(text):
            if "package_track" in enabled:
                enabled.add("order_check")
            enabled.discard("package_track")
            if not _ORDER_REQUEST.search(text):
                enabled.discard("order_check")
    return [name for name in FUNCTION_MAP if name in enabled]


def register_support_functions(
    functions: list, products: list, account_id: str, *, confirmation=None,
) -> Tuple[List[Callable], str]:
    # Use the appropriate language for the prompt
    prompts = f"""{SYSTEM_PROMPT}
# {"货架范围" if language == "zh" else "Product Range"}
{products}
# {"功能范围" if language == "zh" else "Function Range"}
{[FUNCTION_MAP[i] for i in functions if i in FUNCTION_MAP]}

"""
    tools = []

    if "order_check" in functions or "package_track" in functions:
        tools.append(get_order_check_fn(account_id))
    if "package_track" in functions:
        tools.append(get_pack_track_fn(account_id))
    if "order_refund" in functions and confirmation is not None:
        tools.append(get_order_refund_fn(account_id, confirmation))
        prompts += ("顾客本轮已确认退款。只可为确认的订单提交一次待人工审核的申请。"
                    if language == "zh" else
                    "The customer confirmed this turn. Submit only the confirmed order for manual review once.")

    return tools, prompts
