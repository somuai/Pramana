"""Structured logging, X-Request-ID propagation, and OpenTelemetry setup."""

from __future__ import annotations

import contextvars
import logging
import uuid
from typing import Any

import structlog
from fastapi import FastAPI, Request, Response
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)


def _inject_correlation_ids(
    logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Attach X-Request-ID and active OTel trace/span IDs to every log record."""
    event_dict["request_id"] = request_id_ctx.get()
    span = trace.get_current_span()
    ctx = span.get_span_context() if span is not None else None
    if ctx is not None and ctx.is_valid:
        event_dict["trace_id"] = format(ctx.trace_id, "032x")
        event_dict["span_id"] = format(ctx.span_id, "016x")
    return event_dict


def configure_logging_and_telemetry(service_name: str, log_level: str = "INFO") -> None:
    """Initialize structlog JSON logging and OpenTelemetry tracer provider."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", level=level)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            _inject_correlation_ids,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        resource = Resource.create({"service.name": service_name})
        trace.set_tracer_provider(TracerProvider(resource=resource))


def get_tracer(name: str = "pramana") -> trace.Tracer:
    """Return an OpenTelemetry tracer for manual async span instrumentation."""
    return trace.get_tracer(name)


def bind_request_id(req_id: str | None = None) -> tuple[str, contextvars.Token[str]]:
    """Bind a request ID into the async ContextVar for HTTP or WebSocket scope."""
    resolved = (req_id or "").strip() or uuid.uuid4().hex
    token = request_id_ctx.set(resolved)
    span = trace.get_current_span()
    if span is not None and span.is_recording():
        span.set_attribute("pramana.request_id", resolved)
    return resolved, token


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Propagate X-Request-ID across request logs, OTel spans, and HTTP responses."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        req_id, token = bind_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = req_id
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            return response
        finally:
            request_id_ctx.reset(token)


def instrument_fastapi(app: FastAPI) -> None:
    """Attach FastAPI middleware and OpenTelemetry instrumentation."""
    app.add_middleware(RequestIDMiddleware)
    FastAPIInstrumentor.instrument_app(app)
