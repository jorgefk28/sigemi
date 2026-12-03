"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import settings


async def _method_not_allowed(request: Request, exc: Exception) -> JSONResponse:
    """Translate router-level 405s into the Spanish response contract.

    Every ``4xx``/``5xx`` body is ``{"detail": "<mensaje en español>"}``;
    the framework default ships an English string, so it is overridden here.
    The ``Allow`` header, when the router provides one, is preserved.
    """
    return JSONResponse(
        {"detail": "Método no permitido"},
        status_code=405,
        headers=getattr(exc, "headers", None),
    )


async def _not_found(request: Request, exc: Exception) -> JSONResponse:
    """Translate the router's default 404 into the Spanish response contract.

    Endpoints that raise ``404`` with their own Spanish detail keep it; only the
    framework default (``"Not Found"``) is replaced.
    """
    detalle = getattr(exc, "detail", None)
    if detalle in (None, "Not Found"):
        detalle = "Ruta no encontrada"
    return JSONResponse(
        {"detail": detalle},
        status_code=404,
        headers=getattr(exc, "headers", None),
    )


def create_app() -> FastAPI:
    """Build the SIGEMI API application."""

    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url="/docs",
        openapi_url=f"{settings.api_v1_prefix}/openapi.json",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.add_exception_handler(405, _method_not_allowed)
    application.add_exception_handler(404, _not_found)

    application.include_router(api_router, prefix=settings.api_v1_prefix)

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "app": settings.app_name, "env": settings.app_env}

    return application


app = create_app()
