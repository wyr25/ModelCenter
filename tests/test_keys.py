import hashlib

from sqlalchemy import select

from app.models import ApiKey, Project, User


def test_create_key_returns_plaintext_once_and_stores_hash(
    client, logged_in, user_project, db_session, monkeypatch
):
    plaintext = "mc_live_fixed123"
    prefix = "mc_live_fixed1"
    key_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    monkeypatch.setattr(
        "app.console.routes.generate_api_key",
        lambda: (plaintext, prefix, key_hash),
    )

    r = client.post(
        "/console/keys",
        data={"name": "laptop", "project_id": user_project.id},
    )
    assert r.status_code == 200
    assert plaintext in r.text

    key = db_session.scalar(select(ApiKey).where(ApiKey.name == "laptop"))
    assert key is not None
    assert key.key_hash == key_hash
    assert key.key_prefix == prefix
    assert plaintext not in key.key_hash

    page = client.get("/console/keys")
    assert plaintext not in page.text
    assert prefix in page.text


def test_revoke_key(client, logged_in, existing_key, db_session):
    r = client.post(
        f"/console/keys/{existing_key.id}/revoke", follow_redirects=False
    )
    assert r.status_code == 303
    db_session.refresh(existing_key)
    assert existing_key.revoked_at is not None


def test_cannot_revoke_another_users_key(client, logged_in, db_session):
    other = User(email="other@x.com", password_hash="x")
    db_session.add(other)
    db_session.commit()

    project = Project(user_id=other.id, name="other")
    db_session.add(project)
    db_session.commit()

    key = ApiKey(
        project_id=project.id,
        name="other",
        key_prefix="mc_live_other",
        key_hash="d" * 64,
    )
    db_session.add(key)
    db_session.commit()

    r = client.post(f"/console/keys/{key.id}/revoke", follow_redirects=False)
    assert r.status_code == 404
    db_session.refresh(key)
    assert key.revoked_at is None


def test_keys_page_requires_login(client):
    r = client.get("/console/keys", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
