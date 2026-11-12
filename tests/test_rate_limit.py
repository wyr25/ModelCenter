import httpx
from sqlalchemy import select

from app.models import ApiKey
from app.rate_limit import FixedWindowLimiter
from app.seed import seed


def test_allows_up_to_limit_then_429():
    now = [0.0]
    limiter = FixedWindowLimiter(now_fn=lambda: now[0])

    for _ in range(2):
        assert limiter.check("k", 2, 60).allowed
        limiter.consume("k", 1, 2, 60)

    assert not limiter.check("k", 2, 60).allowed
    assert not limiter.consume("k", 1, 2, 60).allowed

    now[0] = 61.0
    assert limiter.check("k", 2, 60).allowed


def test_keys_are_isolated():
    limiter = FixedWindowLimiter(now_fn=lambda: 0.0)

    assert limiter.consume("a", 1, 1, 60).allowed
    assert not limiter.consume("a", 1, 1, 60).allowed
    assert limiter.consume("b", 1, 1, 60).allowed


def test_consume_reports_remaining():
    limiter = FixedWindowLimiter(now_fn=lambda: 0.0)

    result = limiter.consume("k", 1, 3, 60)
    assert result.allowed
    assert result.remaining == 2


def test_rate_limited_response_has_retry_after(
    client, api_key_headers, user_project, db_session, monkeypatch
):
    seed(db_session)
    key = db_session.scalar(
        select(ApiKey).where(ApiKey.project_id == user_project.id)
    )
    key.rpm_limit = 1
    db_session.commit()

    async def fake(route, payload):
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "model": "deepseek-chat",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "hi"},
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    first = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert first.status_code == 200

    second = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) >= 1
    assert second.json()["error"]["code"] == "rate_limit_exceeded"
