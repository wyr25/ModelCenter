from sqlalchemy import func, select

from app.models import Model, ModelRoute, UpstreamChannel, User
from app.seed import seed


def test_seed_is_idempotent(db_session):
    seed(db_session)
    seed(db_session)

    assert db_session.scalar(select(func.count()).select_from(User)) == 1
    assert (
        db_session.scalar(select(func.count()).select_from(UpstreamChannel))
        == 2
    )
    assert db_session.scalar(select(func.count()).select_from(Model)) == 2
    assert db_session.scalar(select(func.count()).select_from(ModelRoute)) == 3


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
