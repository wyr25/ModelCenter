from sqlalchemy import select

from app.gateway import router as gateway_router
from app.gateway.upstream import UpstreamResult, select_routes
from app.models import UsageLog
from app.seed import seed


def _fake_success(db, public_model):
    route = select_routes(db, public_model)[0]
    return UpstreamResult(
        ok=True,
        status_code=200,
        body={
            "id": "chatcmpl-test",
            "model": public_model,
            "choices": [
                {"message": {"role": "assistant", "content": "ok"}}
            ],
            "usage": {
                "prompt_tokens": 7,
                "completion_tokens": 1,
                "total_tokens": 8,
            },
        },
        route=route,
        latency_ms=12,
    )


def test_playground_requires_login(client):
    r = client.get("/console/playground", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_playground_preselects_model_from_query(
    client, logged_in, db_session
):
    seed(db_session)
    r = client.get("/console/playground?model=mc-reason")
    assert r.status_code == 200
    assert '<option value="mc-reason" selected>' in r.text

    fallback = client.get("/console/playground?model=not-a-model")
    assert fallback.status_code == 200
    assert '<option value="mc-fast" selected>' in fallback.text


def test_playground_without_key_prompts_to_create(client, logged_in):
    r = client.get("/console/playground")
    assert r.status_code == 200
    assert "还没有可用的 API Key" in r.text
    assert "/console/keys" in r.text

    r = client.post(
        "/console/playground",
        data={"model": "mc-fast", "prompt": "hi", "max_tokens": "64"},
    )
    assert r.status_code == 400
    assert "API Key" in r.text


def test_playground_runs_through_gateway_and_records_usage(
    client, logged_in, user_project, existing_key, db_session, monkeypatch
):
    seed(db_session)

    async def fake_forward(db, public_model, payload):
        assert payload["model"] == "mc-fast"
        return _fake_success(db, public_model)

    monkeypatch.setattr(
        gateway_router, "forward_chat_nonstream", fake_forward
    )

    r = client.post(
        "/console/playground",
        data={
            "model": "mc-fast",
            "prompt": "只回复 ok",
            "max_tokens": "64",
        },
    )
    assert r.status_code == 200
    assert "ok" in r.text
    assert "0.000033" in r.text

    log = db_session.scalar(
        select(UsageLog).where(UsageLog.protocol == "playground")
    )
    assert log is not None
    assert log.input_tokens == 7
    assert log.output_tokens == 1
    assert log.total_tokens == 8
    assert log.cost_micros == 22
    assert log.price_micros == 33
    assert log.status == "success"
    assert log.request_id in r.text


def test_playground_shows_rate_limit_message(
    client, logged_in, user_project, existing_key, db_session, monkeypatch
):
    seed(db_session)
    existing_key.rpm_limit = 1
    db_session.commit()

    async def fake_forward(db, public_model, payload):
        return _fake_success(db, public_model)

    monkeypatch.setattr(
        gateway_router, "forward_chat_nonstream", fake_forward
    )

    first = client.post(
        "/console/playground",
        data={"model": "mc-fast", "prompt": "hi", "max_tokens": "64"},
    )
    assert first.status_code == 200

    second = client.post(
        "/console/playground",
        data={"model": "mc-fast", "prompt": "hi", "max_tokens": "64"},
    )
    assert second.status_code == 429
    assert "秒后重试" in second.text
