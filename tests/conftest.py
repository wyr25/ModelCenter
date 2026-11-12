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
