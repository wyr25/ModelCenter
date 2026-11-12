from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import ApiKey, Project, User
from .schemas import OpenAIError
from .security import hash_api_key


def get_current_user(
    request: Request, db: Session = Depends(get_db)
) -> User:
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    user = db.get(User, user_id)
    if user is None:
        request.session.clear()
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return user


def require_admin(user: User) -> None:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin only")


@dataclass
class ApiKeyContext:
    api_key: ApiKey
    project: Project
    user: User


def get_api_key_context(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> ApiKeyContext:
    if not authorization or not authorization.startswith("Bearer "):
        raise OpenAIError(
            message="缺少 API Key。请在 Authorization 头里使用 Bearer <key>。",
            code="invalid_api_key",
            status_code=401,
        )

    raw = authorization.removeprefix("Bearer ").strip()
    if not raw:
        raise OpenAIError(
            message="API Key 不能为空。",
            code="invalid_api_key",
            status_code=401,
        )

    api_key = db.scalar(
        select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw))
    )
    if api_key is None or api_key.revoked_at is not None:
        raise OpenAIError(
            message="API Key 无效或已吊销。",
            code="invalid_api_key",
            status_code=401,
        )

    project = db.get(Project, api_key.project_id)
    if project is None:
        raise OpenAIError(
            message="API Key 所属项目不存在。",
            code="invalid_api_key",
            status_code=401,
        )

    user = db.get(User, project.user_id)
    if user is None:
        raise OpenAIError(
            message="API Key 所属用户不存在。",
            code="invalid_api_key",
            status_code=401,
        )

    return ApiKeyContext(api_key=api_key, project=project, user=user)
