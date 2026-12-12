from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app.auth import AuthError
from app.db import readiness_check
from app.ledger import DomainError
from app.routes import v1_router
from app.schemas import ErrorDetail, ErrorEnvelope

logger = logging.getLogger("cashflow.api")


def _get_request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    generated = f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = generated
    return generated


def _error_response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    field: str | None = None,
) -> JSONResponse:
    request_id = _get_request_id(request)
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=message,
            request_id=request_id,
            field=field,
        )
    )
    response = JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(mode="json"),
    )
    response.headers["X-Request-ID"] = request_id
    return response


def _classify_validation_error(
    request: Request, errors: list[dict[str, Any]]
) -> tuple[str, str, str | None]:
    if not errors:
        return "VALIDATION_ERROR", "Request validation failed.", None

    first = errors[0]
    raw_loc = [
        str(part)
        for part in first.get("loc", ())
        if str(part) not in {"body", "query", "path", "header"}
    ]
    field = ".".join(raw_loc) if raw_loc else None
    leaf = raw_loc[-1] if raw_loc else ""
    msg = str(first.get("msg") or "Invalid request parameter.")
    if msg.startswith("Value error, "):
        msg = msg[len("Value error, ") :]

    path = request.url.path
    if leaf == "month":
        code = "INVALID_MONTH"
    elif leaf in {"amount", "limit_amount", "reserve_contribution"}:
        code = "INVALID_AMOUNT"
    elif "/rules/dca" in path or leaf in {"symbol", "weekday", "local_time", "timezone", "cap"}:
        code = "INVALID_RULE"
    elif leaf.lower() == "idempotency-key":
        code = "INVALID_IDEMPOTENCY_KEY"
    else:
        code = "VALIDATION_ERROR"

    return code, msg, field


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    application = FastAPI(
        title="Cashflow to Paper Trading API",
        version="0.1.0",
    )

    @application.middleware("http")
    async def request_id_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming = request.headers.get("X-Request-ID", "").strip()
        if incoming and len(incoming) <= 64 and all(c.isalnum() or c in "-_." for c in incoming):
            request_id = incoming
        else:
            request_id = f"req_{uuid.uuid4().hex[:16]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @application.exception_handler(DomainError)
    async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            field=exc.field,
        )

    @application.exception_handler(AuthError)
    async def handle_auth_error(request: Request, exc: AuthError) -> JSONResponse:
        return _error_response(
            request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        code, message, field = _classify_validation_error(request, list(exc.errors()))
        return _error_response(
            request,
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code=code,
            message=message,
            field=field,
        )

    @application.exception_handler(OperationalError)
    async def handle_operational_error(request: Request, exc: OperationalError) -> JSONResponse:
        logger.error(
            "Database unavailable on %s %s (request_id=%s): %s",
            request.method,
            request.url.path,
            _get_request_id(request),
            exc.__class__.__name__,
        )
        return _error_response(
            request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="STORAGE_UNAVAILABLE",
            message=(
                "Database is temporarily unavailable. Retry safely with your original request key."
            ),
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled error on %s %s (request_id=%s)",
            request.method,
            request.url.path,
            _get_request_id(request),
        )
        return _error_response(
            request,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_ERROR",
            message="An unexpected internal error occurred.",
        )

    @application.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/ready", tags=["system"])
    def ready(response: Response) -> dict[str, Any]:
        status_info = readiness_check()
        if not status_info.get("ready"):
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return status_info

    application.include_router(v1_router)
    return application


app = create_app()
