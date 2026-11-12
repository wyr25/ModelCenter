import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import Base, SessionLocal, engine
from .models import Model, ModelRoute, UpstreamChannel, User
from .security import hash_password


def seed(db: Session) -> None:
    settings = get_settings()

    admin = db.scalar(select(User).where(User.email == settings.admin_email))
    if admin is None:
        admin_password = settings.admin_password
        if admin_password in ("", "admin123456", "replace-me"):
            admin_password = secrets.token_urlsafe(16)
            print(f"generated admin password: {admin_password}")
        admin = User(
            email=settings.admin_email,
            password_hash=hash_password(admin_password),
            display_name="平台管理员",
            role="admin",
        )
        db.add(admin)
        db.flush()
    else:
        admin.role = "admin"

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
            plan_type="按量 API",
            priority=0,
        )
        db.add(deepseek)
        db.flush()
    else:
        deepseek.provider = "deepseek"
        deepseek.base_url = settings.deepseek_base_url
        deepseek.api_key_env = "DEEPSEEK_API_KEY"
        deepseek.protocol = "openai"
        deepseek.plan_type = "按量 API"
        deepseek.priority = 0

    glm = db.scalar(select(UpstreamChannel).where(UpstreamChannel.name == "glm"))
    if glm is None:
        glm = UpstreamChannel(
            name="glm",
            provider="glm",
            base_url=settings.glm_base_url,
            api_key_env="GLM_API_KEY",
            protocol="openai",
            plan_type="Coding Plan",
            priority=1,
        )
        db.add(glm)
        db.flush()
    else:
        glm.provider = "glm"
        glm.base_url = settings.glm_base_url
        glm.api_key_env = "GLM_API_KEY"
        glm.protocol = "openai"
        glm.plan_type = "Coding Plan"
        glm.priority = 1

    fast = db.scalar(select(Model).where(Model.public_name == "mc-fast"))
    if fast is None:
        fast = Model(
            public_name="mc-fast",
            display_name="快速对话",
            description="日常代码、对话和工具调用的默认选择。",
            scenario="代码补全、日常问答、轻量 Agent",
            protocol="openai",
            protocols="chat,responses,messages,dashscope",
            input_price_micros_per_1m=3_000_000,
            output_price_micros_per_1m=12_000_000,
            context_window=64_000,
            rpm_limit=120,
            tpm_limit=200_000,
        )
        db.add(fast)
        db.flush()
    else:
        fast.display_name = "快速对话"
        fast.description = "日常代码、对话和工具调用的默认选择。"
        fast.scenario = "代码补全、日常问答、轻量 Agent"
        fast.protocol = "openai"
        fast.protocols = "chat,responses,messages,dashscope"
        fast.input_price_micros_per_1m = 3_000_000
        fast.output_price_micros_per_1m = 12_000_000
        fast.context_window = 64_000
        fast.rpm_limit = 120
        fast.tpm_limit = 200_000

    reason = db.scalar(select(Model).where(Model.public_name == "mc-reason"))
    if reason is None:
        reason = Model(
            public_name="mc-reason",
            display_name="深度推理",
            description="复杂推理、长链路任务和难题拆解。",
            scenario="复杂推理、数学、长任务规划",
            protocol="openai",
            protocols="chat,responses,messages,dashscope",
            input_price_micros_per_1m=6_000_000,
            output_price_micros_per_1m=24_000_000,
            context_window=64_000,
            rpm_limit=60,
            tpm_limit=120_000,
        )
        db.add(reason)
        db.flush()
    else:
        reason.display_name = "深度推理"
        reason.description = "复杂推理、长链路任务和难题拆解。"
        reason.scenario="复杂推理、数学、长任务规划"
        reason.protocol = "openai"
        reason.protocols = "chat,responses,messages,dashscope"
        reason.input_price_micros_per_1m = 6_000_000
        reason.output_price_micros_per_1m = 24_000_000
        reason.context_window = 64_000
        reason.rpm_limit = 60
        reason.tpm_limit = 120_000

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
