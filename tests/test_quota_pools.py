import httpx
from sqlalchemy import select

from app.billing import summarize_month
from app.models import (
    ApiKey,
    Model,
    Project,
    UpstreamChannel,
    UsageLog,
    User,
    utcnow,
)
from app.seed import seed


def _fake_success(captured: dict):
    async def fake(route, payload):
        captured["route"] = route
        captured["payload"] = payload
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "model": route.upstream_model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "hi",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 7, "completion_tokens": 1},
            },
        )

    return fake


def test_model_rpm_limit_returns_429(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    model.rpm_limit = 1
    db_session.commit()

    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion",
        _fake_success({}),
    )

    payload = {"model": "mc-fast", "messages": []}
    first = client.post(
        "/v1/chat/completions", headers=api_key_headers, json=payload
    )
    assert first.status_code == 200

    second = client.post(
        "/v1/chat/completions", headers=api_key_headers, json=payload
    )
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "rate_limit_exceeded"
    assert "Retry-After" in second.headers


def test_model_monthly_quota_returns_402(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    model.monthly_quota_micros = 1
    db_session.commit()

    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion",
        _fake_success({}),
    )

    payload = {"model": "mc-fast", "messages": []}
    first = client.post(
        "/v1/chat/completions", headers=api_key_headers, json=payload
    )
    assert first.status_code == 200

    second = client.post(
        "/v1/chat/completions", headers=api_key_headers, json=payload
    )
    assert second.status_code == 402
    assert second.json()["error"]["code"] == "insufficient_quota"


def test_channel_quota_exhausted_falls_back(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    deepseek = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    deepseek.monthly_quota_micros = 1
    db_session.commit()

    captured: dict = {}
    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion",
        _fake_success(captured),
    )

    payload = {"model": "mc-fast", "messages": []}
    first = client.post(
        "/v1/chat/completions", headers=api_key_headers, json=payload
    )
    assert first.status_code == 200
    assert captured["route"].channel_name == "deepseek"

    second = client.post(
        "/v1/chat/completions", headers=api_key_headers, json=payload
    )
    assert second.status_code == 200
    assert captured["route"].channel_name == "glm"


def test_all_channel_quota_exhausted_returns_502(
    client, api_key_headers, db_session
):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    user = db_session.scalar(select(User))
    project = db_session.scalar(select(Project))
    key = db_session.scalar(select(ApiKey))

    channels = db_session.scalars(select(UpstreamChannel)).all()
    for channel in channels:
        channel.monthly_quota_micros = 1
        db_session.add(
            UsageLog(
                request_id=f"seed-{channel.id}",
                user_id=user.id,
                project_id=project.id,
                api_key_id=key.id,
                model_id=model.id,
                channel_id=channel.id,
                input_tokens=1,
                output_tokens=0,
                total_tokens=1,
                cost_micros=1,
                price_micros=1,
                status="success",
                http_status=200,
            )
        )
    db_session.commit()

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "upstream_unavailable"


def test_usage_log_snapshots_unit_prices(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion",
        _fake_success({}),
    )

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200

    log = db_session.scalar(select(UsageLog))
    assert log.input_price_micros_per_1m == 3_000_000
    assert log.output_price_micros_per_1m == 12_000_000
    assert log.input_cost_micros_per_1m == 2_000_000
    assert log.output_cost_micros_per_1m == 8_000_000


def test_billing_aggregates_by_channel(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion",
        _fake_success({}),
    )

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200

    project = db_session.scalar(select(Project))
    now = utcnow()
    summary = summarize_month(
        db_session, project.id, now.year, now.month
    )
    assert summary["by_channel"][0]["channel"] == "deepseek"
    assert summary["by_channel"][0]["requests"] == 1
    assert summary["by_channel"][0]["cost_micros"] == 22
    assert summary["by_channel"][0]["price_micros"] == 33
