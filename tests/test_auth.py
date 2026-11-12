def test_register_then_login(client):
    r = client.post(
        "/register",
        data={"email": "u@x.com", "password": "pw123456"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    r = client.post(
        "/login",
        data={"email": "u@x.com", "password": "pw123456"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert client.get("/console").status_code == 200


def test_login_wrong_password(client, seeded_user):
    r = client.post(
        "/login",
        data={"email": "u@x.com", "password": "bad"},
        follow_redirects=False,
    )
    assert r.status_code == 401


def test_duplicate_email_rejected(client, seeded_user):
    r = client.post(
        "/register",
        data={"email": "u@x.com", "password": "pw123456"},
        follow_redirects=False,
    )
    assert r.status_code == 400


def test_register_rejects_password_longer_than_72_bytes(client):
    r = client.post(
        "/register",
        data={"email": "long@x.com", "password": "x" * 100},
        follow_redirects=False,
    )
    assert r.status_code == 400


def test_console_requires_login(client):
    r = client.get("/console", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
