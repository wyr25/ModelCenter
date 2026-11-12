import httpx
from sqlalchemy import select

from app.gateway.metering import extract_usage, micros_for
from app.models import UsageLog
from app.seed import seed


def test_micros_for_rounds_half_up():
    assert micros_for(1000, 2_000_000) == 2_000
    assert micros_for(2000, 8_000_000) == 16_000


def test_extract_usage_handles_missing_usage():
    assert extract_usage(None) == (0, 0)
    assert extract_usage({}) == (0, 0)
    assert extract_usage(
        {"usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    ) == (10, 5)


async def _fake_ok(route, payload):
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": "deepseek-chat",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "hi"}}
            ],
            "usage": {"prompt_tokens": 1_000, "completion_tokens": 2_000},
        },
    )


def test_success_writes_usage_log(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", _fake_ok)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 200

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert log.input_tokens == 1_000
    assert log.output_tokens == 2_000
    assert log.total_tokens == 3_000
    assert log.cost_micros == 18_000
    assert log.price_micros == 27_000
    assert log.status == "success"
    assert log.channel_id is not None
    assert log.user_id is not None
    assert log.project_id is not None
    assert log.api_key_id is not None


async def _fake_error(route, payload):
    return httpx.Response(500, json={"error": {"message": "boom"}})


def test_upstream_error_records_zero_price(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion", _fake_error
    )

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 502

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert log.status == "error"
    assert log.price_micros == 0
    assert log.cost_micros == 0
    assert log.error_code == "upstream_unavailable"
