import mimetypes
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

mimetypes.add_type("font/woff2", ".woff2")

from .config import get_settings
from .console.routes import router as console_router
from .db import Base, engine
from .gateway.native import native_router
from .gateway.router import router as gateway_router
from .migrations import ensure_schema
from .schemas import OpenAIError, openai_error_response


def create_app() -> FastAPI:
    settings = get_settings()
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    app = FastAPI(title=settings.app_name)
    app.mount(
        "/static",
        StaticFiles(directory=str(Path(__file__).resolve().parent / "static")),
        name="static",
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="mc_session",
        same_site="lax",
        https_only=settings.cookie_secure,
    )
    app.include_router(console_router)
    app.include_router(gateway_router)
    app.include_router(native_router)

    @app.exception_handler(OpenAIError)
    async def _openai_error_handler(request: Request, exc: OpenAIError):
        return openai_error_response(exc)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app


app = create_app()
