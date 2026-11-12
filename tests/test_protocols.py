import httpx
import pytest
from sqlalchemy import select

from app.gateway.protocols import ClaudeMessagesAdapter, ProtocolError
from app.models import UsageLog
from app.seed import seed


def test_claude_adapter_maps_request():
    adapter = ClaudeMessagesAdapter()
    payload = adapter.to_upstream(
        {
            "model": "mc-fast",
            "max_tokens": 100,
            "system": "be brief",
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 0.2,
            "stop_sequences": ["\n\n"],
        }
    )

    assert payload["model"] == "mc-fast"
    assert payload["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hi"},
    ]
    assert payload["max_tokens"] == 100
    assert payload["temperature"] == 0.2
    assert payload["stop"] == ["\n\n"]


def test_claude_adapter_requires_max_tokens():
    adapter = ClaudeMessagesAdapter()
    with pytest.raises(ProtocolError):
        adapter.to_upstream(
            {
                "model": "mc-fast",
                "messages": [{"role": "user", "content": "hi"}],
            }
        )


def test_claude_adapter_rejects_non_text_blocks():
    adapter = ClaudeMessagesAdapter()
    with pytest.raises(ProtocolError):
        adapter.to_upstream(
            {
                "model": "mc-fast",
                "max_tokens": 10,
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "image", "source": {}}],
                    }
                ],
            }
        )


def test_claude_adapter_maps_response():
    adapter = ClaudeMessagesAdapter()
    body = adapter.from_upstream(
        {
            "id": "chatcmpl-1",
            "model": "mc-fast",
            "choices": [
                {
                    "message": {"content": "hi"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }
    )

    assert body["type"] == "message"
    assert body["role"] == "assistant"
    assert body["content"] == [{"type": "text", "text": "hi"}]
    assert body["stop_reason"] == "end_turn"
    assert body["usage"] == {"input_tokens": 7, "output_tokens": 3}


def test_messages_endpoint_maps_and_records_usage(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    captured = {}

    async def fake(route, payload):
        captured.update(payload)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "model": "deepseek-chat",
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
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/messages",
        headers=api_key_headers,
        json={
            "model": "mc-fast",
            "max_tokens": 100,
            "system": "be brief",
            "messages": [{"role": "user", "content": "hi"}],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["type"] == "message"
    assert body["content"] == [{"type": "text", "text": "hi"}]
    assert body["usage"] == {"input_tokens": 7, "output_tokens": 3}
    assert captured["model"] == "deepseek-chat"
    assert captured["messages"][0] == {
        "role": "system",
        "content": "be brief",
    }

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert (log.input_tokens, log.output_tokens) == (7, 3)
    assert log.status == "success"


def test_messages_streaming_returns_501(
    client, api_key_headers, db_session
):
    seed(db_session)
    r = client.post(
        "/v1/messages",
        headers=api_key_headers,
        json={
            "model": "mc-fast",
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
    )
    assert r.status_code == 501
    assert r.json()["error"]["code"] == "not_implemented"


def test_messages_requires_api_key(client):
    r = client.post(
        "/v1/messages",
        json={"model": "mc-fast", "max_tokens": 10, "messages": []},
    )
    assert r.status_code == 401


def test_messages_rejects_invalid_content(
    client, api_key_headers, db_session
):
    seed(db_session)
    r = client.post(
        "/v1/messages",
        headers=api_key_headers,
        json={
            "model": "mc-fast",
            "max_tokens": 10,
            "messages": [
                {"role": "user", "content": [{"type": "image"}]}
            ],
        },
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request_error"
