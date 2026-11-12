from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import Project, User
from ..security import hash_password, verify_password

router = APIRouter()
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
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
