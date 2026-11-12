import httpx

from app.seed import seed


async def _fake_ok(route, payload):
    assert payload["model"] == "deepseek-chat"
    return httpx.Response(
        200,
        json={
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "model": "deepseek-chat",
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "hi"}}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


def test_forward_rewrites_model_and_returns_response(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr("app.gateway.upstream.send_chat_completion", _fake_ok)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["model"] == "mc-fast"
    assert body["choices"][0]["message"]["content"] == "hi"
    assert body["usage"]["total_tokens"] == 15


def test_unknown_model_returns_404(client, api_key_headers, db_session):
    seed(db_session)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "gpt-4", "messages": []},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "model_not_found"


async def _fake_upstream_error(route, payload):
    return httpx.Response(500, json={"error": {"message": "boom"}})


def test_upstream_error_returns_502(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion", _fake_upstream_error
    )

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "upstream_unavailable"


async def _fake_client_error(route, payload):
    return httpx.Response(400, json={"error": {"message": "bad request"}})


def test_upstream_client_error_passes_through_400(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setattr(
        "app.gateway.upstream.send_chat_completion", _fake_client_error
    )

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": []},
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "upstream_error"
