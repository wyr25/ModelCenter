from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..billing import summarize_month
from ..config import get_settings
from ..db import get_db
from ..deps import get_current_user
from ..models import ApiKey, Model, Project, UsageLog, User, utcnow
from ..time_utils import month_bounds
from ..security import generate_api_key, hash_password, verify_password

router = APIRouter()
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


@router.get("/", response_class=HTMLResponse)
def catalog(request: Request, db: Session = Depends(get_db)):
    models = db.scalars(
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    return templates.TemplateResponse(request, "index.html", {"models": models})


@router.get("/docs/how-to", response_class=HTMLResponse)
def how_to(request: Request):
    return templates.TemplateResponse(request, "docs.html", {})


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
        .options(joinedload(UsageLog.model))
        .where(UsageLog.user_id == user.id)
        .order_by(UsageLog.id.desc())
        .limit(10)
    ).all()
    return templates.TemplateResponse(
        request,
        "console.html",
        {
            "user": user,
            "projects": _user_projects(db, user),
            "summary": summary,
            "recent": recent,
        },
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
        .options(joinedload(UsageLog.model))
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
        select(Model).where(Model.status == "active").order_by(Model.id)
    ).all()
    return templates.TemplateResponse(
        request, "index.html", {"models": models, "user": user}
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
