from datetime import timedelta

from sqlalchemy import select

from app.gateway.upstream import select_routes
from app.models import UpstreamChannel, utcnow
from app.seed import seed


def test_mc_fast_has_two_routes_in_priority_order(db_session):
    seed(db_session)

    routes = select_routes(db_session, "mc-fast")
    assert [r.channel_name for r in routes] == ["deepseek", "glm"]


def test_disabled_channel_is_skipped(db_session):
    seed(db_session)
    channel = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    channel.status = "disabled"
    db_session.commit()

    assert [r.channel_name for r in select_routes(db_session, "mc-fast")] == ["glm"]


def test_channel_with_future_disabled_until_is_skipped(db_session):
    seed(db_session)
    channel = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    channel.disabled_until = utcnow() + timedelta(seconds=60)
    db_session.commit()

    assert [r.channel_name for r in select_routes(db_session, "mc-fast")] == ["glm"]


def test_channel_with_past_disabled_until_is_included(db_session):
    seed(db_session)
    channel = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    channel.disabled_until = utcnow() - timedelta(seconds=60)
    db_session.commit()

    assert [r.channel_name for r in select_routes(db_session, "mc-fast")] == [
        "deepseek",
        "glm",
    ]


def test_unknown_model_returns_404(client, api_key_headers, db_session):
    seed(db_session)

    r = client.post(
        "/v1/chat/completions",
        headers=api_key_headers,
        json={"model": "gpt-4", "messages": []},
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "model_not_found"


def test_bailian_models_route_to_single_bailian_channel(db_session):
    seed(db_session)
    for public_name in (
        "mc-qwen4-max",
        "mc-qwen3.8-max",
        "mc-qwen3.8-flash",
        "mc-glm-5.4",
        "mc-deepseek-v4-pro",
        "mc-deepseek-v4.1-flash",
    ):
        routes = select_routes(db_session, public_name)
        assert [r.channel_name for r in routes] == ["bailian"]
