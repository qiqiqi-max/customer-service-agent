import time
from pathlib import Path
from typing import AsyncIterable, List
from uuid import uuid4

from arkitect.types.llm.model import (
    ActionDetail,
    ArkChatCompletionChunk,
    ArkChatRequest,
    ArkChatResponse,
    BotUsage,
    ToolDetail,
)
from backend.app.agents.refund_confirmation import RefundConfirmation
from backend.business_services import get_business_service
from backend.config import language
from backend.data.product import get_products
from backend.data.refunds import RefundError
from backend.tools.tools import is_return_policy_question, support_functions_for_turn
from volcenginesdkarkruntime.types.chat.chat_completion import Choice
from volcenginesdkarkruntime.types.chat.chat_completion_chunk import Choice as ChunkChoice


MOCK_FAQ_DIR = Path(__file__).resolve().parents[1] / "data" / "mock_faq"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _last_user_text(request: ArkChatRequest) -> str:
    for message in reversed(request.messages):
        if message.role == "user" and message.content:
            return str(message.content)
    return ""


def _make_response(text: str, bot_usage: BotUsage | None = None) -> ArkChatResponse:
    return ArkChatResponse(
        id=f"mock-{uuid4().hex}",
        created=int(time.time()),
        model="mock-customer-service-agent",
        object="chat.completion",
        choices=[
            Choice(
                index=0,
                finish_reason="stop",
                message={"role": "assistant", "content": text},
            )
        ],
        bot_usage=bot_usage,
        metadata={"mock": True},
    )


async def make_mock_chat_response(request: ArkChatRequest, *, customer_portal: bool = False) -> ArkChatResponse:
    text = _last_user_text(request)
    metadata = request.metadata or {}
    account_id = metadata.get("account_id") or "100000"
    linked_order_id = metadata.get("linked_order_id") if customer_portal else None
    selected_functions = set(support_functions_for_turn(
        metadata.get("support_functions"), customer_portal=customer_portal, text=text,
    ))
    service = get_business_service()

    tool_details: List[ToolDetail] = []
    lowered = text.lower()

    policy = is_return_policy_question(text)
    if not policy and _mentions_refund(text, lowered):
        if customer_portal:
            answer = "退款需要人工客服核对，请点击「转人工」。" if language == "zh" else "Please request a human agent for your refund."
        elif "order_refund" not in selected_functions:
            answer = "请在订单详情的售后入口申请退款。" if language == "zh" else "Request a refund from order details."
        else:
            answer = await _mock_refund(service, account_id, request.messages, tool_details)
    elif customer_portal and any(word in text for word in ("投诉", "转人工", "赔偿")):
        answer = ("请点击「转人工」，由人工客服跟进您的诉求。"
                  if language == "zh" else "Please request a human agent for further assistance.")
    elif _mentions_logistics(text, lowered) and "package_track" in selected_functions:
        if linked_order_id:
            order = await service.get_order(account_id, linked_order_id)
            order_list = [order] if isinstance(order, dict) else []
        else:
            order_list = await service.get_all_orders(account_id)
        shipped = next((item for item in order_list if item.get("tracking_number")), None)
        tracking_result = (
            await service.get_tracking(account_id, tracking_number=shipped["tracking_number"])
            if shipped else {}
        )
        tool_details.append(
            ToolDetail(
                name="pack_track",
                input={"account_id": account_id, "order": shipped},
                output=tracking_result,
                created_at=_now_ms(),
                completed_at=_now_ms(),
            )
        )
        status = tracking_result.get("current_status") if isinstance(tracking_result, dict) else None
        if status:
            answer = f"物流状态：{status}" if language == "zh" else f"Tracking status: {status}"
        else:
            answer = "暂未查到配送进度。" if language == "zh" else "No tracking update is available."
    elif _mentions_order(text, lowered) and selected_functions.intersection({"order_check", "package_track"}):
        if linked_order_id:
            order = await service.get_order(account_id, linked_order_id)
            order_result = [order] if isinstance(order, dict) else []
        else:
            order_result = await service.get_all_orders(account_id)
        tool_details.append(
            ToolDetail(
                name="order_check",
                input={"account_id": account_id, **({"order_id": linked_order_id} if linked_order_id else {})},
                output=order_result,
                created_at=_now_ms(),
                completed_at=_now_ms(),
            )
        )
        if customer_portal:
            statuses = [f"{row['order_id']} · {row['status']}" for row in order_result if isinstance(row, dict)]
            answer = "\n".join(statuses) or ("暂未查到订单。" if language == "zh" else "No orders found.")
        elif language == "zh":
            answer = (
                f"共查到 {len(order_result)} 笔订单。"
                "右侧可以查看订单状态和商品信息。"
            )
        else:
            answer = (
                f"I found {len(order_result)} orders. "
                "You can review the order details on the right."
            )
    elif policy:
        answer = ""
    elif _mentions_order(text, lowered) or _mentions_logistics(text, lowered):
        answer = ("请在订单详情页查看订单状态和配送进度。"
                  if language == "zh" else "Check order details for the order and shipping status.")
    elif customer_portal:
        answer = ("请补充订单或售后问题，也可以点击「转人工」。"
                  if language == "zh" else "Tell me about the order or request a human agent.")
    else:
        catalog = get_products()
        selected_products = metadata.get("product_list")
        product_names = [name for name in (catalog if selected_products is None else selected_products)
                         if name in catalog][:3]
        product_output = [catalog[name] for name in product_names]
        tool_details.append(
            ToolDetail(
                name="retrieval",
                input=text,
                output=product_output,
                created_at=_now_ms(),
                completed_at=_now_ms(),
            )
        )
        if language == "zh":
            names = "、".join(product_names) if product_names else "当前货架商品"
            answer = f"可以先看看{names}。您打算用在什么场景，预算大约是多少？"
        else:
            names = ", ".join(product_names) if product_names else "the current shelf"
            answer = (
                f"I recommend starting with {names}. I can narrow it down by budget, "
                "use case, and style preference."
            )

    if policy:
        if "运费" in text:
            guidance = ("退货运费由谁承担取决于退货原因，请在订单详情的售后入口核对运费说明。"
                        if language == "zh" else "Check the return shipping terms for your return reason in order details.")
        elif "到账" in text:
            guidance = ("退款到账时间取决于支付渠道，请在订单详情的售后入口查看退款进度和预计到账时间。"
                        if language == "zh" else "Refund timing varies by payment method. Check the estimate in order details.")
        else:
            guidance = ("请在订单详情的售后入口查看退货条件，按页面提示选择原因并上传所需凭证。"
                        if language == "zh" else "Check the return conditions in order details and follow the instructions for supporting documents.")
        answer = "\n".join(filter(None, (guidance, answer)))

    bot_usage = BotUsage(
        action_details=[
            ActionDetail(
                name="mock_support",
                count=len(tool_details),
                tool_details=tool_details,
            )
        ]
    )
    return _make_response(answer, bot_usage)


async def stream_mock_response(
    response: ArkChatResponse,
) -> AsyncIterable[ArkChatCompletionChunk]:
    content = response.choices[0].message.content or ""
    chunk_id = response.id
    for piece in _split_for_stream(content):
        yield ArkChatCompletionChunk(
            id=chunk_id,
            created=response.created,
            model=response.model,
            object="chat.completion.chunk",
            choices=[
                ChunkChoice(
                    index=0,
                    delta={"role": "assistant", "content": piece},
                    finish_reason=None,
                )
            ],
        )
    yield ArkChatCompletionChunk(
        id=chunk_id,
        created=response.created,
        model=response.model,
        object="chat.completion.chunk",
        choices=[
            ChunkChoice(
                index=0,
                delta={"role": "assistant", "content": ""},
                finish_reason="stop",
            )
        ],
        bot_usage=response.bot_usage,
        metadata=response.metadata,
    )


def make_mock_summary_response(request: ArkChatRequest) -> ArkChatResponse:
    transcript = _merge_request_text(request)
    if language == "zh":
        text = (
            "- 主要诉求：用户正在咨询商品、订单或售后相关问题。\n"
            "- 解决方案：客服已基于当前上下文给出处理建议，质检风险 0。\n"
            "- 结果：本地 mock 模式已生成会话总结，可用于接口联调。"
        )
    else:
        text = (
            "- Main request: The customer is asking about product, order, or support issues.\n"
            "- Solution: The agent provided a context-aware response. Quality risk: 0.\n"
            "- Result: Mock mode generated a summary for integration testing."
        )
    return _make_response(text, _mock_utility_usage("summary", transcript, text))


def make_mock_next_question_response(request: ArkChatRequest) -> ArkChatResponse:
    if language == "zh":
        text = "这款商品适合哪些车型？\n现在下单多久可以发货？\n如果不合适支持退货吗？"
    else:
        text = "What occasions is this item suitable for?\nHow long does shipping take?\nCan I return it if it does not fit?"
    return _make_response(text, _mock_utility_usage("next_question", _merge_request_text(request), text))


def make_mock_quality_response(request: ArkChatRequest) -> ArkChatResponse:
    transcript = _merge_request_text(request)
    risky = any(word in transcript for word in ["绝对", "最低价", "保证", "全网"])
    if language == "zh":
        text = (
            "话术判断：存在风险\n问题定位：绝对化或承诺类表达\n改进建议：改为更克制、可验证的表述。"
            if risky
            else "话术判断：未发现明显风险\n问题定位：无\n改进建议：保持礼貌、准确和可验证表达。"
        )
    else:
        text = (
            "Script judgment: Risk found\nIssue: Absolute or guarantee-style wording\nSuggestion: Use verifiable and restrained wording."
            if risky
            else "Script judgment: No obvious risk found\nIssue: None\nSuggestion: Keep replies polite, accurate, and verifiable."
        )
    return _make_response(text, _mock_utility_usage("quality_inspection", transcript, text))


def _mock_utility_usage(name: str, input_text: str, output: str) -> BotUsage:
    return BotUsage(
        action_details=[
            ActionDetail(
                name="mock_utility",
                count=1,
                tool_details=[
                    ToolDetail(
                        name=name,
                        input=input_text,
                        output=output,
                        created_at=_now_ms(),
                        completed_at=_now_ms(),
                    )
                ],
            )
        ]
    )


def _merge_request_text(request: ArkChatRequest) -> str:
    return "\n".join(
        f"{message.role}: {message.content}"
        for message in request.messages
        if message.content
    )


def _split_for_stream(text: str) -> List[str]:
    if not text:
        return [""]
    size = max(1, len(text) // 3)
    return [text[index : index + size] for index in range(0, len(text), size)]


def _mentions_order(text: str, lowered: str) -> bool:
    return "订单" in text or "买过" in text or "order" in lowered or "purchased" in lowered


def _mentions_logistics(text: str, lowered: str) -> bool:
    return any(word in lowered for word in ("物流", "快递", "送到", "包裹", "配送", "shipping", "delivery", "track "))


def _mentions_refund(text: str, lowered: str) -> bool:
    return "退款" in text or "退货" in text or "refund" in lowered or "return" in lowered


async def _mock_refund(service, account_id: str, messages, details: List[ToolDetail]) -> str:
    # Even the mock agent uses the configured business service, which can persist requests.
    confirmation = RefundConfirmation.from_messages(account_id, messages)
    if not confirmation:
        return ("如需提交退款申请，请核对订单号后回复「确认退款 订单号」。"
                if language == "zh" else "To submit a request, reply 'confirm refund' followed by the order ID.")
    order_id = confirmation.order_id
    try:
        result = await confirmation.submit(service, account_id, order_id, "mock refund request")
    except RefundError:
        return ("未找到可申请退款的订单，请核对订单号和售后状态。" if language == "zh"
                else "No eligible order found. Check the order ID and refund status.")
    details.append(ToolDetail(name="order_refund", input={"order_id": order_id}, output=result))
    if isinstance(result, dict) and result.get("status") == "pending_approval":
        return ("退款申请待人工审核，尚未退款。" if language == "zh"
                else "The request awaits manual approval. No refund has been issued.")
    return ("请在订单详情查看退款进度。" if language == "zh" else "Check order details for the refund status.")
