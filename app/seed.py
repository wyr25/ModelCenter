from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import Base, SessionLocal, engine
from .models import Model, ModelRoute, Project, UpstreamChannel, User
from .security import hash_password


def seed(db: Session) -> None:
    settings = get_settings()

    admin = db.scalar(select(User).where(User.email == settings.admin_email))
    if admin is None:
        admin = User(
            email=settings.admin_email,
            password_hash=hash_password(settings.admin_password),
            display_name="平台管理员",
            role="admin",
        )
        db.add(admin)
        db.flush()
    else:
        admin.role = "admin"

    demo = db.scalar(select(User).where(User.email == "demo@modelcenter.local"))
    if demo is None:
        demo = User(
            email="demo@modelcenter.local",
            password_hash=hash_password("demo123456"),
            display_name="演示用户",
        )
        db.add(demo)
        db.flush()

    demo_project = db.scalar(
        select(Project).where(
            Project.user_id == demo.id, Project.name == "演示项目"
        )
    )
    if demo_project is None:
        db.add(Project(user_id=demo.id, name="演示项目"))
        db.flush()

    deepseek = db.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "deepseek")
    )
    if deepseek is None:
        deepseek = UpstreamChannel(
            name="deepseek",
            provider="deepseek",
            base_url=settings.deepseek_base_url,
            api_key_env="DEEPSEEK_API_KEY",
            protocol="openai",
            priority=0,
        )
        db.add(deepseek)
        db.flush()

    glm = db.scalar(select(UpstreamChannel).where(UpstreamChannel.name == "glm"))
    if glm is None:
        glm = UpstreamChannel(
            name="glm",
            provider="glm",
            base_url=settings.glm_base_url,
            api_key_env="GLM_API_KEY",
            protocol="openai",
            priority=1,
        )
        db.add(glm)
        db.flush()

    fast = db.scalar(select(Model).where(Model.public_name == "mc-fast"))
    if fast is None:
        fast = Model(
            public_name="mc-fast",
            display_name="快速对话",
            description="日常代码、对话和工具调用的默认选择。",
            scenario="代码补全、日常问答、轻量 Agent",
            protocol="openai",
            input_price_micros_per_1m=3_000_000,
            output_price_micros_per_1m=12_000_000,
            context_window=64_000,
        )
        db.add(fast)
        db.flush()

    reason = db.scalar(select(Model).where(Model.public_name == "mc-reason"))
    if reason is None:
        reason = Model(
            public_name="mc-reason",
            display_name="深度推理",
            description="复杂推理、长链路任务和难题拆解。",
            scenario="复杂推理、数学、长任务规划",
            protocol="openai",
            input_price_micros_per_1m=6_000_000,
            output_price_micros_per_1m=24_000_000,
            context_window=64_000,
        )
        db.add(reason)
        db.flush()

    _ensure_route(db, fast, deepseek, "deepseek-chat", 0, 2_000_000, 8_000_000)
    _ensure_route(db, fast, glm, "glm-4-flash", 1, 0, 0)
    _ensure_route(
        db, reason, deepseek, "deepseek-reasoner", 0, 4_000_000, 16_000_000
    )

    db.commit()


def _ensure_route(
    db: Session,
    model: Model,
    channel: UpstreamChannel,
    upstream_model_name: str,
    priority: int,
    input_cost_micros_per_1m: int,
    output_cost_micros_per_1m: int,
) -> None:
    route = db.scalar(
        select(ModelRoute).where(
            ModelRoute.model_id == model.id,
            ModelRoute.channel_id == channel.id,
            ModelRoute.upstream_model_name == upstream_model_name,
        )
    )
    if route is None:
        db.add(
            ModelRoute(
                model_id=model.id,
                channel_id=channel.id,
                upstream_model_name=upstream_model_name,
                priority=priority,
                input_cost_micros_per_1m=input_cost_micros_per_1m,
                output_cost_micros_per_1m=output_cost_micros_per_1m,
            )
        )
    else:
        route.priority = priority
        route.input_cost_micros_per_1m = input_cost_micros_per_1m
        route.output_cost_micros_per_1m = output_cost_micros_per_1m
        route.status = "active"


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed(db)
    print("seed ok")


if __name__ == "__main__":
    main()
