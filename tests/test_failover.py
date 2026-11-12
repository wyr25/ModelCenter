import httpx
from sqlalchemy import select

from app.gateway.upstream import select_routes
from app.models import UpstreamChannel, UsageLog
from app.rate_limit import limiter
from app.seed import seed


def _ok_body():
    return {
        "id": "chatcmpl-2",
        "object": "chat.completion",
        "model": "glm-4-flash",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "fallback"}}
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }


def test_failover_to_second_route(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    calls = []

    async def fake(route, payload):
        calls.append(route.channel_name)
        if route.channel_name == "deepseek":
            return httpx.Response(
                429, json={"error": {"message": "rate limited"}}
            )
        return httpx.Response(200, json=_ok_body())

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200
    assert calls == ["deepseek", "glm"]
    assert r.json()["choices"][0]["message"]["content"] == "fallback"

    log = db_session.scalar(select(UsageLog))
    assert log.channel_id is not None
    channel = db_session.get(UpstreamChannel, log.channel_id)
    assert channel.name == "glm"


def test_timeout_fails_over_to_second_route(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake(route, payload):
        if route.channel_name == "deepseek":
            raise httpx.TimeoutException("timeout")
        return httpx.Response(200, json=_ok_body())

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200


def test_all_routes_fail_returns_502(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake(route, payload):
        return httpx.Response(500, json={"error": {"message": "boom"}})

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "upstream_unavailable"


def test_channel_rpm_limit_skips_channel(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    deepseek = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    deepseek.rpm_limit = 0
    db_session.commit()

    calls = []

    async def fake(route, payload):
        calls.append(route.channel_name)
        return httpx.Response(200, json=_ok_body())

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200
    assert calls == ["glm"]

    glm = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "glm")
    )
    result = limiter.check(f"channel_tpm:{glm.id}", glm.tpm_limit, 60)
    assert result.remaining == glm.tpm_limit - 5


def test_three_failures_disable_channel(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake(route, payload):
        if route.channel_name == "deepseek":
            return httpx.Response(503, json={"error": {"message": "down"}})
        return httpx.Response(200, json=_ok_body())

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    for _ in range(3):
        r = client.post(
            "/v1/chat/completions",
            headers=api_key_headers,
            json={"model": "mc-fast", "messages": []},
        )
        assert r.status_code == 200

    deepseek = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    db_session.refresh(deepseek)
    assert deepseek.failure_count >= 3
    assert deepseek.disabled_until is not None
    assert [r.channel_name for r in select_routes(db_session, "mc-fast")] == [
        "glm"
    ]
