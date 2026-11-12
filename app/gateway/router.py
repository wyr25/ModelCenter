import json
import time

from fastapi import APIRouter, Body, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ApiKeyContext, get_api_key_context
from ..models import Model
from ..rate_limit import limiter
from ..schemas import OpenAIError
from .metering import extract_usage, parse_sse_usage, record_usage
from .protocols import ClaudeMessagesAdapter, ProtocolError
from .quota import month_spend_micros
from .upstream import forward_chat_nonstream, stream_with_failover

router = APIRouter(prefix="/v1", tags=["gateway"])


@router.get("/models")
def list_models(
    ctx: ApiKeyContext = Depends(get_api_key_context),
    db: Session = Depends(get_db),
):
    models = db.scalars(
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    return {
        "object": "list",
        "data": [
            {
                "id": m.public_name,
                "object": "model",
                "created": int(m.created_at.timestamp()) if m.created_at else 0,
                "owned_by": "modelcenter",
                "display_name": m.display_name,
                "context_window": m.context_window,
            }
            for m in models
        ],
    }


def _preflight(
    db: Session, ctx: ApiKeyContext, model_name: str
) -> tuple[Model, str]:
    model = db.scalar(select(Model).where(Model.public_name == model_name))
    if model is None:
        raise OpenAIError(
            message=f"模型 {model_name} 不存在或不可用。",
            code="model_not_found",
            status_code=404,
        )

    limit_result = limiter.consume(
        f"rpm:{ctx.api_key.id}", 1, ctx.api_key.rpm_limit, 60
    )
    if not limit_result.allowed:
        raise OpenAIError(
            message=(
                f"请求过于频繁，请在 {limit_result.reset_after_seconds} "
                "秒后重试。"
            ),
            code="rate_limit_exceeded",
            status_code=429,
            headers={"Retry-After": str(limit_result.reset_after_seconds)},
        )

    tpm_key = f"tpm:{ctx.api_key.id}"
    tpm_result = limiter.check(tpm_key, ctx.api_key.tpm_limit, 60)
    if not tpm_result.allowed:
        raise OpenAIError(
            message=(
                f"Token 配额已超限，请在 {tpm_result.reset_after_seconds} "
                "秒后重试。"
            ),
            code="rate_limit_exceeded",
            status_code=429,
            headers={"Retry-After": str(tpm_result.reset_after_seconds)},
        )

    if month_spend_micros(db, ctx.project.id) >= ctx.project.credit_limit_micros:
        raise OpenAIError(
            message="本月额度已用完，请下月再试或联系管理员提高额度。",
            code="insufficient_quota",
            status_code=402,
        )

    return model, tpm_key


@router.post("/chat/completions")
async def chat_completions(
    payload: dict = Body(...),
    ctx: ApiKeyContext = Depends(get_api_key_context),
    db: Session = Depends(get_db),
):
    model_name = payload.get("model")
    if not isinstance(model_name, str) or not model_name:
        raise OpenAIError(
            message="请求体缺少 model 字段。",
            code="invalid_request_error",
            status_code=400,
        )

    model, tpm_key = _preflight(db, ctx, model_name)

    if payload.get("stream"):
        return _streaming_response(
            db, ctx, model, model_name, payload, tpm_key
        )

    result = await forward_chat_nonstream(db, model_name, payload)
    if result.ok:
        input_tokens, output_tokens = extract_usage(result.body)
        limiter.consume(
            tpm_key,
            input_tokens + output_tokens,
            ctx.api_key.tpm_limit,
            60,
        )
        if result.route is not None:
            limiter.consume(
                f"channel_tpm:{result.route.channel_id}",
                input_tokens + output_tokens,
                result.route.channel_tpm_limit,
                60,
            )
        record_usage(
            db,
            ctx,
            result.route,
            model,
            input_tokens,
            output_tokens,
            status="success",
            http_status=200,
            latency_ms=result.latency_ms,
        )
    else:
        client_status = (
            result.status_code
            if 400 <= result.status_code < 500
            else 502
        )
        record_usage(
            db,
            ctx,
            result.route,
            model,
            0,
            0,
            status="error",
            http_status=client_status,
            latency_ms=result.latency_ms,
            error_code=result.error_code,
            error_message=result.error_message,
        )
        raise OpenAIError(
            message=result.error_message or "上游调用失败。",
            code=result.error_code or "upstream_error",
            status_code=client_status,
        )

    return result.body


def _streaming_response(
    db: Session,
    ctx: ApiKeyContext,
    model: Model,
    model_name: str,
    payload: dict,
    tpm_key: str,
) -> StreamingResponse:
    stream_payload = dict(payload)
    raw_options = stream_payload.get("stream_options")
    if raw_options is not None and not isinstance(raw_options, dict):
        raise OpenAIError(
            message="stream_options 必须是对象。",
            code="invalid_request_error",
            status_code=400,
        )
    stream_options = dict(raw_options or {})
    stream_options["include_usage"] = True
    stream_payload["stream_options"] = stream_options

    async def generate():
        input_tokens = 0
        output_tokens = 0
        used_route = None
        error_code = None
        error_message = None
        recorded = False
        started = time.perf_counter()
        buffer = b""

        try:
            async for event in stream_with_failover(
                db, model_name, stream_payload
            ):
                if event.route is not None:
                    used_route = event.route
                if event.data:
                    yield event.data
                    buffer += event.data
                    while b"\n\n" in buffer:
                        raw_event, buffer = buffer.split(b"\n\n", 1)
                        input_tokens, output_tokens = parse_sse_usage(
                            raw_event + b"\n\n",
                            input_tokens,
                            output_tokens,
                        )
                if event.error_code:
                    error_code = event.error_code
                    error_message = event.error_message
                    error_body = json.dumps(
                        {
                            "error": {
                                "message": error_message
                                or "上游调用失败。",
                                "type": "upstream_error",
                                "code": error_code,
                            }
                        },
                        ensure_ascii=False,
                    ).encode("utf-8")
                    yield b"data: " + error_body + b"\n\n"
                if event.done:
                    break
        finally:
            if buffer:
                input_tokens, output_tokens = parse_sse_usage(
                    buffer, input_tokens, output_tokens
                )
            latency_ms = int((time.perf_counter() - started) * 1000)
            if not recorded:
                recorded = True
                if error_code is not None or used_route is None:
                    record_usage(
                        db,
                        ctx,
                        used_route,
                        model,
                        0,
                        0,
                        status="error",
                        http_status=502,
                        latency_ms=latency_ms,
                        error_code=error_code or "upstream_unavailable",
                        error_message=error_message or "所有上游渠道均不可用",
                    )
                else:
                    limiter.consume(
                        tpm_key,
                        input_tokens + output_tokens,
                        ctx.api_key.tpm_limit,
                        60,
                    )
                    limiter.consume(
                        f"channel_tpm:{used_route.channel_id}",
                        input_tokens + output_tokens,
                        used_route.channel_tpm_limit,
                        60,
                    )
                    record_usage(
                        db,
                        ctx,
                        used_route,
                        model,
                        input_tokens,
                        output_tokens,
                        status="success",
                        http_status=200,
                        latency_ms=latency_ms,
                    )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/responses")
def responses_not_implemented(
    ctx: ApiKeyContext = Depends(get_api_key_context),
):
    raise OpenAIError(
        message="当前版本只支持 /v1/chat/completions；Responses API 将在后续版本提供。",
        code="not_implemented",
        status_code=501,
    )


@router.post("/messages")
async def messages(
    payload: dict = Body(...),
    ctx: ApiKeyContext = Depends(get_api_key_context),
    db: Session = Depends(get_db),
):
    if payload.get("stream"):
        raise OpenAIError(
            message="Claude Messages 流式暂未实现；当前支持非流式文本。",
            code="not_implemented",
            status_code=501,
        )

    model_name = payload.get("model")
    if not isinstance(model_name, str) or not model_name:
        raise OpenAIError(
            message="请求体缺少 model 字段。",
            code="invalid_request_error",
            status_code=400,
        )

    adapter = ClaudeMessagesAdapter()
    try:
        upstream_payload = adapter.to_upstream(payload)
    except ProtocolError as exc:
        raise OpenAIError(
            message=str(exc),
            code="invalid_request_error",
            status_code=400,
        )

    model, tpm_key = _preflight(db, ctx, model_name)
    result = await forward_chat_nonstream(db, model_name, upstream_payload)
    if not result.ok:
        client_status = (
            result.status_code
            if 400 <= result.status_code < 500
            else 502
        )
        record_usage(
            db,
            ctx,
            result.route,
            model,
            0,
            0,
            status="error",
            http_status=client_status,
            latency_ms=result.latency_ms,
            error_code=result.error_code,
            error_message=result.error_message,
        )
        raise OpenAIError(
            message=result.error_message or "上游调用失败。",
            code=result.error_code or "upstream_error",
            status_code=client_status,
        )

    input_tokens, output_tokens = extract_usage(result.body)
    limiter.consume(
        tpm_key,
        input_tokens + output_tokens,
        ctx.api_key.tpm_limit,
        60,
    )
    if result.route is not None:
        limiter.consume(
            f"channel_tpm:{result.route.channel_id}",
            input_tokens + output_tokens,
            result.route.channel_tpm_limit,
            60,
        )
    record_usage(
        db,
        ctx,
        result.route,
        model,
        input_tokens,
        output_tokens,
        status="success",
        http_status=200,
        latency_ms=result.latency_ms,
    )

    try:
        return adapter.from_upstream(result.body)
    except ProtocolError as exc:
        raise OpenAIError(
            message=str(exc),
            code="upstream_error",
            status_code=502,
        )
