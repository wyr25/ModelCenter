from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(80), default="")
    role: Mapped[str] = mapped_column(String(20), default="user")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    projects: Mapped[list["Project"]] = relationship(back_populates="user")


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    credit_limit_micros: Mapped[int] = mapped_column(default=10_000_000)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    user: Mapped["User"] = relationship(back_populates="projects")
    api_keys: Mapped[list["ApiKey"]] = relationship(back_populates="project")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    key_prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rpm_limit: Mapped[int] = mapped_column(default=60)
    tpm_limit: Mapped[int] = mapped_column(default=100_000)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    project: Mapped["Project"] = relationship(back_populates="api_keys")


class UpstreamChannel(Base):
    __tablename__ = "upstream_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(40))
    base_url: Mapped[str] = mapped_column(String(255))
    api_key_env: Mapped[str] = mapped_column(String(80))
    protocol: Mapped[str] = mapped_column(String(20), default="openai")
    plan_type: Mapped[str] = mapped_column(
        String(40), default="按量 API"
    )
    rpm_limit: Mapped[int] = mapped_column(default=60)
    tpm_limit: Mapped[int] = mapped_column(default=100_000)
    monthly_quota_micros: Mapped[int] = mapped_column(default=0)
    priority: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")
    failure_count: Mapped[int] = mapped_column(default=0)
    disabled_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    routes: Mapped[list["ModelRoute"]] = relationship(back_populates="channel")


class Model(Base):
    __tablename__ = "models"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_name: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    scenario: Mapped[str] = mapped_column(String(255), default="")
    protocol: Mapped[str] = mapped_column(String(20), default="openai")
    protocols: Mapped[str] = mapped_column(
        String(120), default="chat,responses,messages,dashscope"
    )
    input_price_micros_per_1m: Mapped[int] = mapped_column()
    output_price_micros_per_1m: Mapped[int] = mapped_column()
    context_window: Mapped[int] = mapped_column(default=0)
    rpm_limit: Mapped[int] = mapped_column(default=60)
    tpm_limit: Mapped[int] = mapped_column(default=100_000)
    monthly_quota_micros: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    routes: Mapped[list["ModelRoute"]] = relationship(back_populates="model")


class ModelRoute(Base):
    __tablename__ = "model_routes"
    __table_args__ = (
        UniqueConstraint(
            "model_id", "channel_id", "upstream_model_name", name="uq_model_route"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id"), index=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("upstream_channels.id"), index=True
    )
    upstream_model_name: Mapped[str] = mapped_column(String(80))
    input_cost_micros_per_1m: Mapped[int] = mapped_column(default=0)
    output_cost_micros_per_1m: Mapped[int] = mapped_column(default=0)
    priority: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default="active")

    model: Mapped["Model"] = relationship(back_populates="routes")
    channel: Mapped["UpstreamChannel"] = relationship(back_populates="routes")


class UsageLog(Base):
    __tablename__ = "usage_logs"
    __table_args__ = (
        Index("ix_usage_user_created", "user_id", "created_at"),
        Index("ix_usage_model_created", "model_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    api_key_id: Mapped[int] = mapped_column(ForeignKey("api_keys.id"), index=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id"), index=True)
    channel_id: Mapped[int | None] = mapped_column(
        ForeignKey("upstream_channels.id"), nullable=True
    )
    protocol: Mapped[str] = mapped_column(String(20), default="openai")
    upstream_model_name: Mapped[str | None] = mapped_column(
        String(80), nullable=True
    )
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    total_tokens: Mapped[int] = mapped_column(default=0)
    input_price_micros_per_1m: Mapped[int] = mapped_column(default=0)
    output_price_micros_per_1m: Mapped[int] = mapped_column(default=0)
    input_cost_micros_per_1m: Mapped[int] = mapped_column(default=0)
    output_cost_micros_per_1m: Mapped[int] = mapped_column(default=0)
    cost_micros: Mapped[int] = mapped_column(default=0)
    price_micros: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20))
    http_status: Mapped[int] = mapped_column(default=200)
    latency_ms: Mapped[int] = mapped_column(default=0)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    model: Mapped["Model"] = relationship()
    channel: Mapped["UpstreamChannel | None"] = relationship()
