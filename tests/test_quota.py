import httpx
from sqlalchemy import select

from app.models import ApiKey, Model, UsageLog
from app.rate_limit import limiter
from app.seed import seed


def _ok_body(input_tokens=3, output_tokens=2):
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": "deepseek-chat",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "hi"}}
        ],
        "usage": {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
        },
    }


def test_quota_exceeded_returns_402(
    client, api_key_headers, user_project, db_session
):
    seed(db_session)
    user_project.credit_limit_micros = 0
    db_session.commit()

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 402
    assert r.json()["error"]["code"] == "insufficient_quota"


def test_quota_counts_this_month_usage(
    client, api_key_headers, user_project, db_session
):
    seed(db_session)
    key = db_session.scalar(
        select(ApiKey).where(ApiKey.project_id == user_project.id)
    )
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    db_session.add(
        UsageLog(
            request_id="req_prev",
            user_id=user_project.user_id,
            project_id=user_project.id,
            api_key_id=key.id,
            model_id=model.id,
            protocol="openai",
            input_tokens=10,
            output_tokens=10,
            total_tokens=20,
            cost_micros=0,
            price_micros=10_000_000,
            status="success",
            http_status=200,
            latency_ms=10,
        )
    )
    db_session.commit()

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 402
    assert r.json()["error"]["code"] == "insufficient_quota"


def test_tpm_exceeded_returns_429(
    client, api_key_headers, user_project, db_session, monkeypatch
):
    seed(db_session)
    key = db_session.scalar(
        select(ApiKey).where(ApiKey.project_id == user_project.id)
    )
    key.tpm_limit = 1
    db_session.commit()

    async def fake(route, payload):
        return httpx.Response(200, json=_ok_body(2, 2))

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
    assert second.json()["error"]["code"] == "rate_limit_exceeded"


def test_success_consumes_tpm(
    client, api_key_headers, user_project, db_session, monkeypatch
):
    seed(db_session)
    key = db_session.scalar(
        select(ApiKey).where(ApiKey.project_id == user_project.id)
    )

    async def fake(route, payload):
        return httpx.Response(200, json=_ok_body(3, 2))

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200

    result = limiter.check(f"tpm:{key.id}", key.tpm_limit, 60)
    assert result.remaining == key.tpm_limit - 5
