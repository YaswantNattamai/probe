"""Prometheus metrics shared across the app."""

from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter("probe_http_requests_total", "HTTP requests", ["method", "route", "status"])
PROVIDER_LATENCY = Histogram(
    "probe_provider_latency_seconds",
    "Latency of provider calls",
    ["provider", "operation"],
    buckets=(0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10, 30),
)
PROVIDER_ERRORS = Counter(
    "probe_provider_errors_total", "Provider call failures", ["provider", "operation"]
)
