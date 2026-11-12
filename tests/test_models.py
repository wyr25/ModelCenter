from app.models import ApiKey, Model, ModelRoute, Project, UpstreamChannel, UsageLog, User


def test_user_project_and_key_are_linked(db_session):
    user = User(email="a@b.c", password_hash="x")
    db_session.add(user)
    db_session.commit()

    project = Project(user_id=user.id, name="demo")
    db_session.add(project)
    db_session.commit()

    key = ApiKey(
        project_id=project.id,
        name="default",
        key_prefix="mc_live_ab12",
        key_hash="a" * 64,
    )
    db_session.add(key)
    db_session.commit()

    assert key.project.user.email == "a@b.c"
    assert user.projects[0].api_keys[0].name == "default"


def test_model_route_links_model_to_channel(db_session):
    channel = UpstreamChannel(
        name="deepseek",
        provider="deepseek",
        base_url="https://api.deepseek.com",
        api_key_env="DEEPSEEK_API_KEY",
    )
    model = Model(
        public_name="mc-fast",
        display_name="Fast",
        input_price_micros_per_1m=3_000_000,
        output_price_micros_per_1m=12_000_000,
        context_window=64_000,
    )
    db_session.add_all([channel, model])
    db_session.commit()

    route = ModelRoute(
        model_id=model.id,
        channel_id=channel.id,
        upstream_model_name="deepseek-chat",
        input_cost_micros_per_1m=2_000_000,
        output_cost_micros_per_1m=8_000_000,
    )
    db_session.add(route)
    db_session.commit()

    assert route.model.public_name == "mc-fast"
    assert route.channel.name == "deepseek"


def test_usage_log_stores_tokens_and_money(db_session):
    user = User(email="u@x.com", password_hash="x")
    project = Project(user=user, name="p")
    key = ApiKey(
        project=project,
        name="k",
        key_prefix="mc_live_ab12",
        key_hash="b" * 64,
    )
    model = Model(
        public_name="mc-fast",
        display_name="Fast",
        input_price_micros_per_1m=3_000_000,
        output_price_micros_per_1m=12_000_000,
        context_window=64_000,
    )
    db_session.add_all([user, project, key, model])
    db_session.commit()

    log = UsageLog(
        request_id="req_1",
        user_id=user.id,
        project_id=project.id,
        api_key_id=key.id,
        model_id=model.id,
        protocol="openai",
        input_tokens=1_000,
        output_tokens=2_000,
        total_tokens=3_000,
        cost_micros=18_000,
        price_micros=27_000,
        status="success",
        http_status=200,
        latency_ms=120,
    )
    db_session.add(log)
    db_session.commit()

    assert log.total_tokens == 3_000
    assert log.price_micros == 27_000
    assert log.model.public_name == "mc-fast"
