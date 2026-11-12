import httpx
import pytest
from sqlalchemy import select

from app.gateway.protocols import DashScopeNativeAdapter, ProtocolError
from app.models import UsageLog
from app.seed import seed


def test_dashscope_adapter_maps_request():
    adapter = DashScopeNativeAdapter()
    payload = adapter.to_upstream(
        {
            "model": "mc-fast",
            "input": {
                "messages": [
                    {"role": "system", "content": "be brief"},
                    {"role": "user", "content": "hi"},
                ]
            },
            "parameters": {
                "max_tokens": 100,
                "temperature": 0.2,
                "result_format": "message",
            },
        }
    )

    assert payload["model"] == "mc-fast"
    assert payload["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hi"},
    ]
    assert payload["max_tokens"] == 100
    assert payload["temperature"] == 0.2
    assert "result_format" not in payload


def test_dashscope_adapter_maps_content_blocks():
    adapter = DashScopeNativeAdapter()
    payload = adapter.to_upstream(
        {
            "model": "mc-fast",
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"text": "hi"}, {"text": "there"}],
                    }
                ]
            },
        }
    )
    assert payload["messages"] == [
        {"role": "user", "content": "hi\nthere"}
    ]


def test_dashscope_adapter_rejects_tools():
    adapter = DashScopeNativeAdapter()
    with pytest.raises(ProtocolError):
        adapter.to_upstream(
            {
                "model": "mc-fast",
                "input": {"messages": [{"role": "user", "content": "hi"}]},
                "parameters": {"tools": [{"type": "function"}]},
            }
        )


def test_dashscope_adapter_maps_response():
    adapter = DashScopeNativeAdapter()
    body = adapter.from_upstream(
        {
            "id": "chatcmpl-1",
            "choices": [
                {
                    "message": {"content": "hi"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3},
        }
    )

    assert body["output"]["choices"][0]["message"] == {
        "role": "assistant",
        "content": [{"text": "hi"}],
    }
    assert body["usage"] == {
        "input_tokens": 7,
        "output_tokens": 3,
        "total_tokens": 10,
    }


def test_dashscope_endpoint_maps_and_records_usage(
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
        "/api/v1/services/aigc/text-generation/generation",
        headers=api_key_headers,
        json={
            "model": "mc-fast",
            "input": {"messages": [{"role": "user", "content": "hi"}]},
            "parameters": {"result_format": "message"},
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["output"]["choices"][0]["message"]["content"] == [
        {"text": "hi"}
    ]
    assert body["usage"]["total_tokens"] == 10
    assert captured["model"] == "deepseek-chat"
    assert captured["messages"] == [{"role": "user", "content": "hi"}]

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert (log.input_tokens, log.output_tokens) == (7, 3)
    assert log.protocol == "dashscope"


def test_dashscope_endpoint_requires_messages(
    client, api_key_headers, db_session
):
    seed(db_session)
    r = client.post(
        "/api/v1/services/aigc/text-generation/generation",
        headers=api_key_headers,
        json={"model": "mc-fast", "input": {}},
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request_error"


def test_dashscope_streaming_returns_501(
    client, api_key_headers, db_session
):
    seed(db_session)
    r = client.post(
        "/api/v1/services/aigc/text-generation/generation",
        headers={**api_key_headers, "X-DashScope-SSE": "enable"},
        json={
            "model": "mc-fast",
            "input": {"messages": [{"role": "user", "content": "hi"}]},
        },
    )
    assert r.status_code == 501
    assert r.json()["error"]["code"] == "not_implemented"
