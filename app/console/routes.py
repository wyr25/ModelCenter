from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import ApiKey, Model, Project, User, utcnow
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

    user = User(
        email=email,
        password_hash=hash_password(password),
        display_name=email.split("@")[0],
    )
    db.add(user)
    db.flush()
    db.add(Project(user_id=user.id, name="默认项目"))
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
    projects = db.scalars(
        select(Project).where(Project.user_id == user.id).order_by(Project.id)
    ).all()
    return templates.TemplateResponse(
        request, "console.html", {"user": user, "projects": projects}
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
