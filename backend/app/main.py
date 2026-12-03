"""FastAPI application entry point."""

import logging
import re
from time import perf_counter
from uuid import uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.database import Database, load_database_url
from app.metrics import ApplicationMetrics
from app.mcp_client.status_service import MCPStatusService
from app.api.routes import (
    auth_router,
    database_router,
    health_router,
    history_router,
    investigation_router,
    investigation_history_router,
    log_router,
    metrics_router,
    mcp_router,
)
from app.config import Settings
from app.schemas.api import APIErrorResponse
from app.security.auth import require_authenticated_user
from app.security.rate_limit import InMemoryRateLimiter
from app.services.investigation_service import InvestigationServiceError
from app.utils.logger import configure_logging, request_id_context

logger = logging.getLogger(__name__)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def _request_id(request: Request) -> str:
    return (
        getattr(request.state, "request_id", None)
        or request_id_context.get()
        or uuid4().hex
    )


def _error_response(
    request: Request,
    detail: str,
    status_code: int,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    payload = APIErrorResponse(
        detail=detail,
        request_id=_request_id(request),
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(),
        headers={
            **(headers or {}),
            "X-Request-ID": payload.request_id,
        },
    )


_AUTO_DATABASE = object()


def create_app(
    settings: Settings | None = None,
    database: Database | None | object = _AUTO_DATABASE,
) -> FastAPI:
    configure_logging()
    application_settings = settings or Settings.from_environment()
    if database is _AUTO_DATABASE:
        database_url = load_database_url()
        configured_database = (
            Database(database_url) if database_url is not None else None
        )
    elif isinstance(database, Database) or database is None:
        configured_database = database
    else:
        configured_database = None
    docs_enabled = application_settings.app_environment in {
        "development",
        "test",
    }
    api = FastAPI(
        title=application_settings.application_name,
        version=application_settings.application_version,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    api.state.settings = application_settings
    api.state.database = configured_database
    api.state.metrics = ApplicationMetrics()
    api.state.rate_limiter = InMemoryRateLimiter()
    api.state.mcp_status_service = MCPStatusService()

    if application_settings.cors_origins:
        api.add_middleware(
            CORSMiddleware,
            allow_origins=list(application_settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
            expose_headers=[
                "X-Request-ID",
                "X-Investigation-ID",
                "Content-Disposition",
            ],
        )

    @api.middleware("http")
    async def correlate_request(request: Request, call_next):
        candidate = request.headers.get("X-Request-ID", "")
        request_id = (
            candidate
            if _REQUEST_ID_PATTERN.fullmatch(candidate)
            else uuid4().hex
        )
        request.state.request_id = request_id
        token = request_id_context.set(request_id)
        started = perf_counter()
        status_code = 500
        logger.info(
            "http_request_started",
            extra={
                "event": "http_request_started",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
            },
        )
        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception as error:
            logger.error(
                "http_request_failed",
                extra={
                    "event": "http_request_failed",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "exception_type": type(error).__name__,
                },
            )
            raise
        finally:
            request_id_context.reset(token)
            if request.url.path != "/metrics":
                api.state.metrics.record_http_request(
                    request.method,
                    api.state.metrics.endpoint_label(request),
                    status_code,
                    perf_counter() - started,
                )

        response.headers["X-Request-ID"] = request_id
        logger.info(
            "http_request_completed",
            extra={
                "event": "http_request_completed",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            },
        )
        return response

    @api.get(
        "/metrics",
        include_in_schema=False,
        dependencies=[Depends(require_authenticated_user)],
    )
    def prometheus_metrics(request: Request) -> Response:
        metrics = request.app.state.metrics
        return Response(
            content=metrics.render(),
            media_type=metrics.content_type(),
        )

    @api.exception_handler(InvestigationServiceError)
    async def investigation_error_handler(
        request: Request,
        error: InvestigationServiceError,
    ) -> JSONResponse:
        logger.error(
            "investigation_api_error",
            extra={
                "event": "investigation_api_error",
                "request_id": _request_id(request),
                "exception_type": type(error).__name__,
            },
        )
        return _error_response(
            request,
            error.public_detail,
            error.status_code,
        )

    @api.exception_handler(RequestValidationError)
    async def request_validation_error_handler(
        request: Request,
        _error: RequestValidationError,
    ) -> JSONResponse:
        return _error_response(request, "Request validation failed.", 422)

    @api.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request,
        error: StarletteHTTPException,
    ) -> JSONResponse:
        details = {
            404: "The requested resource was not found.",
            405: "The requested method is not allowed.",
        }
        if error.status_code == 429:
            detail = (
                error.detail
                if isinstance(error.detail, str)
                else "Rate limit exceeded. Try again later."
            )
            retry_after = (error.headers or {}).get("Retry-After")
            headers = {"Retry-After": retry_after} if retry_after else None
        else:
            detail = details.get(
                error.status_code,
                "The request could not be completed.",
            )
            headers = (
                {"WWW-Authenticate": "Bearer"}
                if error.status_code == 401
                else None
            )
        return _error_response(
            request,
            detail,
            error.status_code,
            headers=headers,
        )

    @api.exception_handler(Exception)
    async def unexpected_error_handler(
        request: Request,
        error: Exception,
    ) -> JSONResponse:
        logger.error(
            "unhandled_application_error",
            extra={
                "event": "unhandled_application_error",
                "request_id": _request_id(request),
                "exception_type": type(error).__name__,
            },
        )
        return _error_response(
            request,
            "An internal server error occurred.",
            500,
        )

    api.include_router(health_router, prefix="/api/v1")
    api.include_router(auth_router, prefix="/api/v1")
    protected_dependencies = [Depends(require_authenticated_user)]
    api.include_router(
        database_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    api.include_router(
        investigation_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    api.include_router(
        investigation_history_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    api.include_router(
        history_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    api.include_router(
        metrics_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    api.include_router(
        log_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    api.include_router(
        mcp_router,
        prefix="/api/v1",
        dependencies=protected_dependencies,
    )
    if configured_database is not None:
        api.router.add_event_handler("shutdown", configured_database.dispose)
    return api


app = create_app()