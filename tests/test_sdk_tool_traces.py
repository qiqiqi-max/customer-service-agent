import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import insert, select
from volcenginesdkarkruntime import AsyncArk

import backend.config as config
import backend.main as main
from arkitect.core.client import get_client_pool
from arkitect.types.llm.model import ArkChatRequest, ArkMessage
from backend.business_services import reset_business_service
from backend.database import get_engine, init_db, orders, refund_requests, tracking_events


@pytest.fixture
def sdk_orders(monkeypatch):
    monkeypatch.setattr('backend.app.agents.support.mock_mode', False)
    monkeypatch.setattr(config, 'mock_mode', False)
    monkeypatch.setattr(config, 'llm_provider', 'volcengine')
    monkeypatch.setattr(config, 'knowledge_provider', 'mysql')
    monkeypatch.setattr(config, 'business_data_provider', 'mysql')
    reset_business_service()
    init_db()
    account = 'sdk_trace_' + uuid4().hex
    shipped, pending, tracking = account + '_shipped', account + '_pending', account + '_tracking'
    with get_engine().begin() as conn:
        conn.execute(insert(orders), [
            {'order_id': shipped, 'account_id': account, 'status': '已发货',
             'product_name': 'SDK测试商品', 'tracking_number': tracking,
             'created_at': 1700000000, 'updated_at': 1700000000},
            {'order_id': pending, 'account_id': account, 'status': '未发货',
             'product_name': 'SDK测试商品', 'tracking_number': None,
             'created_at': 1700000000, 'updated_at': 1700000000},
        ])
        conn.execute(insert(tracking_events), {
            'tracking_number': tracking, 'event_time': 1700000000,
            'status': '运输中', 'location': 'SDK测试中心',
            'description': 'SDK回归测试物流', 'created_at': 1700000000,
        })
    return {'account': account, 'shipped': shipped, 'pending': pending, 'tracking': tracking}


def upstream_response(request, tool_name, arguments, *, fail_after_tool=False):
    body = json.loads(request.content)
    tool_completed = any(message['role'] == 'tool' for message in body['messages'])
    if tool_completed and fail_after_tool:
        return httpx.Response(503, json={'error': {'message': 'test upstream unavailable'}})
    message = {'role': 'assistant', 'content': '工具执行完成' if tool_completed else ''}
    if not tool_completed:
        message['tool_calls'] = [{
            'id': 'sdk-call', 'type': 'function',
            'function': {'name': tool_name, 'arguments': json.dumps(arguments)},
        }]
    finish = 'stop' if tool_completed else 'tool_calls'
    if body.get('stream'):
        delta = message
        if not tool_completed:
            delta['tool_calls'][0]['index'] = 0
        event = {'id': 'sdk-response', 'created': 1, 'model': 'local-sdk-model',
                 'object': 'chat.completion.chunk',
                 'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream'},
                              content=('data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n').encode())
    return httpx.Response(200, json={
        'id': 'sdk-response', 'created': 1, 'model': 'local-sdk-model',
        'object': 'chat.completion',
        'choices': [{'index': 0, 'message': message, 'finish_reason': finish}],
    })


def tool_details(bot_usage, tool_name):
    return [detail for action in (bot_usage or {}).get('action_details') or []
            for detail in action.get('tool_details') or [] if detail['name'] == tool_name]


@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('tool_name', ['order_check', 'pack_track', 'order_refund'])
def test_default_sdk_returns_and_persists_actual_business_tool_results(
    monkeypatch, sdk_orders, tool_name, streaming,
):
    fixture = sdk_orders
    message = f"确认退款 {fixture['pending']}" if tool_name == 'order_refund' else '测试业务工具'
    arguments = {
        'order_check': {'order_id': fixture['shipped'], 'product': ''},
        'pack_track': {'order_id': fixture['shipped'], 'tracking_number': ''},
        'order_refund': {'order_id': fixture['pending'], 'reason': 'SDK退款测试'},
    }[tool_name]
    functions = {'order_check': ['order_check'], 'pack_track': ['package_track'],
                 'order_refund': ['order_check', 'order_refund']}[tool_name]

    async def scenario():
        transport = httpx.MockTransport(lambda request: upstream_response(request, tool_name, arguments))
        async with AsyncArk(api_key='local-sdk-key', max_retries=0,
                            http_client=httpx.AsyncClient(transport=transport, trust_env=False)) as client:
            monkeypatch.setattr(get_client_pool(), 'clients', {'ark': client})
            if streaming:
                request = ArkChatRequest(stream=True, model='test',
                    messages=[ArkMessage(role='user', content=message)],
                    metadata={'account_id': fixture['account'], 'support_functions': functions,
                              'product_list': ['SDK测试商品']})
                chunks = [chunk async for chunk in main.custom_support_chat.__wrapped__(request)]
                usage = chunks[-1].bot_usage.model_dump(mode='json')
                conversation_id = chunks[-1].metadata['conversation_id']
            else:
                response = await main.api_chat(main.BusinessChatRequest(
                    message=message, account_id=fixture['account'],
                    support_functions=functions, product_list=['SDK测试商品']))
                usage, conversation_id = response['bot_usage'], response['conversation_id']

            # The refund operation must have really run, regardless of tracing.
            if tool_name == 'order_refund':
                with get_engine().connect() as conn:
                    assert conn.execute(select(refund_requests.c.status).where(
                        refund_requests.c.account_id == fixture['account'])).scalar_one() == 'pending_approval'

            recorded = tool_details(usage, tool_name)
            assert len(recorded) == 1, f'Missing or duplicate {tool_name} result in response: {usage}'
            assert recorded[0]['input'] == arguments
            output = recorded[0]['output']
            assert isinstance(output, dict)
            if tool_name == 'order_check':
                assert output['order_id'] == fixture['shipped'] and output['status'] == '已发货'
            elif tool_name == 'pack_track':
                assert output['tracking_number'] == fixture['tracking']
                assert output['events'][0]['location'] == 'SDK测试中心'
            else:
                assert output['order_id'] == fixture['pending'] and output['status'] == 'pending_approval'

            history = await main.conversation_tool_calls(conversation_id, fixture['account'])
            rows = [row for row in history['tool_calls'] if row['tool_name'] == tool_name]
            assert len(rows) == 1
            assert rows[0]['input_json'] == arguments and rows[0]['output_json'] == output
            conversation = await main.conversation_detail(conversation_id, fixture['account'])
            assistant = next(message for message in conversation['messages'] if message['role'] == 'assistant')
            assert tool_details(assistant['metadata']['bot_usage'], tool_name)[0]['output'] == output

    asyncio.run(scenario())


def test_completed_sdk_tool_trace_survives_upstream_failure(monkeypatch, sdk_orders):
    fixture = sdk_orders
    arguments = {'order_id': fixture['shipped'], 'product': ''}

    async def scenario():
        transport = httpx.MockTransport(lambda request: upstream_response(
            request, 'order_check', arguments, fail_after_tool=True))
        async with AsyncArk(api_key='local-sdk-key', max_retries=0,
                            http_client=httpx.AsyncClient(transport=transport, trust_env=False)) as client:
            monkeypatch.setattr(get_client_pool(), 'clients', {'ark': client})
            with pytest.raises(Exception):
                await main.api_chat(main.BusinessChatRequest(
                    message='测试模型失败后的轨迹', account_id=fixture['account'],
                    support_functions=['order_check'], product_list=['SDK测试商品']))
            listed = await main.conversations(account_id=fixture['account'])
            conversation_id = listed['conversations'][0]['id']
            history = await main.conversation_tool_calls(conversation_id, fixture['account'])
            recorded = [row for row in history['tool_calls'] if row['tool_name'] == 'order_check']
            assert len(recorded) == 1
            assert recorded[0]['output_json']['order_id'] == fixture['shipped']

    asyncio.run(scenario())


def test_sdk_tool_trace_survives_stream_disconnect(monkeypatch, sdk_orders):
    fixture = sdk_orders
    arguments = {'order_id': fixture['shipped'], 'product': ''}

    async def scenario():
        transport = httpx.MockTransport(lambda request: upstream_response(request, 'order_check', arguments))
        async with AsyncArk(api_key='local-sdk-key', max_retries=0,
                            http_client=httpx.AsyncClient(transport=transport, trust_env=False)) as client:
            monkeypatch.setattr(get_client_pool(), 'clients', {'ark': client})
            request = ArkChatRequest(stream=True, model='test',
                messages=[ArkMessage(role='user', content='测试断连后的轨迹')],
                metadata={'account_id': fixture['account'], 'support_functions': ['order_check'],
                          'product_list': ['SDK测试商品']})
            stream = main.custom_support_chat.__wrapped__(request)
            first = await stream.__anext__()
            await stream.aclose()
            history = await main.conversation_tool_calls(first.metadata['conversation_id'], fixture['account'])
            recorded = [row for row in history['tool_calls'] if row['tool_name'] == 'order_check']
            assert len(recorded) == 1
            assert recorded[0]['output_json']['order_id'] == fixture['shipped']

    asyncio.run(scenario())


def test_failed_sdk_tool_attempt_is_persisted(monkeypatch, sdk_orders):
    fixture = sdk_orders
    arguments = {'order_id': 'missing-order', 'reason': '失败轨迹测试'}

    async def scenario():
        transport = httpx.MockTransport(lambda request: upstream_response(request, 'order_refund', arguments))
        async with AsyncArk(api_key='local-sdk-key', max_retries=0,
                            http_client=httpx.AsyncClient(transport=transport, trust_env=False)) as client:
            monkeypatch.setattr(get_client_pool(), 'clients', {'ark': client})
            with pytest.raises(Exception):
                await main.api_chat(main.BusinessChatRequest(
                    message='确认退款 missing-order', account_id=fixture['account'],
                    support_functions=['order_refund'], product_list=['SDK测试商品']))
            listed = await main.conversations(account_id=fixture['account'])
            history = await main.conversation_tool_calls(listed['conversations'][0]['id'], fixture['account'])
            recorded = [row for row in history['tool_calls'] if row['tool_name'] == 'order_refund']
            assert len(recorded) == 1
            assert recorded[0]['input_json'] == arguments
            assert recorded[0]['output_json']['status'] == 'failed'
            assert recorded[0]['output_json']['error_type'] == 'RefundError'

    asyncio.run(scenario())
