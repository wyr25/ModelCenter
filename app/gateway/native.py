from fastapi import APIRouter, Body, Depends, Header
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ApiKeyContext, get_api_key_context
from ..schemas import OpenAIError
from .metering import extract_usage, record_usage
from .protocols import DashScopeNativeAdapter, ProtocolError
from .router import _consume_tokens, _preflight
from .upstream import forward_chat_nonstream

native_router = APIRouter(tags=["native"])


@native_router.post(
    "/api/v1/services/aigc/text-generation/generation"
)
async def dashscope_text_generation(
    payload: dict = Body(...),
    x_dashscope_sse: str | None = Header(
        default=None, alias="X-DashScope-SSE"
    ),
    ctx: ApiKeyContext = Depends(get_api_key_context),
    db: Session = Depends(get_db),
):
    parameters = payload.get("parameters")
    if (x_dashscope_sse or "").lower() == "enable" or (
        isinstance(parameters, dict) and parameters.get("stream") is True
    ):
        raise OpenAIError(
            message="DashScope 原生流式暂未实现；当前支持非流式文本。",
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

    adapter = DashScopeNativeAdapter()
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
            protocol="dashscope",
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
        protocol="dashscope",
    )

    try:
        return adapter.from_upstream(result.body, model_name)
    except ProtocolError as exc:
        raise OpenAIError(
            message=str(exc),
            code="upstream_error",
            status_code=502,
        )
