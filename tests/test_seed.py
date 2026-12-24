from sqlalchemy import func, select

from app.models import Model, ModelRoute, UpstreamChannel, User
from app.seed import seed


def test_seed_is_idempotent(db_session):
    seed(db_session)
    seed(db_session)

    assert db_session.scalar(select(func.count()).select_from(User)) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(UpstreamChannel))
        == 3
    )
    assert db_session.scalar(select(func.count()).select_from(Model)) == 8
    assert db_session.scalar(select(func.count()).select_from(ModelRoute)) == 9


def test_seed_adds_bailian_channel_and_six_models(db_session):
    seed(db_session)
    channel = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "bailian")
    )
    assert channel is not None
    assert channel.provider == "bailian"
    assert channel.plan_type == "Token Plan"
    assert channel.protocol == "openai"
    assert channel.api_key_env == "BAILIAN_API_KEY"
    assert channel.base_url == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )

    expected = {
        "mc-qwen4-max": "qwen4-max",
        "mc-qwen3.8-max": "qwen3.8-max",
        "mc-qwen3.8-flash": "qwen3.8-flash",
        "mc-glm-5.4": "glm-5.4",
        "mc-deepseek-v4-pro": "deepseek-v4-pro",
        "mc-deepseek-v4.1-flash": "deepseek-v4.1-flash-1214",
    }
    for public_name, upstream_name in expected.items():
        model = db_session.scalar(
            select(Model).where(Model.public_name == public_name)
        )
        assert model is not None
        assert model.status == "active"
        assert model.context_window == 1_000_000
        assert len(model.routes) == 1
        route = model.routes[0]
        assert route.channel_id == channel.id
        assert route.upstream_model_name == upstream_name
        assert route.input_cost_micros_per_1m == 0
        assert route.output_cost_micros_per_1m == 0


def test_catalog_lists_bailian_routes(client, db_session):
    seed(db_session)
    r = client.get("/")
    assert r.status_code == 200
    assert "mc-qwen4-max" in r.text
    assert "mc-qwen3.8-flash" in r.text
    assert "mc-deepseek-v4.1-flash" in r.text
    assert "bailian / qwen4-max" in r.text
    assert "bailian / deepseek-v4.1-flash-1214" in r.text
    # 既有档位不受影响
    assert "deepseek-chat" in r.text
    assert "glm-4-flash" in r.text


def test_seed_updates_existing_model_price(db_session):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    model.input_price_micros_per_1m = 999
    db_session.commit()

    seed(db_session)
    db_session.refresh(model)
    assert model.input_price_micros_per_1m == 3_000_000


def test_seed_does_not_use_default_admin_password(db_session):
    from app.security import verify_password

    seed(db_session)
    admin = db_session.scalar(select(User).where(User.role == "admin"))
    assert admin is not None
    assert not verify_password("admin123456", admin.password_hash)


def test_catalog_lists_public_models_and_upstream_routes(
    client, db_session
):
    seed(db_session)

    r = client.get("/")
    assert r.status_code == 200
    assert "mc-fast" in r.text
    assert "mc-reason" in r.text
    # 对外名是稳定别名，但目录要告诉用户实际路由到哪个上游模型。
    assert "deepseek-chat" in r.text
    assert "glm-4-flash" in r.text
