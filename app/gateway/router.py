from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import ApiKeyContext, get_api_key_context
from ..models import Model
from ..schemas import OpenAIError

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
