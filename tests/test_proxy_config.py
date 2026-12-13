import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from volcenginesdkarkruntime import AsyncArk

import backend.main as main


@pytest.fixture
def local_model_api():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            payload = json.dumps({
                'id': 'proxy-regression',
                'object': 'chat.completion',
                'created': 1,
                'model': 'local-model',
                'choices': [{'index': 0, 'finish_reason': 'stop',
                             'message': {'role': 'assistant', 'content': 'Local model reply'}}],
            }).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/api/v3', received
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize('variable', ['NO_PROXY', 'no_proxy'])
def test_server_startup_allows_sdk_request_with_bracketed_ipv6_exclusion(
    monkeypatch, local_model_api, variable,
):
    # An unreachable proxy makes preserving the localhost exclusion observable.
    for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY',
                 'http_proxy', 'https_proxy', 'all_proxy', 'NO_PROXY', 'no_proxy'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv(variable, 'localhost,127.0.0.1,::1,[::1]')

    main.create_server()
    base_url, received = local_model_api

    async def request():
        async with AsyncArk(api_key='local-test-key', base_url=base_url,
                            max_retries=0, timeout=3) as client:
            return await client.chat.completions.create(
                model='local-model', messages=[{'role': 'user', 'content': 'hello'}],
            )

    response = asyncio.run(request())

    assert response.choices[0].message.content == 'Local model reply'
    assert received[0]['messages'] == [{'role': 'user', 'content': 'hello'}]
    assert os.environ['HTTP_PROXY'] == 'http://127.0.0.1:1'
    assert os.environ['HTTPS_PROXY'] == 'http://127.0.0.1:1'
