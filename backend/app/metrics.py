"""Low-cardinality Prometheus metrics for the application."""

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from starlette.requests import Request


class ApplicationMetrics:
    """Application-owned metrics, isolated from process and default collectors."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=True)
        self.http_requests = Counter(
            "http_requests_total",
            "Total HTTP requests handled by the application.",
            ("method", "endpoint", "status_code"),
            registry=self.registry,
        )
        self.http_request_duration = Histogram(
            "http_request_duration_seconds",
            "HTTP request duration in seconds.",
            ("method", "endpoint", "status_code"),
            registry=self.registry,
        )
        self.investigations = Counter(
            "investigation_executions_total",
            "Total investigation executions.",
            ("outcome",),
            registry=self.registry,
        )
        self.investigation_duration = Histogram(
            "investigation_duration_seconds",
            "Investigation execution duration in seconds.",
            ("outcome",),
            registry=self.registry,
        )

    @staticmethod
    def endpoint_label(request: Request) -> str:
        route = request.scope.get("route")
        route_name = getattr(route, "name", None)
        return route_name if isinstance(route_name, str) else "unmatched"

    def record_http_request(
        self,
        method: str,
        endpoint: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        known_methods = {
            "GET",
            "HEAD",
            "POST",
            "PUT",
            "DELETE",
            "CONNECT",
            "OPTIONS",
            "TRACE",
            "PATCH",
        }
        method_label = method if method in known_methods else "OTHER"
        labels = (method_label, endpoint, str(status_code))
        self.http_requests.labels(*labels).inc()
        self.http_request_duration.labels(*labels).observe(duration_seconds)

    def record_investigation(
        self,
        outcome: str,
        duration_seconds: float,
    ) -> None:
        self.investigations.labels(outcome=outcome).inc()
        self.investigation_duration.labels(outcome=outcome).observe(
            duration_seconds
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)

    @staticmethod
    def content_type() -> str:
        return CONTENT_TYPE_LATEST
