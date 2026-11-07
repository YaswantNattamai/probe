"""Prometheus metrics shared across the app."""

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("probe_http_requests_total", "HTTP requests", ["method", "route", "status"])
PROVIDER_LATENCY = Histogram(
    "probe_provider_latency_seconds",
    "Latency of provider calls",
    ["provider", "operation"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10, 30),
)
PROVIDER_ERRORS = Counter(
    "probe_provider_errors_total", "Provider call failures", ["provider", "operation"]
)
WS_CONNECTIONS = Gauge("probe_ws_connections", "Open interview WebSocket connections")
HTTP_LATENCY = Histogram(
    "probe_http_request_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
FEEDBACK = Counter("probe_feedback_total", "Report usefulness ratings", ["useful"])
SESSIONS_COMPLETED = Counter("probe_sessions_completed_total", "Interviews that ended", ["reason"])
