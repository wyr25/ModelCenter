import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Model, ModelRoute, UpstreamChannel, utcnow
from ..rate_limit import limiter
from .quota import channel_spend_micros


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


RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_FAILURES = 3
DISABLE_SECONDS = 60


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
        if (
            channel.monthly_quota_micros > 0
            and channel_spend_micros(db, channel.id, now)
            >= channel.monthly_quota_micros
        ):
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


def _model_exists(db: Session, public_model: str) -> bool:
    return (
        db.scalar(
            select(Model.id).where(
                Model.public_name == public_model,
                Model.status == "active",
            )
        )
        is not None
    )


def resolve_upstream_key(env_name: str) -> str:
    value = os.environ.get(env_name, "")
    if value:
        return value
    settings = get_settings()
    return {
        "DEEPSEEK_API_KEY": settings.deepseek_api_key,
        "GLM_API_KEY": settings.glm_api_key,
        "BAILIAN_API_KEY": settings.bailian_api_key,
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


def _record_failure(db: Session, route: RouteCandidate) -> None:
    channel = db.get(UpstreamChannel, route.channel_id)
    if channel is None:
        return
    channel.failure_count += 1
    if channel.failure_count >= MAX_FAILURES:
        channel.disabled_until = utcnow() + timedelta(seconds=DISABLE_SECONDS)
    db.commit()


def _record_success(db: Session, route: RouteCandidate) -> None:
    channel = db.get(UpstreamChannel, route.channel_id)
    if channel is None:
        return
    if channel.failure_count:
        channel.failure_count = 0
        channel.disabled_until = None
        db.commit()


async def forward_chat_nonstream(
    db: Session, public_model: str, payload: dict
) -> UpstreamResult:
    routes = select_routes(db, public_model)
    if not routes:
        if _model_exists(db, public_model):
            return UpstreamResult(
                ok=False,
                status_code=502,
                body=None,
                route=None,
                latency_ms=0,
                error_code="upstream_unavailable",
                error_message="所有上游渠道均不可用或额度已用完",
            )
        return UpstreamResult(
            ok=False,
            status_code=404,
            body=None,
            route=None,
            latency_ms=0,
            error_code="model_not_found",
            error_message=f"模型 {public_model} 不存在或不可用",
        )

    started = time.perf_counter()
    last_route: RouteCandidate | None = None
    last_error_message = "所有上游渠道均不可用"

    for route in routes:
        last_route = route
        upstream_payload = dict(payload)
        upstream_payload["model"] = route.upstream_model

        channel_limit = limiter.consume(
            f"channel_rpm:{route.channel_id}",
            1,
            route.channel_rpm_limit,
            60,
        )
        if not channel_limit.allowed:
            last_error_message = f"渠道 {route.channel_name} RPM 已满"
            continue

        try:
            response = await send_chat_completion(route, upstream_payload)
        except (UpstreamConfigError, httpx.HTTPError) as exc:
            _record_failure(db, route)
            last_error_message = str(exc)
            continue

        if response.status_code in RETRYABLE_STATUS:
            _record_failure(db, route)
            last_error_message = response.text[:500]
            continue

        if response.status_code >= 400:
            latency_ms = int((time.perf_counter() - started) * 1000)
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
            _record_failure(db, route)
            last_error_message = "上游返回了非 JSON 响应"
            continue

        _record_success(db, route)
        body["model"] = public_model
        latency_ms = int((time.perf_counter() - started) * 1000)
        return UpstreamResult(
            ok=True,
            status_code=200,
            body=body,
            route=route,
            latency_ms=latency_ms,
        )

    latency_ms = int((time.perf_counter() - started) * 1000)
    return UpstreamResult(
        ok=False,
        status_code=502,
        body=None,
        route=last_route,
        latency_ms=latency_ms,
        error_code="upstream_unavailable",
        error_message=f"所有上游渠道均不可用：{last_error_message}",
    )


@dataclass
class StreamEvent:
    route: RouteCandidate | None = None
    data: bytes | None = None
    error_code: str | None = None
    error_message: str | None = None
    done: bool = False


async def stream_with_failover(
    db: Session, public_model: str, payload: dict
) -> AsyncIterator[StreamEvent]:
    routes = select_routes(db, public_model)
    if not routes:
        if _model_exists(db, public_model):
            yield StreamEvent(
                error_code="upstream_unavailable",
                error_message="所有上游渠道均不可用或额度已用完",
                done=True,
            )
        else:
            yield StreamEvent(
                error_code="model_not_found",
                error_message=f"模型 {public_model} 不存在或不可用",
                done=True,
            )
        return

    settings = get_settings()
    for route in routes:
        upstream_payload = dict(payload)
        upstream_payload["model"] = route.upstream_model
        api_key = resolve_upstream_key(route.api_key_env)
        if not api_key:
            _record_failure(db, route)
            continue

        channel_limit = limiter.consume(
            f"channel_rpm:{route.channel_id}",
            1,
            route.channel_rpm_limit,
            60,
        )
        if not channel_limit.allowed:
            continue

        url = f"{route.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        committed = False
        try:
            async with httpx.AsyncClient(
                timeout=settings.upstream_timeout_seconds
            ) as client:
                async with client.stream(
                    "POST", url, json=upstream_payload, headers=headers
                ) as response:
                    if response.status_code in RETRYABLE_STATUS:
                        await response.aread()
                        _record_failure(db, route)
                        continue

                    if response.status_code >= 400:
                        body = await response.aread()
                        yield StreamEvent(
                            route=route,
                            error_code="upstream_error",
                            error_message=body.decode(
                                "utf-8", "replace"
                            )[:500],
                            done=True,
                        )
                        return

                    _record_success(db, route)
                    async for chunk in response.aiter_bytes():
                        committed = True
                        yield StreamEvent(route=route, data=chunk)
                    yield StreamEvent(route=route, done=True)
                    return
        except httpx.HTTPError:
            _record_failure(db, route)
            if committed:
                yield StreamEvent(
                    route=route,
                    error_code="upstream_error",
                    error_message="流式上游中断",
                    done=True,
                )
                return
            continue

    yield StreamEvent(
        error_code="upstream_unavailable",
        error_message="所有上游渠道均不可用",
        done=True,
    )
