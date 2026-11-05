from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_healthz() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/healthz")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_readyz_with_running_services() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/readyz")
    assert r.json()["checks"] == {"postgres": "ok", "redis": "ok"}


async def test_metrics_exposed() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/metrics")
    assert r.status_code == 200 and "probe_provider_latency_seconds" in r.text


async def test_http_requests_are_counted_by_route_template() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        await c.get("/healthz")
        await c.get("/sessions/00000000-0000-0000-0000-000000000000")  # 401, but templated
        text = (await c.get("/metrics")).text
    assert 'probe_http_requests_total{method="GET",route="/healthz",status="200"}' in text
    assert 'route="/sessions/{session_id}"' in text and "00000000" not in text
    assert "probe_ws_connections" in text
