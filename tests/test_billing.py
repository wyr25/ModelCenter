from datetime import datetime, timezone

from sqlalchemy import select

from app.billing import summarize_month
from app.models import ApiKey, Model, Project, UsageLog, User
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


def _make_log(
    db,
    user,
    project,
    key,
    model,
    *,
    request_id,
    input_tokens,
    output_tokens,
    cost_micros,
    price_micros,
    created_at,
):
    log = UsageLog(
        request_id=request_id,
        user_id=user.id,
        project_id=project.id,
        api_key_id=key.id,
        model_id=model.id,
        protocol="openai",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=input_tokens + output_tokens,
        cost_micros=cost_micros,
        price_micros=price_micros,
        status="success",
        http_status=200,
        latency_ms=10,
        created_at=created_at,
    )
    db.add(log)
    db.commit()
    return log


def test_summarize_month_aggregates_by_model(
    db_session, seeded_user, user_project
):
    seed(db_session)
    fast = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    reason = db_session.scalar(
        select(Model).where(Model.public_name == "mc-reason")
    )
    key = _make_key(db_session, user_project, "bill")

    _make_log(
        db_session,
        seeded_user,
        user_project,
        key,
        fast,
        request_id="req-fast",
        input_tokens=100,
        output_tokens=200,
        cost_micros=1_000,
        price_micros=2_000,
        created_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )
    _make_log(
        db_session,
        seeded_user,
        user_project,
        key,
        reason,
        request_id="req-reason",
        input_tokens=50,
        output_tokens=50,
        cost_micros=500,
        price_micros=1_500,
        created_at=datetime(2026, 11, 6, tzinfo=timezone.utc),
    )
    _make_log(
        db_session,
        seeded_user,
        user_project,
        key,
        fast,
        request_id="req-dec",
        input_tokens=10,
        output_tokens=10,
        cost_micros=9_000,
        price_micros=9_999,
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    summary = summarize_month(db_session, user_project.id, 2026, 11)

    assert summary["month"] == "2026-11"
    assert summary["requests"] == 2
    assert summary["input_tokens"] == 150
    assert summary["output_tokens"] == 250
    assert summary["cost_micros"] == 1_500
    assert summary["price_micros"] == 3_500
    assert summary["gross_margin_micros"] == 2_000

    by_model = {row["model"]: row for row in summary["by_model"]}
    assert by_model["mc-fast"]["requests"] == 1
    assert by_model["mc-fast"]["gross_margin_micros"] == 1_000
    assert by_model["mc-reason"]["gross_margin_micros"] == 1_000


def test_billing_summary_route_returns_json(
    client, logged_in, seeded_user, user_project, db_session
):
    seed(db_session)
    fast = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    key = _make_key(db_session, user_project, "bill")
    _make_log(
        db_session,
        seeded_user,
        user_project,
        key,
        fast,
        request_id="req-fast",
        input_tokens=100,
        output_tokens=200,
        cost_micros=1_000,
        price_micros=2_000,
        created_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )

    r = client.get("/console/api/billing/summary?month=2026-11")
    assert r.status_code == 200
    body = r.json()
    assert body["month"] == "2026-11"
    assert body["requests"] == 1
    assert body["price_micros"] == 2_000


def test_billing_summary_hides_cost_from_regular_user(
    client, logged_in, seeded_user, user_project, db_session
):
    seed(db_session)
    fast = db_session.scalar(
        select(Model).where(Model.public_name == "mc-fast")
    )
    key = _make_key(db_session, user_project, "bill")
    _make_log(
        db_session,
        seeded_user,
        user_project,
        key,
        fast,
        request_id="req-fast",
        input_tokens=100,
        output_tokens=200,
        cost_micros=1_000,
        price_micros=2_000,
        created_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )

    r = client.get("/console/api/billing/summary?month=2026-11")
    assert r.status_code == 200
    body = r.json()
    assert "cost_micros" not in body
    assert "gross_margin_micros" not in body
    assert "cost_micros" not in body["by_model"][0]


def test_billing_summary_rejects_other_project(
    client, logged_in, db_session
):
    other = User(email="other@x.com", password_hash="x")
    db_session.add(other)
    db_session.commit()
    project = Project(user_id=other.id, name="other")
    db_session.add(project)
    db_session.commit()

    r = client.get(
        f"/console/api/billing/summary?project_id={project.id}"
    )
    assert r.status_code == 404


def test_billing_summary_requires_login(client):
    r = client.get(
        "/console/api/billing/summary", follow_redirects=False
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
