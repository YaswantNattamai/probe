"""Generates monitoring/grafana/dashboards/probe.json (run after changing panels)."""

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}


def q(expr: str, legend: str) -> dict:
    return {"datasource": DS, "expr": expr, "legendFormat": legend}


def p95(metric: str, by: str = "", where: str = "") -> str:
    group = f"le{', ' + by if by else ''}"
    return f"histogram_quantile(0.95, sum by ({group}) (rate({metric}_bucket{where}[5m])))"


def p50(metric: str, where: str = "") -> str:
    return f"histogram_quantile(0.5, sum by (le) (rate({metric}_bucket{where}[5m])))"


panels: list[dict] = []
y = 0


def stat(title: str, expr: str, unit: str, x: int) -> None:
    panels.append({
        "type": "stat", "title": title, "datasource": DS, "gridPos": {"x": x, "y": y, "w": 6, "h": 4},
        "targets": [q(expr, title)],
        "fieldConfig": {"defaults": {"unit": unit, "decimals": 2}, "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "graphMode": "area"},
    })


def series(title: str, targets: list[dict], unit: str, x: int, w: int = 12) -> None:
    panels.append({
        "type": "timeseries", "title": title, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": 8}, "targets": targets,
        "fieldConfig": {"defaults": {"unit": unit, "custom": {"lineWidth": 2}}, "overrides": []},
        "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
    })


stat("Open interview connections", "sum(probe_ws_connections)", "short", 0)
stat("Turns per minute", "sum(rate(probe_turn_latency_seconds_count[5m])) * 60", "short", 6)
stat("Voice-to-voice p95", p95("probe_turn_latency_seconds", where='{mode="voice"}'), "s", 12)
stat("Provider errors / min", "(sum(rate(probe_provider_errors_total[5m])) or vector(0)) * 60", "short", 18)
y += 4
series("Voice-to-voice latency (end of speech -> first audio)", [
    q(p50("probe_turn_latency_seconds", '{mode="voice"}'), "p50"),
    q(p95("probe_turn_latency_seconds", where='{mode="voice"}'), "p95"),
], "s", 0)
series("Text mode latency (answer -> first caption)", [
    q(p50("probe_turn_latency_seconds", '{mode="text"}'), "p50"),
    q(p95("probe_turn_latency_seconds", where='{mode="text"}'), "p95"),
], "s", 12)
y += 8
series("Where the time goes: p95 per stage", [
    q(p95("probe_turn_stage_seconds", by="stage"), "{{stage}}"),
], "s", 0)
series("Provider call latency p95", [
    q(p95("probe_provider_latency_seconds", by="provider, operation"), "{{provider}} {{operation}}"),
], "s", 12)
y += 8
series("HTTP requests / s by status", [
    q('sum by (status) (rate(probe_http_requests_total[5m]))', "{{status}}"),
], "reqps", 0, 8)
series("HTTP p95 by route", [
    q(p95("probe_http_request_seconds", by="route"), "{{route}}"),
], "s", 8, 8)
series("Provider errors / min", [
    q("sum by (provider, operation) (rate(probe_provider_errors_total[5m])) * 60", "{{provider}} {{operation}}"),
], "short", 16, 8)

for i, panel in enumerate(panels, start=1):
    panel["id"] = i
    for j, target in enumerate(panel["targets"]):
        target["refId"] = chr(ord("A") + j)  # unique per panel (duplicates break the panel)

dashboard = {
    "uid": "probe", "title": "Probe", "tags": ["probe"], "timezone": "browser",
    "schemaVersion": 39, "version": 1, "refresh": "10s",
    "time": {"from": "now-30m", "to": "now"}, "panels": panels,
}
out = Path(__file__).parent / "grafana" / "dashboards" / "probe.json"
out.write_text(json.dumps(dashboard, indent=2), encoding="utf-8")
print("wrote", out, len(panels), "panels")
