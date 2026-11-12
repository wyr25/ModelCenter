from fastapi import APIRouter, Body, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ApiKeyContext, get_api_key_context
from ..models import Model
from ..rate_limit import limiter
from ..schemas import OpenAIError
from .metering import extract_usage, record_usage
from .quota import month_spend_micros
from .upstream import forward_chat_nonstream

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

    result = await forward_chat_nonstream(db, model_name, payload)

    model = db.scalar(select(Model).where(Model.public_name == model_name))
    if model is not None:
        if result.ok:
            input_tokens, output_tokens = extract_usage(result.body)
            limiter.consume(
                tpm_key,
                input_tokens + output_tokens,
                ctx.api_key.tpm_limit,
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
            record_usage(
                db,
                ctx,
                result.route,
                model,
                0,
                0,
                status="error",
                http_status=502,
                latency_ms=result.latency_ms,
                error_code=result.error_code,
                error_message=result.error_message,
            )

    if not result.ok:
        if result.error_code == "model_not_found":
            raise OpenAIError(
                message=f"模型 {model_name} 不存在或不可用。",
                code="model_not_found",
                status_code=404,
            )
        raise OpenAIError(
            message=result.error_message or "上游调用失败。",
            code=result.error_code or "upstream_error",
            status_code=502,
        )

    return result.body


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
def messages_not_implemented(
    ctx: ApiKeyContext = Depends(get_api_key_context),
):
    raise OpenAIError(
        message="当前版本只支持 /v1/chat/completions；Claude Messages API 将在后续版本提供。",
        code="not_implemented",
        status_code=501,
    )
