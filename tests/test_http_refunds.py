import http.client
import io
import json
import urllib.error
import urllib.parse
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import backend.config as config
import backend.main as main
from backend.business_services import reset_business_service
from tests.test_dify_isolation import JsonResponse


@pytest.fixture
def http_client(monkeypatch):
    monkeypatch.setattr(config, "business_data_provider", "http")
    monkeypatch.setattr(config, "business_api_base_url", "https://business.invalid")
    monkeypatch.setattr(config, "business_api_key", "upstream-secret")
    monkeypatch.setattr("backend.app.core.auth.api_keys", ["business-key"])
    monkeypatch.setattr("backend.app.core.auth.refund_approver_keys", ["approver-key"])
    reset_business_service()
    with TestClient(main.create_server().app, raise_server_exceptions=False) as client:
        yield client
    reset_business_service()


def test_remote_refund_create_then_detail_uses_same_provider(http_client):
    import asyncio

    requests = []
    record = {"id": "remote-refund", "account_id": "customer A", "status": "pending_approval"}
    def urlopen(request, timeout):
        requests.append(request)
        return JsonResponse(record)
    with patch("urllib.request.urlopen", side_effect=urlopen):
        created = asyncio.run(main.get_business_service().refund_order("customer A", "order-a"))
        response = http_client.get(
            "/api/refunds/" + created["id"], params={"account_id": "customer A"},
            headers={"X-API-Key": "business-key"},
        )
    assert response.status_code == 200
    assert response.json() == record
    assert len(requests) == 2
    assert requests[-1].method == "GET"
    url = urllib.parse.urlsplit(requests[-1].full_url)
    assert url.path == "/refunds/remote-refund"
    assert urllib.parse.parse_qs(url.query) == {"account_id": ["customer A"]}
    assert dict(requests[-1].header_items())["Authorization"] == "Bearer upstream-secret"


@pytest.mark.parametrize("upstream_status, expected", [(404, 404), (409, 409), (401, 502), (503, 502)])
@pytest.mark.parametrize("action", ["detail", "approve", "reject", "execute"])
def test_remote_refund_errors_are_translated_without_leaking_body(http_client, upstream_status, expected, action):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, upstream_status, "upstream error", {},
            io.BytesIO(b"private payment information and upstream-secret"),
        )
    with patch("urllib.request.urlopen", side_effect=urlopen) as call:
        if action == "detail":
            response = http_client.get(
                "/api/refunds/remote-refund?account_id=customer-a",
                headers={"X-API-Key": "business-key"},
            )
        else:
            response = http_client.post(
                f"/api/refunds/remote-refund/{action}", json={"account_id": "customer-a"},
                headers={"X-API-Key": "approver-key"},
            )
    assert response.status_code == expected
    assert call.call_count == 1
    assert "private payment" not in response.text
    assert "upstream-secret" not in response.text


@pytest.mark.parametrize("failure", [TimeoutError("private-host"), urllib.error.URLError("private-host")])
def test_remote_refund_transport_failures_return_bad_gateway(http_client, failure):
    with patch("urllib.request.urlopen", side_effect=failure) as call:
        response = http_client.get(
            "/api/refunds/remote-refund?account_id=customer-a",
            headers={"X-API-Key": "business-key"},
        )
    assert response.status_code == 502
    assert call.call_count == 1
    assert "private-host" not in response.text


@pytest.mark.parametrize("action", ["detail", "execute"])
@pytest.mark.parametrize("failure", ["incomplete_body", "remote_disconnect", "connection_reset", "invalid_utf8"])
def test_remote_refund_broken_responses_return_safe_bad_gateway(http_client, action, failure):
    private_detail = "private-payment upstream-secret"
    with patch("urllib.request.urlopen") as call, patch("backend.business_services.log_event") as logged:
        body = call.return_value.__enter__.return_value
        if failure == "incomplete_body":
            body.read.side_effect = http.client.IncompleteRead(private_detail.encode(), 100)
        elif failure == "remote_disconnect":
            call.side_effect = http.client.RemoteDisconnected(private_detail)
        elif failure == "connection_reset":
            body.read.side_effect = ConnectionResetError(private_detail)
        else:
            body.read.return_value = private_detail.encode() + b"\xff"

        if action == "detail":
            response = http_client.get(
                "/api/refunds/remote-refund?account_id=customer-a",
                headers={"X-API-Key": "business-key"},
            )
        else:
            response = http_client.post(
                "/api/refunds/remote-refund/execute", json={"account_id": "customer-a"},
                headers={"X-API-Key": "approver-key"},
            )

    assert response.status_code == 502
    assert response.json()["detail"].startswith("Business API")
    assert call.call_count == 1
    assert logged.called
    for sensitive in ("private-payment", "upstream-secret"):
        assert sensitive not in response.text
        assert sensitive not in str(logged.call_args_list)


def test_remote_refund_actions_forward_actor_and_account(http_client):
    requests = []
    def urlopen(request, timeout):
        requests.append(request)
        return JsonResponse({"id": "refund-a", "status": "approved"})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        response = http_client.post(
            "/api/refunds/refund-a/approve", json={"account_id": "customer A"},
            headers={"Authorization": "Bearer approver-key"},
        )
    assert response.status_code == 200
    headers = {k.lower(): v for k, v in requests[0].header_items()}
    assert headers["x-refund-actor"] == main._key_fingerprint("approver-key")
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(requests[0].full_url).query) == {"account_id": ["customer A"]}


def test_refund_id_is_encoded_as_one_upstream_path_segment(http_client):
    import asyncio

    requests = []
    def urlopen(request, timeout):
        requests.append(request.full_url)
        return JsonResponse({"status": "approved"})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        asyncio.run(main.get_business_service().approve_refund("customer-a", "refund/a?b", "actor"))
    assert urllib.parse.urlsplit(requests[0]).path == "/refunds/refund%2Fa%3Fb/approve"
