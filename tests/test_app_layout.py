"""The launcher remains importable without owning domain implementations."""

import backend.main as main


def test_domain_entry_points_and_routes():
    assert main.api_save_faq.__module__ == "backend.app.api.faq"
    assert main.api_quality_check.__module__ == "backend.app.api.quality"
    assert main.api_chat.__module__ == "backend.app.api.chat"
    assert main.BusinessChatRequest.__module__ == "backend.app.schemas.requests"
    assert main.generate_ticket_reply.__module__ == "backend.app.agents.support"
    paths = main.create_server().app.openapi()["paths"]
    for path in ("/api/chat", "/api/refunds/{refund_id}/execute", "/api/customer/tickets",
                 "/api/quality-check", "/api/llm/test", "/api/faqs", "/api/v3/bots/chat/completions"):
        assert "post" in paths[path]
