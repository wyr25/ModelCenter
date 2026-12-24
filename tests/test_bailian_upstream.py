from types import SimpleNamespace

import httpx
from sqlalchemy import select

from app.gateway import upstream
from app.models import UsageLog
from app.seed import seed


def test_resolve_upstream_key_falls_back_to_settings(monkeypatch):
    monkeypatch.delenv("BAILIAN_API_KEY", raising=False)
    monkeypatch.setattr(
        upstream,
        "get_settings",
        lambda: SimpleNamespace(
            deepseek_api_key="",
            glm_api_key="",
            bailian_api_key="sk-sp-from-settings",
        ),
    )

    assert (
        upstream.resolve_upstream_key("BAILIAN_API_KEY")
        == "sk-sp-from-settings"
    )


def test_resolve_upstream_key_prefers_environment(monkeypatch):
    monkeypatch.setenv("BAILIAN_API_KEY", "sk-sp-from-env")
    assert upstream.resolve_upstream_key("BAILIAN_API_KEY") == "sk-sp-from-env"


async def test_mc_qwen4_max_routes_to_bailian_with_upstream_model_name(
    db_session, monkeypatch
):
    seed(db_session)
    captured = {}

    async def fake_send(route, payload):
        captured["channel"] = route.channel_name
        captured["model"] = payload["model"]
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "total_tokens": 12,
                },
            },
        )

    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion", fake_send
    )
    result = await upstream.forward_chat_nonstream(
        db_session,
        "mc-qwen4-max",
        {
            "model": "mc-qwen4-max",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )

    assert result.ok
    assert captured == {"channel": "bailian", "model": "qwen4-max"}
    assert result.body["model"] == "mc-qwen4-max"


def test_chat_completion_end_to_end_records_bailian_usage(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake_send(route, payload):
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-e2e",
                "object": "chat.completion",
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                    }
                ],
                "usage": {
                    "prompt_tokens": 8,
                    "completion_tokens": 3,
                    "total_tokens": 11,
                },
            },
        )

    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion", fake_send
    )
    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={
            "model": "mc-deepseek-v4.1-flash",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )

    assert r.status_code == 200
    assert r.json()["model"] == "mc-deepseek-v4.1-flash"
    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert log.channel.name == "bailian"
    assert log.upstream_model_name == "deepseek-v4.1-flash-1214"
    assert log.model.public_name == "mc-deepseek-v4.1-flash"


def test_admin_page_shows_bailian_channel(
    client, admin_logged_in, db_session
):
    seed(db_session)
    r = client.get("/admin")
    assert r.status_code == 200
    assert "bailian" in r.text
    assert "Token Plan" in r.text