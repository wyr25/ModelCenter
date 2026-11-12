import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Model, ModelRoute, UpstreamChannel, utcnow


@dataclass(frozen=True)
class RouteCandidate:
    route_id: int
    channel_id: int
    channel_name: str
    base_url: str
    api_key_env: str
    protocol: str
    upstream_model: str
    input_cost_micros_per_1m: int
    output_cost_micros_per_1m: int
    channel_rpm_limit: int
    channel_tpm_limit: int


@dataclass
class UpstreamResult:
    ok: bool
    status_code: int
    body: dict | None
    route: RouteCandidate | None
    latency_ms: int
    error_code: str | None = None
    error_message: str | None = None


class UpstreamConfigError(Exception):
    pass


def _is_disabled(channel: UpstreamChannel, now: datetime) -> bool:
    if channel.disabled_until is None:
        return False
    disabled_until = channel.disabled_until
    if disabled_until.tzinfo is None:
        disabled_until = disabled_until.replace(tzinfo=timezone.utc)
    return disabled_until > now


def select_routes(db: Session, public_model: str) -> list[RouteCandidate]:
    model = db.scalar(
        select(Model).where(
            Model.public_name == public_model, Model.status == "active"
        )
    )
    if model is None:
        return []

    now = utcnow()
    rows = db.execute(
        select(ModelRoute, UpstreamChannel)
        .join(UpstreamChannel, ModelRoute.channel_id == UpstreamChannel.id)
        .where(
            ModelRoute.model_id == model.id,
            ModelRoute.status == "active",
            UpstreamChannel.status == "active",
        )
        .order_by(
            ModelRoute.priority, UpstreamChannel.priority, ModelRoute.id
        )
    ).all()

    routes: list[RouteCandidate] = []
    for route, channel in rows:
        if _is_disabled(channel, now):
            continue
        routes.append(
            RouteCandidate(
                route_id=route.id,
                channel_id=channel.id,
                channel_name=channel.name,
                base_url=channel.base_url.rstrip("/"),
                api_key_env=channel.api_key_env,
                protocol=channel.protocol,
                upstream_model=route.upstream_model_name,
                input_cost_micros_per_1m=route.input_cost_micros_per_1m,
                output_cost_micros_per_1m=route.output_cost_micros_per_1m,
                channel_rpm_limit=channel.rpm_limit,
                channel_tpm_limit=channel.tpm_limit,
            )
        )
    return routes


def resolve_upstream_key(env_name: str) -> str:
    value = os.environ.get(env_name, "")
    if value:
        return value
    settings = get_settings()
    return {
        "DEEPSEEK_API_KEY": settings.deepseek_api_key,
        "GLM_API_KEY": settings.glm_api_key,
    }.get(env_name, "")


async def send_chat_completion(
    route: RouteCandidate, payload: dict
) -> httpx.Response:
    api_key = resolve_upstream_key(route.api_key_env)
    if not api_key:
        raise UpstreamConfigError(
            f"{route.api_key_env} 未配置，无法调用渠道 {route.channel_name}"
        )

    settings = get_settings()
    url = f"{route.base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(
        timeout=settings.upstream_timeout_seconds
    ) as client:
        return await client.post(url, json=payload, headers=headers)


async def forward_chat_nonstream(
    db: Session, public_model: str, payload: dict
) -> UpstreamResult:
    routes = select_routes(db, public_model)
    if not routes:
        return UpstreamResult(
            ok=False,
            status_code=404,
            body=None,
            route=None,
            latency_ms=0,
            error_code="model_not_found",
            error_message=f"模型 {public_model} 不存在或不可用",
        )

    route = routes[0]
    upstream_payload = dict(payload)
    upstream_payload["model"] = route.upstream_model

    started = time.perf_counter()
    try:
        response = await send_chat_completion(route, upstream_payload)
    except (UpstreamConfigError, httpx.HTTPError) as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        code = (
            "upstream_not_configured"
            if isinstance(exc, UpstreamConfigError)
            else "upstream_error"
        )
        return UpstreamResult(
            ok=False,
            status_code=502,
            body=None,
            route=route,
            latency_ms=latency_ms,
            error_code=code,
            error_message=str(exc),
        )

    latency_ms = int((time.perf_counter() - started) * 1000)

    if response.status_code >= 400:
        return UpstreamResult(
            ok=False,
            status_code=response.status_code,
            body=None,
            route=route,
            latency_ms=latency_ms,
            error_code="upstream_error",
            error_message=response.text[:500],
        )

    try:
        body = response.json()
    except ValueError:
        return UpstreamResult(
            ok=False,
            status_code=502,
            body=None,
            route=route,
            latency_ms=latency_ms,
            error_code="upstream_error",
            error_message="上游返回了非 JSON 响应",
        )

    body["model"] = public_model
    return UpstreamResult(
        ok=True,
        status_code=200,
        body=body,
        route=route,
        latency_ms=latency_ms,
    )
