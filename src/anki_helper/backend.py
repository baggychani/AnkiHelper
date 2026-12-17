"""Create the loopback API and run the Anki Helper desktop backend."""

from __future__ import annotations

import asyncio
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from . import (
    api_attachments, api_bulk, api_cleanup, api_design, api_library, api_media, api_notes, api_packages, api_speech, api_tables,
)
from .api_workspace import BackendState


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Release staged files belonging to this app instance on shutdown."""
    try:
        yield
    finally:
        application.state.workspace.close()


API_TOKEN_ENV = "ANKI_HELPER_API_TOKEN"
API_TOKEN_HEADER = "x-anki-helper-token"


def _configured_api_token() -> str:
    return os.environ.get(API_TOKEN_ENV, "").strip()


def _provided_api_token(request: Request) -> str:
    header = request.headers.get(API_TOKEN_HEADER, "").strip()
    query = request.query_params.get("access_token", "").strip()
    return header or query


def _is_public_local_path(path: str) -> bool:
    return path in {"/health", "/api/health"} or path.startswith("/api/preview-media/")


class LocalApiTokenMiddleware(BaseHTTPMiddleware):
    """Lock the loopback API when the desktop shell issued a session token.

    Preview media keeps its own capability token in the URL so the sandboxed
    card iframe can load images without this header. Added before CORS so a
    401 still gets Access-Control-Allow-Origin.
    """

    async def dispatch(self, request: Request, call_next):
        expected = _configured_api_token()
        if not expected or _is_public_local_path(request.url.path):
            return await call_next(request)
        provided = _provided_api_token(request)
        if not provided or not secrets.compare_digest(provided, expected):
            return JSONResponse({"detail": "로컬 API 토큰이 필요합니다."}, status_code=401)
        return await call_next(request)


class SerializeWorkspaceAccessMiddleware(BaseHTTPMiddleware):
    """Serialize access to a single app's workspace across worker threads."""

    def __init__(self, app):
        super().__init__(app)
        self._lock = asyncio.Lock()

    async def dispatch(self, request: Request, call_next):
        async with self._lock:
            return await call_next(request)


def create_app() -> FastAPI:
    app = FastAPI(title="Anki Helper local engine", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.workspace = BackendState()
    app.add_middleware(SerializeWorkspaceAccessMiddleware)
    app.add_middleware(LocalApiTokenMiddleware)
    app.add_middleware(
        CORSMiddleware,
        # Tauri 2's Windows WebView uses http://tauri.localhost.  The backend is
        # loopback-only, so allowing the desktop shell and development origins is
        # safe and prevents browser-level "Failed to fetch" errors on APKG open.
        allow_origins=[
            "http://localhost:1420",
            "http://127.0.0.1:1420",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        ],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(api_packages.router)
    app.include_router(api_tables.router)
    app.include_router(api_bulk.router)
    app.include_router(api_cleanup.router)
    app.include_router(api_library.router)
    app.include_router(api_speech.router)
    app.include_router(api_attachments.router)
    app.include_router(api_media.router)
    app.include_router(api_notes.router)
    app.include_router(api_design.router)
    return app


app = create_app()


def main() -> None:
    """Run the local engine directly, useful for browser-only development."""
    import uvicorn

    uvicorn.run(
        "anki_helper.backend:app",
        host="127.0.0.1",
        port=8765,
        reload=False,
        log_config=None,
        access_log=False,
    )
