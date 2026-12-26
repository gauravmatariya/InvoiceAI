"""Main FastAPI application wiring all routers, JSON error handlers, and health checks."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.app.api import (
    auth_routes,
    batches_routes,
    cases_routes,
    overview_routes,
    reports_routes,
    sample_routes,
    settings_routes,
    suppliers_routes,
)
from backend.app.config import get_settings
from backend.app.db import get_session_factory


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="InvoiceAI — Invoice Exception Desk API",
        version="1.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict):
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": {"code": f"HTTP_{exc.status_code}", "message": str(exc.detail)}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": {
                    "code": "VALIDATION_ERROR",
                    "message": "Invalid request payload.",
                    "errors": exc.errors(),
                }
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        # Never expose document data, supplier identifiers, or stack traces in JSON errors
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected server error occurred. Please retry.",
                }
            },
        )

    @app.get("/api/health")
    def health() -> dict[str, object]:
        db_status = "ok"
        try:
            session = get_session_factory()()
            try:
                session.execute(text("SELECT 1"))
            finally:
                session.close()
        except Exception:
            db_status = "error"
        return {
            "status": "ok" if db_status == "ok" else "degraded",
            "version": "1.0.0",
            "database": db_status,
            "storage_backend": settings.storage_backend,
            "environment": settings.app_env,
        }

    app.include_router(auth_routes.router)
    app.include_router(sample_routes.router)
    app.include_router(overview_routes.router)
    app.include_router(batches_routes.router)
    app.include_router(cases_routes.router)
    app.include_router(suppliers_routes.router)
    app.include_router(reports_routes.router)
    app.include_router(settings_routes.router)
    return app


app = create_app()
