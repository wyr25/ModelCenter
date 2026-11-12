import json

import httpx
import pytest
from sqlalchemy import select

from app.gateway.protocols import OpenAIResponsesAdapter, ProtocolError
from app.gateway.upstream import StreamEvent, select_routes
from app.models import UsageLog
from app.seed import seed


def _sse_events(raw: bytes) -> list[dict]:
    events: list[dict] = []
    for block in raw.decode("utf-8").split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data and data != "[DONE]":
                    events.append(json.loads(data))
    return events


def test_responses_adapter_maps_string_input():
    adapter = OpenAIResponsesAdapter()
    payload = adapter.to_upstream(
        {
            "model": "mc-fast",
            "input": "hi",
            "instructions": "be brief",
            "max_output_tokens": 100,
            "temperature": 0.2,
        }
    )

    assert payload["model"] == "mc-fast"
    assert payload["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hi"},
    ]
    assert payload["max_tokens"] == 100
    assert payload["temperature"] == 0.2


def test_responses_adapter_maps_message_items():
    adapter = OpenAIResponsesAdapter()
    payload = adapter.to_upstream(
        {
            "model": "mc-fast",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hi"}],
                }
            ],
        }
    )

    assert payload["messages"] == [{"role": "user", "content": "hi"}]


def test_responses_adapter_rejects_tools():
    adapter = OpenAIResponsesAdapter()
    with pytest.raises(ProtocolError):
        adapter.to_upstream(
            {
                "model": "mc-fast",
                "input": "hi",
                "tools": [{"type": "function", "name": "shell"}],
            }
        )


def test_responses_adapter_maps_response():
    adapter = OpenAIResponsesAdapter()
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
        },
        "mc-fast",
    )

    assert body["object"] == "response"
    assert body["status"] == "completed"
    assert body["model"] == "mc-fast"
    assert body["output"][0]["type"] == "message"
    assert body["output"][0]["role"] == "assistant"
    assert body["output"][0]["content"] == [
        {"type": "output_text", "text": "hi", "annotations": []}
    ]
    assert body["usage"] == {
        "input_tokens": 7,
        "output_tokens": 3,
        "total_tokens": 10,
    }


def test_responses_endpoint_maps_and_records_usage(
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
                        "message": {"role": "assistant", "content": "hi"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", fake)

    r = client.post(
        "/v1/responses",
        headers=api_key_headers,
        json={"model": "mc-fast", "input": "hi"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["object"] == "response"
    assert body["output"][0]["content"][0]["text"] == "hi"
    assert body["usage"]["total_tokens"] == 10
    assert captured["model"] == "deepseek-chat"
    assert captured["messages"] == [{"role": "user", "content": "hi"}]

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert (log.input_tokens, log.output_tokens) == (7, 3)
    assert log.status == "success"
    assert log.protocol == "responses"


def test_responses_endpoint_requires_model(client, api_key_headers, db_session):
    seed(db_session)
    r = client.post(
        "/v1/responses", headers=api_key_headers, json={"input": "hi"}
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request_error"


def test_responses_streaming_maps_events(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake_stream(db, public_model, payload):
        route = select_routes(db, public_model)[0]
        yield StreamEvent(
            route=route,
            data=b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n',
        )
        yield StreamEvent(
            route=route,
            data=(
                b'data: {"choices":[],"usage":'
                b'{"prompt_tokens":7,"completion_tokens":3}}\n\n'
            ),
        )
        yield StreamEvent(route=route, data=b"data: [DONE]\n\n", done=True)

    monkeypatch.setattr(
        "app.gateway.router.stream_with_failover", fake_stream
    )

    with client.stream(
        "POST",
        "/v1/responses",
        headers=api_key_headers,
        json={"model": "mc-fast", "input": "hi", "stream": True},
    ) as response:
        raw = b"".join(response.iter_bytes())

    assert response.status_code == 200
    events = _sse_events(raw)
    kinds = [e.get("type") for e in events]
    assert "response.created" in kinds
    assert "response.output_text.delta" in kinds
    assert "response.completed" in kinds

    delta = next(
        e for e in events if e.get("type") == "response.output_text.delta"
    )
    assert delta["delta"] == "hi"

    completed = next(
        e for e in events if e.get("type") == "response.completed"
    )
    assert completed["response"]["status"] == "completed"
    assert completed["response"]["usage"] == {
        "input_tokens": 7,
        "output_tokens": 3,
        "total_tokens": 10,
    }

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert (log.input_tokens, log.output_tokens) == (7, 3)
    assert log.protocol == "responses"
