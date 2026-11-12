import json
import uuid

from sqlalchemy.orm import Session

from ..deps import ApiKeyContext
from ..models import Model, UsageLog, utcnow
from .upstream import RouteCandidate


def extract_usage(body: dict | None) -> tuple[int, int]:
    if not body:
        return 0, 0
    usage = body.get("usage") or {}
    input_tokens = usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0
    output_tokens = (
        usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
    )
    return int(input_tokens), int(output_tokens)


def parse_sse_usage(
    chunk: bytes, input_tokens: int, output_tokens: int
) -> tuple[int, int]:
    text = chunk.decode("utf-8", "ignore")
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            obj = json.loads(data)
        except json.JSONDecodeError:
            continue
        usage = obj.get("usage")
        if not usage:
            continue
        input_tokens = int(
            usage.get(
                "prompt_tokens",
                usage.get("input_tokens", input_tokens),
            )
            or input_tokens
        )
        output_tokens = int(
            usage.get(
                "completion_tokens",
                usage.get("output_tokens", output_tokens),
            )
            or output_tokens
        )
    return input_tokens, output_tokens


def micros_for(tokens: int, price_micros_per_1m: int) -> int:
    return (tokens * price_micros_per_1m + 500_000) // 1_000_000


def compute_cost_and_price(
    input_tokens: int,
    output_tokens: int,
    route: RouteCandidate,
    model: Model,
) -> tuple[int, int]:
    cost = micros_for(
        input_tokens, route.input_cost_micros_per_1m
    ) + micros_for(output_tokens, route.output_cost_micros_per_1m)
    price = micros_for(
        input_tokens, model.input_price_micros_per_1m
    ) + micros_for(output_tokens, model.output_price_micros_per_1m)
    return cost, price


def record_usage(
    db: Session,
    ctx: ApiKeyContext,
    route: RouteCandidate | None,
    model: Model,
    input_tokens: int,
    output_tokens: int,
    status: str,
    http_status: int,
    latency_ms: int,
    error_code: str | None = None,
    error_message: str | None = None,
    protocol: str | None = None,
) -> UsageLog:
    if status == "success" and route is not None:
        cost_micros, price_micros = compute_cost_and_price(
            input_tokens, output_tokens, route, model
        )
    else:
        cost_micros, price_micros = 0, 0

    succeeded = status == "success"
    input_price = (
        model.input_price_micros_per_1m if succeeded else 0
    )
    output_price = (
        model.output_price_micros_per_1m if succeeded else 0
    )
    input_cost = (
        route.input_cost_micros_per_1m
        if succeeded and route is not None
        else 0
    )
    output_cost = (
        route.output_cost_micros_per_1m
        if succeeded and route is not None
        else 0
    )
    log = UsageLog(
        request_id=uuid.uuid4().hex,
        user_id=ctx.user.id,
        project_id=ctx.project.id,
        api_key_id=ctx.api_key.id,
        model_id=model.id,
        channel_id=route.channel_id if route else None,
        protocol=(
            protocol
            or (route.protocol if route else model.protocol)
        ),
        upstream_model_name=route.upstream_model if route else None,
        input_tokens=input_tokens if succeeded else 0,
        output_tokens=output_tokens if succeeded else 0,
        total_tokens=(input_tokens + output_tokens) if succeeded else 0,
        input_price_micros_per_1m=input_price,
        output_price_micros_per_1m=output_price,
        input_cost_micros_per_1m=input_cost,
        output_cost_micros_per_1m=output_cost,
        cost_micros=cost_micros,
        price_micros=price_micros,
        status=status,
        http_status=http_status,
        latency_ms=latency_ms,
        error_code=error_code,
        error_message=error_message[:500] if error_message else None,
    )
    db.add(log)
    ctx.api_key.last_used_at = utcnow()
    db.commit()
    db.refresh(log)
    return log
