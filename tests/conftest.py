import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_TMP_DIR = tempfile.mkdtemp(prefix="modelcenter-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR) / 'test.db'}"
os.environ["SECRET_KEY"] = "test-secret"
os.environ["ADMIN_PASSWORD"] = "admin123456"


@pytest.fixture(autouse=True)
def _fresh_db():
    from app.config import get_settings

    get_settings.cache_clear()
    import app.models  # noqa: F401  (register tables on Base.metadata)
    from app.db import Base, engine
    from app.rate_limit import limiter

    limiter.reset()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture()
def client():
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def db_session():
    from app.db import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def seeded_user(db_session):
    from app.models import User
    from app.security import hash_password

    user = User(email="u@x.com", password_hash=hash_password("pw123456"))
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture()
def user_project(db_session, seeded_user):
    from app.models import Project

    project = Project(user_id=seeded_user.id, name="默认项目")
    db_session.add(project)
    db_session.commit()
    return project


@pytest.fixture()
def logged_in(client, seeded_user):
    r = client.post(
        "/login",
        data={"email": "u@x.com", "password": "pw123456"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    return client


@pytest.fixture()
def admin_user(db_session):
    from app.models import User
    from app.security import hash_password

    user = User(
        email="admin@x.com",
        password_hash=hash_password("pw123456"),
        display_name="admin",
        role="admin",
    )
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture()
def admin_logged_in(client, admin_user):
    r = client.post(
        "/login",
        data={"email": "admin@x.com", "password": "pw123456"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    return client


@pytest.fixture()
def existing_key(db_session, user_project):
    from app.models import ApiKey

    key = ApiKey(
        project_id=user_project.id,
        name="existing",
        key_prefix="mc_live_exist",
        key_hash="c" * 64,
    )
    db_session.add(key)
    db_session.commit()
    return key


@pytest.fixture()
def api_key_headers(db_session, user_project):
    from app.models import ApiKey
    from app.security import generate_api_key

    plaintext, prefix, key_hash = generate_api_key()
    key = ApiKey(
        project_id=user_project.id,
        name="test",
        key_prefix=prefix,
        key_hash=key_hash,
    )
    db_session.add(key)
    db_session.commit()
    return {"Authorization": f"Bearer {plaintext}"}


@pytest.fixture()
def revoked_key_headers(db_session, user_project):
    from app.models import ApiKey, utcnow
    from app.security import generate_api_key

    plaintext, prefix, key_hash = generate_api_key()
    key = ApiKey(
        project_id=user_project.id,
        name="revoked",
        key_prefix=prefix,
        key_hash=key_hash,
        revoked_at=utcnow(),
    )
    db_session.add(key)
    db_session.commit()
    return {"Authorization": f"Bearer {plaintext}"}
