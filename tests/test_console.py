from sqlalchemy import select

from app.models import (
    ApiKey,
    Model,
    Project,
    UpstreamChannel,
    UsageLog,
    User,
)
from app.seed import seed


def _make_key(db, project, name):
    key = ApiKey(
        project_id=project.id,
        name=name,
        key_prefix=f"mc_live_{name[:4]}",
        key_hash=(name * 64)[:64],
    )
    db.add(key)
    db.commit()
    return key


def _make_log(db, user, project, key, model, request_id, price_micros=1_000):
    log = UsageLog(
        request_id=request_id,
        user_id=user.id,
        project_id=project.id,
        api_key_id=key.id,
        model_id=model.id,
        protocol="openai",
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
        cost_micros=500,
        price_micros=price_micros,
        status="success",
        http_status=200,
        latency_ms=42,
    )
    db.add(log)
    db.commit()
    return log


def _make_other_user_with_log(db, model, request_id):
    other = User(email="other@x.com", password_hash="x")
    db.add(other)
    db.commit()
    project = Project(user_id=other.id, name="other")
    db.add(project)
    db.commit()
    key = _make_key(db, project, "other")
    _make_log(db, other, project, key, model, request_id)
    return other


def test_console_pages_require_login(client):
    for path in ["/console", "/console/usage", "/console/models"]:
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/login"


def test_console_shows_only_own_usage(
    client, logged_in, seeded_user, user_project, db_session
):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    key = _make_key(db_session, user_project, "own")
    _make_log(
        db_session, seeded_user, user_project, key, model, "req-own-0001"
    )
    _make_other_user_with_log(db_session, model, "req-other-0002")

    r = client.get("/console")
    assert r.status_code == 200
    assert "req-own-0001" in r.text
    assert "req-other-0002" not in r.text
    assert "0.001000" in r.text
    assert "3 步开始" in r.text
    assert "/console/playground" in r.text
    assert "http://testserver/v1" in r.text


def test_usage_page_filters_by_model(
    client, logged_in, seeded_user, user_project, db_session
):
    seed(db_session)
    fast = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    reason = db_session.scalar(
        select(Model).where(Model.public_name == "mc-reason")
    )
    key = _make_key(db_session, user_project, "own")
    _make_log(
        db_session, seeded_user, user_project, key, fast, "req-fast-0001"
    )
    _make_log(
        db_session, seeded_user, user_project, key, reason, "req-reason-0002"
    )

    r = client.get("/console/usage?model=mc-fast")
    assert r.status_code == 200
    assert "req-fast-0001" in r.text
    assert "req-reason-0002" not in r.text


def test_usage_page_hides_other_users_logs(
    client, logged_in, seeded_user, user_project, db_session
):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    key = _make_key(db_session, user_project, "own")
    _make_log(
        db_session, seeded_user, user_project, key, model, "req-own-0001"
    )
    _make_other_user_with_log(db_session, model, "req-other-0002")

    r = client.get("/console/usage")
    assert r.status_code == 200
    assert "req-own-0001" in r.text
    assert "req-other-0002" not in r.text


def test_catalog_shows_public_alias_and_upstream(client, db_session):
    seed(db_session)
    r = client.get("/")
    assert r.status_code == 200
    assert "mc-fast" in r.text
    assert "deepseek-chat" in r.text
    assert "glm-4-flash" in r.text
    assert "实际" in r.text
    assert "怎么开始" in r.text
    assert "Playground" in r.text


def test_catalog_renders_model_cards_with_trial_link(client, db_session):
    seed(db_session)
    r = client.get("/")
    assert r.status_code == 200
    assert 'class="model-card"' in r.text
    assert "快速档" in r.text
    assert "推理档" in r.text
    assert 'href="/console/playground?model=mc-fast"' in r.text
    assert 'href="/console/playground?model=mc-reason"' in r.text
    assert "在 Playground 试用" in r.text
    assert "64K" in r.text


def test_docs_page_uses_current_base_url(client):
    r = client.get("/docs/how-to")
    assert r.status_code == 200
    assert "http://testserver/v1" in r.text


def test_usage_page_shows_actual_channel_and_model(
    client, logged_in, seeded_user, user_project, db_session
):
    seed(db_session)
    model = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    channel = db_session.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    key = _make_key(db_session, user_project, "own")
    log = _make_log(
        db_session, seeded_user, user_project, key, model, "req-channel-1"
    )
    log.channel_id = channel.id
    log.upstream_model_name = "deepseek-chat"
    db_session.commit()

    r = client.get("/console/usage")
    assert r.status_code == 200
    assert "deepseek / deepseek-chat" in r.text

    r = client.get("/console")
    assert r.status_code == 200
    assert "deepseek / deepseek-chat" in r.text
