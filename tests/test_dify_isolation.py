import io
import json
import urllib.error
from unittest.mock import patch

import pandas as pd
import pytest
from arkitect.types.llm.model import ArkMessage

import backend.config as config
from backend.data import rag


class JsonResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode()


@pytest.fixture(autouse=True)
def dify_settings(monkeypatch):
    for name, value in {
        "mock_mode": False,
        "knowledge_provider": "dify",
        "dify_api_key": "test-key",
        "dify_base_url": "https://dify.invalid/v1",
        "dify_dataset_id": "",
        "dify_faq_dataset_id": "faq-ds",
    }.items():
        monkeypatch.setattr(config, name, value)


def record(name, metadata=None):
    return {"score": 0.9, "segment": {
        "id": name, "content": name,
        "document": {"id": name, "name": name, "doc_metadata": metadata},
    }}


def retrieve(account="account_a"):
    return rag.retrieval_knowledge(
        [ArkMessage(role="user", content="shipping")],
        {"conds": [{"field": "account_id", "conds": [account]}]},
    )


def test_faq_filter_excludes_foreign_and_unowned_documents():
    records = [
        record("own", {"account_id": "account_a"}),
        record("foreign", {"account_id": "account_b"}),
        record("missing"),
        record("public", {"visibility": "public"}),
        record("foreign_public", {"account_id": "account_b", "visibility": "public"}),
        record("faq_account_a_spoofed_name"),
    ]
    requests = []
    def urlopen(request, timeout):
        requests.append(json.loads(request.data))
        return JsonResponse({"records": records})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        prompt, action = retrieve()
    assert {row["content"] for row in action.tool_details[0].output} == {"own", "public"}
    assert "foreign" not in prompt
    assert "missing" not in prompt
    filtering = requests[0]["retrieval_model"]["metadata_filtering_conditions"]
    assert filtering["logical_operator"] == "or"
    assert {row["name"]: row["value"] for row in filtering["conditions"]} == {
        "account_id": "account_a", "visibility": "public",
    }


def test_list_metadata_is_supported_and_conflicting_metadata_is_rejected():
    records = [
        record("own_list", [{"name": "account_id", "value": "account_a"}]),
        record("conflict", [
            {"name": "account_id", "value": "account_b"},
            {"name": "account_id", "value": "account_a"},
        ]),
        record("invalid", "account_a"),
    ]
    with patch("urllib.request.urlopen", return_value=JsonResponse({"records": records})):
        _, action = retrieve()
    assert [row["content"] for row in action.tool_details[0].output] == ["own_list"]


def test_same_dataset_is_retrieved_once_with_strict_faq_policy(monkeypatch):
    monkeypatch.setattr(config, "dify_dataset_id", "faq-ds")
    with patch("urllib.request.urlopen", return_value=JsonResponse({"records": [record("unowned")]})) as call:
        _, action = retrieve()
    assert call.call_count == 1
    assert action.tool_details[0].output == []


def test_separate_product_dataset_keeps_public_catalog_but_excludes_foreign_owner(monkeypatch):
    monkeypatch.setattr(config, "dify_dataset_id", "products-ds")
    def urlopen(request, timeout):
        rows = [record("catalog"), record("foreign", {"account_id": "account_b"})]
        return JsonResponse({"records": rows if "/products-ds/" in request.full_url else []})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        _, action = retrieve()
    assert [row["content"] for row in action.tool_details[0].output] == ["catalog"]


@pytest.mark.parametrize("account", ["", "   "])
def test_missing_account_cannot_retrieve_private_faqs(account):
    with patch("urllib.request.urlopen", return_value=JsonResponse({"records": []})) as call:
        _, action = retrieve(account)
    call.assert_not_called()
    assert action.tool_details[0].output == []


def metadata_fields():
    return {"doc_metadata": [
        {"id": "owner-field", "name": "account_id", "type": "string"},
        {"id": "visibility-field", "name": "visibility", "type": "string"},
    ]}


def test_save_faq_assigns_trusted_account_metadata():
    requests = []
    def urlopen(request, timeout):
        body = json.loads(request.data) if request.data else None
        requests.append((request.method, request.full_url, body))
        if request.method == "GET":
            return JsonResponse(metadata_fields())
        if request.full_url.endswith("create_by_text"):
            return JsonResponse({"document": {"id": "saved-doc"}})
        return JsonResponse({"result": "success"})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        rag.save_faq(pd.DataFrame([{"question": "q", "answer": "a", "score": 5}]), "account_a")
    assignments = [body for method, url, body in requests if url.endswith("/documents/metadata")]
    assert len(assignments) == 1
    operation = assignments[0]["operation_data"][0]
    assert operation["document_id"] == "saved-doc"
    assert {item["name"]: item["value"] for item in operation["metadata_list"]} == {
        "account_id": "account_a", "visibility": "private",
    }


def test_metadata_assignment_failure_does_not_report_faq_save_success():
    def urlopen(request, timeout):
        if request.method == "GET":
            return JsonResponse(metadata_fields())
        if request.full_url.endswith("create_by_text"):
            return JsonResponse({"document": {"id": "saved-doc"}})
        raise urllib.error.HTTPError(request.full_url, 503, "unavailable", {}, io.BytesIO(b""))
    with patch("urllib.request.urlopen", side_effect=urlopen), \
            patch("backend.data.rag._save_mysql_faq") as local_save:
        with pytest.raises(urllib.error.HTTPError):
            rag.save_faq(pd.DataFrame([{"question": "q", "answer": "a", "score": 5}]), "account_a")
    local_save.assert_not_called()


def test_first_save_creates_metadata_fields_before_the_document():
    fields = []
    paths = []
    def urlopen(request, timeout):
        paths.append(request.full_url)
        if request.method == "GET":
            return JsonResponse({"doc_metadata": fields[:]})
        body = json.loads(request.data)
        if request.full_url.endswith("/metadata") and "operation_data" not in body:
            field = {"id": body["name"] + "-id", **body}
            fields.append(field)
            return JsonResponse(field)
        if request.full_url.endswith("create_by_text"):
            assert {field["name"] for field in fields} == {"account_id", "visibility"}
            return JsonResponse({"document": {"id": "new-doc"}})
        return JsonResponse({"result": "success"})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        rag.save_faq(pd.DataFrame([{"question": "q", "answer": "a", "score": 5}]), "account_a")
    assert paths[-1].endswith("/documents/metadata")


def test_save_rejects_missing_document_id():
    def urlopen(request, timeout):
        return JsonResponse(metadata_fields() if request.method == "GET" else {})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        with pytest.raises(ValueError, match="document ID"):
            rag.save_faq(pd.DataFrame([{"question": "q", "answer": "a", "score": 5}]), "account_a")


def test_concurrent_metadata_field_creation_reuses_the_winner():
    created = False
    def urlopen(request, timeout):
        nonlocal created
        if request.method == "GET":
            return JsonResponse(metadata_fields() if created else {"doc_metadata": []})
        if request.full_url.endswith("/metadata") and not request.full_url.endswith("/documents/metadata"):
            created = True
            raise urllib.error.HTTPError(request.full_url, 409, "already exists", {}, io.BytesIO(b""))
        if request.full_url.endswith("create_by_text"):
            return JsonResponse({"document": {"id": "saved-doc"}})
        return JsonResponse({"result": "success"})
    with patch("urllib.request.urlopen", side_effect=urlopen):
        rag.save_faq(pd.DataFrame([{"question": "q", "answer": "a", "score": 5}]), "account_a")
    assert created


def test_explicit_invalid_owner_cannot_be_treated_as_public(monkeypatch):
    monkeypatch.setattr(config, "dify_dataset_id", "products-ds")
    rows = [record("invalid_owner", {"account_id": None, "visibility": "public"})]
    with patch("urllib.request.urlopen", return_value=JsonResponse({"records": rows})):
        _, action = retrieve()
    assert action.tool_details[0].output == []


def test_mysql_retrieval_with_missing_scope_is_empty(monkeypatch):
    monkeypatch.setattr(config, "knowledge_provider", "mysql")
    prompt, action = rag.retrieval_knowledge([ArkMessage(role="user", content="")], {})
    assert action.tool_details[0].output == []
