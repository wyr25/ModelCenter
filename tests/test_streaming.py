from sqlalchemy import select

from app.gateway.metering import parse_sse_usage
from app.gateway.upstream import StreamEvent, select_routes
from app.models import UsageLog
from app.seed import seed


def test_parse_sse_usage_reads_usage_from_data_lines():
    chunk = (
        b'data: {"usage":{"prompt_tokens":7,"completion_tokens":3}}\n\n'
        b"data: [DONE]\n\n"
    )
    assert parse_sse_usage(chunk, 0, 0) == (7, 3)


def test_stream_passthrough_and_usage_recorded(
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
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [], "stream": True},
    ) as response:
        body = b"".join(response.iter_bytes())

    assert response.status_code == 200
    assert b"hi" in body

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert (log.input_tokens, log.output_tokens) == (7, 3)
    assert log.status == "success"


def test_stream_injects_include_usage(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    captured = {}

    async def fake_stream(db, public_model, payload):
        captured.update(payload)
        route = select_routes(db, public_model)[0]
        yield StreamEvent(route=route, data=b"data: [DONE]\n\n", done=True)

    monkeypatch.setattr(
        "app.gateway.router.stream_with_failover", fake_stream
    )

    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [], "stream": True},
    ) as response:
        b"".join(response.iter_bytes())

    assert captured["stream_options"]["include_usage"] is True


def test_stream_usage_split_across_chunks(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake_stream(db, public_model, payload):
        route = select_routes(db, public_model)[0]
        yield StreamEvent(
            route=route, data=b'data: {"choices":[],"usage":'
        )
        yield StreamEvent(
            route=route,
            data=b'{"prompt_tokens":7,"completion_tokens":3}}\n\n',
        )
        yield StreamEvent(route=route, data=b"data: [DONE]\n\n", done=True)

    monkeypatch.setattr(
        "app.gateway.router.stream_with_failover", fake_stream
    )

    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [], "stream": True},
    ) as response:
        b"".join(response.iter_bytes())

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert (log.input_tokens, log.output_tokens) == (7, 3)


def test_stream_forces_include_usage_true(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)
    captured = {}

    async def fake_stream(db, public_model, payload):
        captured.update(payload)
        route = select_routes(db, public_model)[0]
        yield StreamEvent(route=route, data=b"data: [DONE]\n\n", done=True)

    monkeypatch.setattr(
        "app.gateway.router.stream_with_failover", fake_stream
    )

    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=api_key_headers,
        json={
            "model": "mc-fast",
            "messages": [],
            "stream": True,
            "stream_options": {"include_usage": False},
        },
    ) as response:
        b"".join(response.iter_bytes())

    assert captured["stream_options"]["include_usage"] is True


def test_stream_rejects_non_dict_stream_options(
    client, api_key_headers, db_session
):
    seed(db_session)
    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={
            "model": "mc-fast",
            "messages": [],
            "stream": True,
            "stream_options": "bad",
        },
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request_error"


def test_stream_all_routes_fail_records_error_without_route(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake_stream(db, public_model, payload):
        yield StreamEvent(
            error_code="upstream_unavailable",
            error_message="all down",
            done=True,
        )

    monkeypatch.setattr(
        "app.gateway.router.stream_with_failover", fake_stream
    )

    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [], "stream": True},
    ) as response:
        body = b"".join(response.iter_bytes())

    assert b"upstream_unavailable" in body

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert log.status == "error"
    assert log.channel_id is None
    assert log.price_micros == 0


def test_stream_error_records_zero_price(
    client, api_key_headers, db_session, monkeypatch
):
    seed(db_session)

    async def fake_stream(db, public_model, payload):
        route = select_routes(db, public_model)[0]
        yield StreamEvent(
            route=route,
            error_code="upstream_unavailable",
            error_message="all down",
            done=True,
        )

    monkeypatch.setattr(
        "app.gateway.router.stream_with_failover", fake_stream
    )

    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "mc-fast", "messages": [], "stream": True},
    ) as response:
        body = b"".join(response.iter_bytes())

    assert b"upstream_unavailable" in body

    log = db_session.scalar(select(UsageLog))
    assert log is not None
    assert log.status == "error"
    assert log.price_micros == 0
