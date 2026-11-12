from sqlalchemy import func, select

from app.models import Model, ModelRoute, UpstreamChannel, User
from app.seed import seed


def test_seed_is_idempotent(db_session):
    seed(db_session)
    seed(db_session)

    assert db_session.scalar(select(func.count()).select_from(User)) == 2
    assert (
        db_session.scalar(select(func.count()).select_from(UpstreamChannel))
        == 2
    )
    assert db_session.scalar(select(func.count()).select_from(Model)) == 2
    assert db_session.scalar(select(func.count()).select_from(ModelRoute)) == 3


def test_catalog_lists_public_models(client, db_session):
    seed(db_session)

    r = client.get("/")
    assert r.status_code == 200
    assert "mc-fast" in r.text
    assert "mc-reason" in r.text
    assert "deepseek-chat" not in r.text
    assert "glm-4-flash" not in r.text
