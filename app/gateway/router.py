import json
import time
import uuid

from fastapi import APIRouter, Body, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ApiKeyContext, get_api_key_context
from ..models import Model, UsageLog
from ..rate_limit import limiter
from ..schemas import OpenAIError
from .metering import extract_usage, parse_sse_usage, record_usage
from .protocols import (
    ClaudeMessagesAdapter,
    OpenAIResponsesAdapter,
    ProtocolError,
)
from .quota import model_spend_micros, month_spend_micros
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

    model_rpm = limiter.consume(
        f"model_rpm:{model.id}", 1, model.rpm_limit, 60
    )
    if not model_rpm.allowed:
        raise OpenAIError(
            message=(
                f"模型 {model.public_name} 请求过于频繁，请在 "
                f"{model_rpm.reset_after_seconds} 秒后重试。"
            ),
            code="rate_limit_exceeded",
            status_code=429,
            headers={
                "Retry-After": str(model_rpm.reset_after_seconds)
            },
        )

    model_tpm = limiter.check(
        f"model_tpm:{model.id}", model.tpm_limit, 60
    )
    if not model_tpm.allowed:
        raise OpenAIError(
            message=(
                f"模型 {model.public_name} 的 Token 配额已超限，请在 "
                f"{model_tpm.reset_after_seconds} 秒后重试。"
            ),
            code="rate_limit_exceeded",
            status_code=429,
            headers={
                "Retry-After": str(model_tpm.reset_after_seconds)
            },
        )

    if (
        model.monthly_quota_micros > 0
        and model_spend_micros(db, model.id)
        >= model.monthly_quota_micros
    ):
        raise OpenAIError(
            message=(
                f"模型 {model.public_name} 本月额度已用完，"
                "请下月再试或联系管理员。"
            ),
            code="insufficient_quota",
            status_code=402,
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


def _consume_tokens(
    ctx: ApiKeyContext,
    model: Model,
    route,
    tpm_key: str,
    tokens: int,
) -> None:
    limiter.consume(tpm_key, tokens, ctx.api_key.tpm_limit, 60)
    limiter.consume(
        f"model_tpm:{model.id}", tokens, model.tpm_limit, 60
    )
    if route is not None:
        limiter.consume(
            f"channel_tpm:{route.channel_id}",
            tokens,
            route.channel_tpm_limit,
            60,
        )


def _require_model_name(payload: dict) -> str:
    model_name = payload.get("model")
    if not isinstance(model_name, str) or not model_name:
        raise OpenAIError(
            message="请求体缺少 model 字段。",
            code="invalid_request_error",
            status_code=400,
        )
    return model_name


async def run_nonstream_chat(
    db: Session,
    ctx: ApiKeyContext,
    payload: dict,
    protocol: str = "openai",
) -> tuple[dict, UsageLog]:
    """Run one non-stream chat call through the full gateway.

    Shared by the public API and the console Playground so both paths use the
    same auth, quota, routing and metering rules.
    """
    model_name = _require_model_name(payload)
    model, tpm_key = _preflight(db, ctx, model_name)

    result = await forward_chat_nonstream(db, model_name, payload)
    if result.ok:
        input_tokens, output_tokens = extract_usage(result.body)
        _consume_tokens(
            ctx, model, result.route, tpm_key, input_tokens + output_tokens
        )
        log = record_usage(
            db,
            ctx,
            result.route,
            model,
            input_tokens,
            output_tokens,
            status="success",
            http_status=200,
            latency_ms=result.latency_ms,
            protocol=protocol,
        )
        return result.body, log

    client_status = (
        result.status_code if 400 <= result.status_code < 500 else 502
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
        protocol=protocol,
    )
    raise OpenAIError(
        message=result.error_message or "上游调用失败。",
        code=result.error_code or "upstream_error",
        status_code=client_status,
    )


@router.post("/chat/completions")
async def chat_completions(
    payload: dict = Body(...),
    ctx: ApiKeyContext = Depends(get_api_key_context),
    db: Session = Depends(get_db),
):
    model_name = _require_model_name(payload)
    if payload.get("stream"):
        model, tpm_key = _preflight(db, ctx, model_name)
        return _streaming_response(
            db, ctx, model, model_name, payload, tpm_key
        )

    body, _ = await run_nonstream_chat(db, ctx, payload)
    return body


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
                        protocol="openai",
                    )
                else:
                    _consume_tokens(
                        ctx,
                        model,
                        used_route,
                        tpm_key,
                        input_tokens + output_tokens,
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
                        protocol="openai",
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
async def responses(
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

    adapter = OpenAIResponsesAdapter()
    try:
        upstream_payload = adapter.to_upstream(payload)
    except ProtocolError as exc:
        raise OpenAIError(
            message=str(exc),
            code="invalid_request_error",
            status_code=400,
        )

    model, tpm_key = _preflight(db, ctx, model_name)

    if payload.get("stream"):
        return _responses_streaming_response(
            db, ctx, model, model_name, upstream_payload, tpm_key
        )

    result = await forward_chat_nonstream(db, model_name, upstream_payload)
    if not result.ok:
        client_status = (
            result.status_code if 400 <= result.status_code < 500 else 502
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
            protocol="responses",
        )
        raise OpenAIError(
            message=result.error_message or "上游调用失败。",
            code=result.error_code or "upstream_error",
            status_code=client_status,
        )

    input_tokens, output_tokens = extract_usage(result.body)
    _consume_tokens(
        ctx, model, result.route, tpm_key, input_tokens + output_tokens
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
        protocol="responses",
    )

    try:
        return adapter.from_upstream(result.body, model_name)
    except ProtocolError as exc:
        raise OpenAIError(
            message=str(exc),
            code="upstream_error",
            status_code=502,
        )


def _responses_streaming_response(
    db: Session,
    ctx: ApiKeyContext,
    model: Model,
    model_name: str,
    upstream_payload: dict,
    tpm_key: str,
) -> StreamingResponse:
    stream_payload = dict(upstream_payload)
    stream_payload["stream"] = True
    stream_payload["stream_options"] = {"include_usage": True}

    async def generate():
        input_tokens = 0
        output_tokens = 0
        used_route = None
        error_code = None
        error_message = None
        recorded = False
        failed = False
        started = time.perf_counter()
        buffer = b""
        text_parts: list[str] = []
        sequence = 0
        response_id = f"resp_{uuid.uuid4().hex}"
        message_id = f"msg_{uuid.uuid4().hex}"
        created_at = int(time.time())
        started_sent = False

        def emit(name: str, data: dict) -> bytes:
            nonlocal sequence
            event = {"type": name, **data, "sequence_number": sequence}
            sequence += 1
            body = json.dumps(event, ensure_ascii=False)
            return f"event: {name}\ndata: {body}\n\n".encode("utf-8")

        def response_object(
            status: str, text: str, usage: dict | None
        ) -> dict:
            output: list[dict] = []
            if status in ("in_progress", "completed"):
                output = [
                    {
                        "type": "message",
                        "id": message_id,
                        "status": (
                            "in_progress"
                            if status == "in_progress"
                            else "completed"
                        ),
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": text,
                                "annotations": [],
                            }
                        ],
                    }
                ]
            return {
                "id": response_id,
                "object": "response",
                "created_at": created_at,
                "status": status,
                "model": model_name,
                "output": output,
                "usage": usage,
            }

        def ensure_started() -> list[bytes]:
            nonlocal started_sent
            if started_sent:
                return []
            started_sent = True
            return [
                emit(
                    "response.created",
                    {
                        "response": response_object(
                            "in_progress", "", None
                        )
                    },
                ),
                emit(
                    "response.output_item.added",
                    {
                        "output_index": 0,
                        "item": {
                            "type": "message",
                            "id": message_id,
                            "status": "in_progress",
                            "role": "assistant",
                            "content": [],
                        },
                    },
                ),
                emit(
                    "response.content_part.added",
                    {
                        "item_id": message_id,
                        "output_index": 0,
                        "content_index": 0,
                        "part": {
                            "type": "output_text",
                            "text": "",
                            "annotations": [],
                        },
                    },
                ),
            ]

        def handle_event_block(raw: bytes) -> list[bytes]:
            nonlocal input_tokens, output_tokens
            emitted: list[bytes] = []
            for line in raw.decode("utf-8", "ignore").splitlines():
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
                if usage:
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

                choices = obj.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content")
                if not delta:
                    continue

                emitted.extend(ensure_started())
                text_parts.append(delta)
                emitted.append(
                    emit(
                        "response.output_text.delta",
                        {
                            "item_id": message_id,
                            "output_index": 0,
                            "content_index": 0,
                            "delta": delta,
                        },
                    )
                )
            return emitted

        try:
            async for evt in stream_with_failover(
                db, model_name, stream_payload
            ):
                if evt.route is not None:
                    used_route = evt.route
                if evt.data:
                    buffer += evt.data
                    while b"\n\n" in buffer:
                        raw_event, buffer = buffer.split(b"\n\n", 1)
                        for chunk in handle_event_block(
                            raw_event + b"\n\n"
                        ):
                            yield chunk
                if evt.error_code:
                    failed = True
                    error_code = evt.error_code
                    error_message = evt.error_message
                    for chunk in ensure_started():
                        yield chunk
                    yield emit(
                        "response.failed",
                        {
                            "response": {
                                **response_object(
                                    "failed",
                                    "".join(text_parts),
                                    None,
                                ),
                                "error": {
                                    "code": error_code,
                                    "message": (
                                        error_message
                                        or "上游调用失败。"
                                    ),
                                },
                            }
                        },
                    )
                if evt.done:
                    break

            if buffer:
                for chunk in handle_event_block(buffer):
                    yield chunk

            if not failed:
                for chunk in ensure_started():
                    yield chunk
                text = "".join(text_parts)
                usage = {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                }
                yield emit(
                    "response.output_text.done",
                    {
                        "item_id": message_id,
                        "output_index": 0,
                        "content_index": 0,
                        "text": text,
                    },
                )
                yield emit(
                    "response.content_part.done",
                    {
                        "item_id": message_id,
                        "output_index": 0,
                        "content_index": 0,
                        "part": {
                            "type": "output_text",
                            "text": text,
                            "annotations": [],
                        },
                    },
                )
                yield emit(
                    "response.output_item.done",
                    {
                        "output_index": 0,
                        "item": response_object(
                            "completed", text, usage
                        )["output"][0],
                    },
                )
                yield emit(
                    "response.completed",
                    {
                        "response": response_object(
                            "completed", text, usage
                        )
                    },
                )
        finally:
            latency_ms = int((time.perf_counter() - started) * 1000)
            if not recorded:
                recorded = True
                if failed or used_route is None:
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
                        error_message=(
                            error_message or "所有上游渠道均不可用"
                        ),
                        protocol="responses",
                    )
                else:
                    _consume_tokens(
                        ctx,
                        model,
                        used_route,
                        tpm_key,
                        input_tokens + output_tokens,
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
                        protocol="responses",
                    )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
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
            protocol="anthropic",
        )
        raise OpenAIError(
            message=result.error_message or "上游调用失败。",
            code=result.error_code or "upstream_error",
            status_code=client_status,
        )

    input_tokens, output_tokens = extract_usage(result.body)
    _consume_tokens(
        ctx, model, result.route, tpm_key, input_tokens + output_tokens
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
        protocol="anthropic",
    )

    try:
        return adapter.from_upstream(result.body)
    except ProtocolError as exc:
        raise OpenAIError(
            message=str(exc),
            code="upstream_error",
            status_code=502,
        )
