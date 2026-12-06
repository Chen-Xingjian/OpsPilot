"""Serve the built same-origin authentication and authorized workbench pages."""

from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def mount_frontend(application: FastAPI, origin: str) -> None:
    if not (FRONTEND / "index.html").is_file() or not (FRONTEND / "assets").is_dir():
        raise ValueError("Build the frontend before starting the authentication server")
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[urlsplit(origin).hostname or ""],
        www_redirect=False,
    )
    application.mount(
        "/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets"
    )

    @application.get("/", include_in_schema=False)
    async def home() -> RedirectResponse:
        return RedirectResponse("/workbench")

    @application.get("/auth", include_in_schema=False)
    @application.get("/workbench", include_in_schema=False)
    @application.get("/analytics", include_in_schema=False)
    async def application_page() -> FileResponse:
        return FileResponse(
            FRONTEND / "index.html",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self'; style-src 'self'; "
                    "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
                ),
            },
        )
