import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import Base, SessionLocal, engine
from .models import Model, ModelRoute, UpstreamChannel, User
from .security import hash_password

_BAILIAN_MODELS = (
    # public_name, display_name, upstream_model_name, description, scenario,
    # input_price, output_price, context_window, rpm_limit, tpm_limit
    (
        "mc-qwen4-max",
        "千问4 Max",
        "qwen4-max",
        "通义千问新一代旗舰多模态模型，适合复杂推理、编程与智能体任务。",
        "复杂推理、编程开发、前端设计、复杂智能体",
        15_000_000,
        60_000_000,
        1_000_000,
        60,
        120_000,
    ),
    (
        "mc-qwen3.8-max",
        "千问3.8 Max",
        "qwen3.8-max",
        "通义千问 3.8 旗舰，百万上下文，适合工程级项目与长程任务。",
        "工程级项目、长程自主开发、多工具调度",
        10_000_000,
        40_000_000,
        1_000_000,
        60,
        120_000,
    ),
    (
        "mc-qwen3.8-flash",
        "千问3.8 Flash",
        "qwen3.8-flash",
        "通义千问 3.8 轻量高速档，百万上下文，兼顾效果与响应速度。",
        "日常问答、代码辅助、智能体协作",
        2_000_000,
        8_000_000,
        1_000_000,
        120,
        200_000,
    ),
    (
        "mc-glm-5.4",
        "GLM-5.4",
        "glm-5.4",
        "智谱新一代旗舰模型，支持百万上下文与 128K 输出。",
        "编程开发、长程复杂任务、视频/游戏/3D 场景",
        8_000_000,
        32_000_000,
        1_000_000,
        60,
        120_000,
    ),
    (
        "mc-deepseek-v4-pro",
        "DeepSeek V4 Pro",
        "deepseek-v4-pro",
        "DeepSeek V4 Pro，原生百万上下文，擅长数学推理与专业代码。",
        "数学逻辑、复杂推理、专业代码、深度研究",
        6_000_000,
        24_000_000,
        1_000_000,
        60,
        120_000,
    ),
    (
        "mc-deepseek-v4.1-flash",
        "DeepSeek V4.1 Flash",
        "deepseek-v4.1-flash-1214",
        "DeepSeek V4.1 Flash-1214，1M 上下文，强化长程任务与电脑操作能力。",
        "长程智能体、并行工具调用、Computer Use、性价比场景",
        1_000_000,
        4_000_000,
        1_000_000,
        120,
        200_000,
    ),
)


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

    bailian = db.scalar(
        select(UpstreamChannel).where(UpstreamChannel.name == "bailian")
    )
    if bailian is None:
        bailian = UpstreamChannel(
            name="bailian",
            provider="bailian",
            base_url=settings.bailian_base_url,
            api_key_env="BAILIAN_API_KEY",
            protocol="openai",
            plan_type="Token Plan",
            priority=2,
        )
        db.add(bailian)
        db.flush()
    else:
        bailian.provider = "bailian"
        bailian.base_url = settings.bailian_base_url
        bailian.api_key_env = "BAILIAN_API_KEY"
        bailian.protocol = "openai"
        bailian.plan_type = "Token Plan"
        bailian.priority = 2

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

    for row in _BAILIAN_MODELS:
        (
            public_name,
            display_name,
            upstream_model_name,
            description,
            scenario,
            input_price,
            output_price,
            context_window,
            rpm_limit,
            tpm_limit,
        ) = row
        model = db.scalar(
            select(Model).where(Model.public_name == public_name)
        )
        if model is None:
            model = Model(
                public_name=public_name,
                display_name=display_name,
                input_price_micros_per_1m=input_price,
                output_price_micros_per_1m=output_price,
            )
            db.add(model)
            db.flush()
        model.display_name = display_name
        model.description = description
        model.scenario = scenario
        model.protocol = "openai"
        model.protocols = "chat,responses,messages,dashscope"
        model.input_price_micros_per_1m = input_price
        model.output_price_micros_per_1m = output_price
        model.context_window = context_window
        model.rpm_limit = rpm_limit
        model.tpm_limit = tpm_limit
        model.status = "active"
        _ensure_route(db, model, bailian, upstream_model_name, 0, 0, 0)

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
