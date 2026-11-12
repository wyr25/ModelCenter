from app.seed import seed


def test_admin_requires_login(client):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_admin_requires_admin_role(client, logged_in, db_session):
    seed(db_session)
    r = client.get("/admin")
    assert r.status_code == 403


def test_admin_page_shows_pools(client, admin_logged_in, db_session):
    seed(db_session)
    r = client.get("/admin")
    assert r.status_code == 200
    assert "渠道池" in r.text
    assert "模型池" in r.text
    assert "按来源" in r.text
    assert "按用户" in r.text
    assert "异常调用" in r.text


def test_billing_page_for_user(client, logged_in, db_session):
    seed(db_session)
    r = client.get("/console/billing")
    assert r.status_code == 200
    assert "本月账单" in r.text
    assert "按模型" in r.text
