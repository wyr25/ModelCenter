import json
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..billing import summarize_month, summarize_month_by_user
from ..config import get_settings
from ..db import get_db
from ..deps import ApiKeyContext, get_current_user, require_admin
from ..gateway.quota import channel_spend_micros, model_spend_micros
from ..gateway.router import run_nonstream_chat
from ..models import (
    ApiKey,
    Model,
    ModelRoute,
    Project,
    UpstreamChannel,
    UsageLog,
    User,
    utcnow,
)
from ..schemas import OpenAIError
from ..time_utils import month_bounds
from ..security import generate_api_key, hash_password, verify_password

router = APIRouter()
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/v1"


def _origin_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def _active_key(db: Session, user: User) -> ApiKey | None:
    return db.scalar(
        select(ApiKey)
        .join(Project, ApiKey.project_id == Project.id)
        .where(
            Project.user_id == user.id,
            ApiKey.revoked_at.is_(None),
        )
        .order_by(ApiKey.id.desc())
    )


def _playground_context(
    db: Session, user: User
) -> ApiKeyContext | None:
    key = _active_key(db, user)
    if key is None:
        return None
    project = db.get(Project, key.project_id)
    if project is None:
        return None
    return ApiKeyContext(api_key=key, project=project, user=user)


def _extract_content(body: dict) -> str:
    choices = body.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(parts)
    return ""


@router.get("/", response_class=HTMLResponse)
def catalog(request: Request, db: Session = Depends(get_db)):
    models = db.scalars(
        select(Model)
        .options(
            joinedload(Model.routes).joinedload(ModelRoute.channel)
        )
        .where(Model.status == "active")
        .order_by(Model.id)
    ).unique().all()
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "models": models,
            "base_url": _base_url(request),
            "origin_url": _origin_url(request),
        },
    )


@router.get("/docs/how-to", response_class=HTMLResponse)
def how_to(request: Request):
    return templates.TemplateResponse(
        request,
        "docs.html",
        {
            "base_url": _base_url(request),
            "origin_url": _origin_url(request),
        },
    )


@router.get("/register", response_class=HTMLResponse)
def register_form(request: Request):
    return templates.TemplateResponse(request, "register.html", {})


@router.post("/register")
def register(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    email = email.strip().lower()
    if len(password) < 8:
        return templates.TemplateResponse(
            request, "register.html", {"error": "密码至少 8 位"}, status_code=400
        )
    if db.scalar(select(User).where(User.email == email)):
        return templates.TemplateResponse(
            request, "register.html", {"error": "邮箱已注册"}, status_code=400
        )

    try:
        password_hash = hash_password(password)
    except ValueError:
        return templates.TemplateResponse(
            request,
            "register.html",
            {"error": "密码过长（最多 72 字节）"},
            status_code=400,
        )

    user = User(
        email=email,
        password_hash=password_hash,
        display_name=email.split("@")[0],
    )
    db.add(user)
    db.flush()
    db.add(
        Project(
            user_id=user.id,
            name="默认项目",
            credit_limit_micros=get_settings().registration_credit_micros,
        )
    )
    db.commit()
    db.refresh(user)

    request.session["user_id"] = user.id
    return RedirectResponse("/console", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return templates.TemplateResponse(request, "login.html", {})


@router.post("/login")
def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None or not verify_password(password, user.password_hash):
        return templates.TemplateResponse(
            request, "login.html", {"error": "邮箱或密码错误"}, status_code=401
        )

    request.session["user_id"] = user.id
    return RedirectResponse("/console", status_code=303)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/console", response_class=HTMLResponse)
def console_home(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = utcnow()
    start, end = month_bounds(now)
    row = db.execute(
        select(
            func.count(UsageLog.id),
            func.coalesce(func.sum(UsageLog.input_tokens), 0),
            func.coalesce(func.sum(UsageLog.output_tokens), 0),
            func.coalesce(func.sum(UsageLog.price_micros), 0),
        ).where(
            UsageLog.user_id == user.id,
            UsageLog.created_at >= start,
            UsageLog.created_at < end,
        )
    ).one()
    summary = {
        "requests": row[0] or 0,
        "input_tokens": row[1] or 0,
        "output_tokens": row[2] or 0,
        "price_micros": row[3] or 0,
    }
    recent = db.scalars(
        select(UsageLog)
        .options(
            joinedload(UsageLog.model),
            joinedload(UsageLog.channel),
        )
        .where(UsageLog.user_id == user.id)
        .order_by(UsageLog.id.desc())
        .limit(10)
    ).all()
    models = db.scalars(
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    return templates.TemplateResponse(
        request,
        "console.html",
        {
            "user": user,
            "projects": _user_projects(db, user),
            "summary": summary,
            "recent": recent,
            "models": models,
            "active_key": _active_key(db, user),
            "base_url": _base_url(request),
        },
    )


@router.get("/console/playground", response_class=HTMLResponse)
def playground_page(
    request: Request,
    model: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    models = db.scalars(
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    names = [m.public_name for m in models]
    if model not in names:
        model = names[0] if names else "mc-fast"
    ctx = _playground_context(db, user)
    return templates.TemplateResponse(
        request,
        "playground.html",
        {
            "user": user,
            "models": models,
            "active_key": ctx.api_key if ctx else None,
            "base_url": _base_url(request),
            "origin_url": _origin_url(request),
            "selected_model": model,
            "prompt": "",
            "max_tokens": 256,
        },
    )


@router.post("/console/playground", response_class=HTMLResponse)
async def playground_run(
    request: Request,
    model: str = Form(...),
    prompt: str = Form(...),
    max_tokens: int = Form(256),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    models = db.scalars(
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    ctx = _playground_context(db, user)
    context = {
        "user": user,
        "models": models,
        "active_key": ctx.api_key if ctx else None,
        "base_url": _base_url(request),
        "origin_url": _origin_url(request),
        "selected_model": model,
        "prompt": prompt,
        "max_tokens": max_tokens,
    }

    if ctx is None:
        context["error"] = (
            "还没有可用的 API Key。先在「API Key」页面生成一个，"
            "Playground 会用它调用并计入用量。"
        )
        return templates.TemplateResponse(
            request, "playground.html", context, status_code=400
        )

    prompt = prompt.strip()
    if not prompt:
        context["error"] = "请输入要发给模型的内容。"
        return templates.TemplateResponse(
            request, "playground.html", context, status_code=400
        )
    if len(prompt) > 4000:
        context["error"] = "输入太长，请先控制在 4000 字以内。"
        return templates.TemplateResponse(
            request, "playground.html", context, status_code=400
        )

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max(1, min(max_tokens, 2048)),
    }
    try:
        body, log = await run_nonstream_chat(
            db, ctx, payload, protocol="playground"
        )
    except OpenAIError as exc:
        context["error"] = exc.message
        context["error_code"] = exc.code
        context["retry_after"] = exc.headers.get("Retry-After")
        return templates.TemplateResponse(
            request, "playground.html", context, status_code=exc.status_code
        )
    except Exception:
        context["error"] = "调用失败：服务端异常。请查看日志后再试。"
        return templates.TemplateResponse(
            request, "playground.html", context, status_code=500
        )

    channel_name = log.channel.name if log.channel else "—"
    context.update(
        {
            "content": _extract_content(body),
            "usage": {
                "input_tokens": log.input_tokens,
                "output_tokens": log.output_tokens,
                "price_micros": log.price_micros,
                "latency_ms": log.latency_ms,
                "request_id": log.request_id,
                "channel": channel_name,
                "upstream_model": log.upstream_model_name or "—",
            },
            "raw_json": json.dumps(body, ensure_ascii=False, indent=2),
        }
    )
    return templates.TemplateResponse(
        request, "playground.html", context
    )


@router.get("/console/usage", response_class=HTMLResponse)
def usage_page(
    request: Request,
    model: str | None = None,
    page: int = 1,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    page = max(1, page)
    page_size = 50
    stmt = (
        select(UsageLog)
        .options(
            joinedload(UsageLog.model),
            joinedload(UsageLog.channel),
        )
        .where(UsageLog.user_id == user.id)
    )
    if model:
        stmt = stmt.join(Model, UsageLog.model_id == Model.id).where(
            Model.public_name == model
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    logs = db.scalars(
        stmt.order_by(UsageLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    models = db.scalars(
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    total_pages = max(1, (total + page_size - 1) // page_size)

    return templates.TemplateResponse(
        request,
        "usage.html",
        {
            "user": user,
            "logs": logs,
            "models": models,
            "selected_model": model or "",
            "page": page,
            "total_pages": total_pages,
            "total": total,
        },
    )


@router.get("/console/billing", response_class=HTMLResponse)
def billing_page(
    request: Request,
    month: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = utcnow()
    if month:
        try:
            year_str, month_str = month.split("-", 1)
            year, month_num = int(year_str), int(month_str)
            if not 1 <= month_num <= 12:
                raise ValueError
        except (ValueError, AttributeError):
            raise HTTPException(
                status_code=400, detail="month must be YYYY-MM"
            )
    else:
        year, month_num = now.year, now.month

    projects = _user_projects(db, user)
    project = projects[0] if projects else None
    summary = summarize_month(
        db,
        project.id if project is not None else None,
        year,
        month_num,
    )
    return templates.TemplateResponse(
        request,
        "billing.html",
        {
            "user": user,
            "projects": projects,
            "summary": summary,
            "selected_month": f"{year:04d}-{month_num:02d}",
        },
    )


@router.get("/console/api/billing/summary")
def billing_summary(
    request: Request,
    month: str | None = None,
    project_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = utcnow()
    if month:
        try:
            year_str, month_str = month.split("-", 1)
            year, month_num = int(year_str), int(month_str)
            if not 1 <= month_num <= 12:
                raise ValueError
        except (ValueError, AttributeError):
            raise HTTPException(
                status_code=400, detail="month must be YYYY-MM"
            )
    else:
        year, month_num = now.year, now.month

    projects = _user_projects(db, user)
    project = None
    if project_id is not None:
        project = next((p for p in projects if p.id == project_id), None)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
    elif projects:
        project = projects[0]

    if project is None:
        return {
            "month": f"{year:04d}-{month_num:02d}",
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_micros": 0,
            "price_micros": 0,
            "gross_margin_micros": 0,
            "by_model": [],
        }

    summary = summarize_month(db, project.id, year, month_num)
    if user.role == "admin":
        return summary

    return {
        "month": summary["month"],
        "requests": summary["requests"],
        "input_tokens": summary["input_tokens"],
        "output_tokens": summary["output_tokens"],
        "price_micros": summary["price_micros"],
        "by_model": [
            {
                "model": row["model"],
                "requests": row["requests"],
                "input_tokens": row["input_tokens"],
                "output_tokens": row["output_tokens"],
                "price_micros": row["price_micros"],
            }
            for row in summary["by_model"]
        ],
    }


@router.get("/console/models", response_class=HTMLResponse)
def console_models(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    models = db.scalars(
        select(Model)
        .options(
            joinedload(Model.routes).joinedload(ModelRoute.channel)
        )
        .where(Model.status == "active")
        .order_by(Model.id)
    ).unique().all()
    return templates.TemplateResponse(
        request, "index.html", {"models": models, "user": user}
    )


@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_admin(user)
    now = utcnow()
    summary = summarize_month(db, None, now.year, now.month)
    by_user = summarize_month_by_user(db, now.year, now.month)

    channels = db.scalars(
        select(UpstreamChannel).order_by(
            UpstreamChannel.priority, UpstreamChannel.id
        )
    ).all()
    channel_rows = []
    for channel in channels:
        used = channel_spend_micros(db, channel.id, now)
        remaining = (
            max(channel.monthly_quota_micros - used, 0)
            if channel.monthly_quota_micros
            else None
        )
        channel_rows.append(
            {
                "channel": channel,
                "used_micros": used,
                "remaining_micros": remaining,
            }
        )

    models = db.scalars(select(Model).order_by(Model.id)).all()
    model_rows = []
    for model in models:
        used = model_spend_micros(db, model.id, now)
        remaining = (
            max(model.monthly_quota_micros - used, 0)
            if model.monthly_quota_micros
            else None
        )
        model_rows.append(
            {
                "model": model,
                "used_micros": used,
                "remaining_micros": remaining,
            }
        )

    recent_errors = db.scalars(
        select(UsageLog)
        .options(
            joinedload(UsageLog.model),
            joinedload(UsageLog.channel),
        )
        .where(UsageLog.status == "error")
        .order_by(UsageLog.id.desc())
        .limit(20)
    ).all()

    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "user": user,
            "month": summary["month"],
            "channel_rows": channel_rows,
            "model_rows": model_rows,
            "summary": summary,
            "by_user": by_user,
            "recent_errors": recent_errors,
        },
    )


def _user_projects(db: Session, user: User) -> list[Project]:
    return list(
        db.scalars(
            select(Project).where(Project.user_id == user.id).order_by(Project.id)
        )
    )


def _user_keys(db: Session, user: User) -> list[ApiKey]:
    return list(
        db.scalars(
            select(ApiKey)
            .join(Project, ApiKey.project_id == Project.id)
            .where(Project.user_id == user.id)
            .order_by(ApiKey.id.desc())
        )
    )


@router.get("/console/keys", response_class=HTMLResponse)
def keys_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return templates.TemplateResponse(
        request,
        "keys.html",
        {
            "user": user,
            "keys": _user_keys(db, user),
            "projects": _user_projects(db, user),
        },
    )


@router.post("/console/keys", response_class=HTMLResponse)
def create_key(
    request: Request,
    name: str = Form(...),
    project_id: int = Form(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = db.scalar(
        select(Project).where(
            Project.id == project_id, Project.user_id == user.id
        )
    )
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")

    plaintext, prefix, key_hash = generate_api_key()
    db.add(
        ApiKey(
            project_id=project.id,
            name=name.strip() or "default",
            key_prefix=prefix,
            key_hash=key_hash,
        )
    )
    db.commit()

    return templates.TemplateResponse(
        request,
        "keys.html",
        {
            "user": user,
            "keys": _user_keys(db, user),
            "projects": _user_projects(db, user),
            "new_key": plaintext,
        },
    )


@router.post("/console/keys/{key_id}/revoke")
def revoke_key(
    key_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    key = db.scalar(
        select(ApiKey)
        .join(Project, ApiKey.project_id == Project.id)
        .where(ApiKey.id == key_id, Project.user_id == user.id)
    )
    if key is None:
        raise HTTPException(status_code=404, detail="key not found")

    key.revoked_at = utcnow()
    db.commit()
    return RedirectResponse("/console/keys", status_code=303)
