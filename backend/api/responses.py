"""Centralized API response envelope and error handlers enforcing handover_ref."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.config import HANDOVER_REF


def api_envelope(
    data: Any,
    meta: Optional[dict[str, Any]] = None,
    status_code: int = 200,
) -> JSONResponse:
    """Wrap every successful JSON payload with the mandatory top-level handover_ref."""
    body: dict[str, Any] = {
        "handover_ref": HANDOVER_REF,
        "data": data,
    }
    if meta is not None:
        body["meta"] = meta
    return JSONResponse(status_code=status_code, content=body)


def error_envelope(
    status_code: int,
    message: str,
    details: Any = None,
) -> JSONResponse:
    """Wrap every error JSON payload with the mandatory top-level handover_ref."""
    error_obj: dict[str, Any] = {
        "code": status_code,
        "message": message,
    }
    if details is not None:
        error_obj["details"] = details
    return JSONResponse(
        status_code=status_code,
        content={
            "handover_ref": HANDOVER_REF,
            "error": error_obj,
        },
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers so every error includes handover_ref."""

    @app.exception_handler(StarletteHTTPException)
    async def starlette_http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return error_envelope(
            status_code=exc.status_code,
            message=str(exc.detail) if exc.detail else "HTTP error",
        )

    @app.exception_handler(HTTPException)
    async def fastapi_http_exception_handler(
        request: Request, exc: HTTPException
    ) -> JSONResponse:
        return error_envelope(
            status_code=exc.status_code,
            message=str(exc.detail) if exc.detail else "HTTP error",
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return error_envelope(
            status_code=422,
            message="Request validation failed",
            details=exc.errors(),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        # Never expose internal paths, SQL details, or stack traces to clients.
        return error_envelope(
            status_code=500,
            message="Internal server error",
        )
