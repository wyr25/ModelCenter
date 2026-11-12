import httpx
from sqlalchemy import select

from app.gateway.upstream import stream_with_failover
from app.models import UpstreamChannel, UsageLog
from app.seed import seed


class _FakeResponse:
    def __init__(self, status_code, chunks=None):
        self.status_code = status_code
        self._chunks = chunks or []

    async def aread(self):
        return b"error"

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk


class _BoomResponse(_FakeResponse):
    async def aiter_bytes(self):
        yield b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        raise httpx.ReadError("boom")


class _StreamContext:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *args):
        return False


class _FakeClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def stream(self, method, url, **kwargs):
        if "deepseek" in url:
            return _StreamContext(self._deepseek_response())
        return _StreamContext(
            _FakeResponse(
                200,
                [
                    b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n',
                    b'data: {"usage":'
                    b'{"prompt_tokens":2,"completion_tokens":1}}\n\n',
                    b"data: [DONE]\n\n",
                ],
            )
        )

    def _deepseek_response(self):
        return _FakeResponse(429)


class _BoomClient(_FakeClient):
    def _deepseek_response(self):
        return _BoomResponse(200)


def test_stream_failover_on_pre_stream_429(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    monkeypatch.setenv("GLM_API_KEY", "test")
    monkeypatch.setattr(
        "app.gateway.upstream.httpx.AsyncClient", _FakeClient
    )

    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [], "stream": True},
    ) as response:
        body = b"".join(response.iter_bytes())

    assert response.status_code == 200
    assert b"hi" in body

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    channel = db_session.get(UpstreamChannel, log.channel_id)
    assert channel.name == "glm"
    assert (log.input_tokens, log.output_tokens) == (2, 1)


async def test_midstream_failure_does_not_failover(db_session, monkeypatch):
    seed(db_session)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    monkeypatch.setenv("GLM_API_KEY", "test")
    monkeypatch.setattr(
        "app.gateway.upstream.httpx.AsyncClient", _BoomClient
    )

    events = [
        event
        async for event in stream_with_failover(
            db_session, "mc-fast", {"stream": True, "messages": []}
        )
    ]

    data_events = [event for event in events if event.data]
    assert len(data_events) == 1
    assert events[-1].error_code == "upstream_error"
    assert events[-1].route is not None
    assert events[-1].route.channel_name == "deepseek"
    assert all(
        event.route is None or event.route.channel_name == "deepseek"
        for event in events
    )
