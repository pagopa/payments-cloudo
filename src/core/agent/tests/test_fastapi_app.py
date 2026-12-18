import asyncio
import json
from unittest.mock import patch

import service
from fastapi.testclient import TestClient
from fastapi_app import (
    _admin_host_status,
    _admin_warmup,
    _configure_runtime_logging,
    app,
    lifespan,
)


def test_configure_runtime_logging():
    _configure_runtime_logging()


def test_admin_endpoints():
    warmup_resp = _admin_warmup()
    assert warmup_resp.status_code == 200
    assert json.loads(warmup_resp.body.decode()) == {"status": "ok"}

    host_resp = _admin_host_status()
    assert host_resp.status_code == 200
    assert json.loads(host_resp.body.decode()) == {"state": "Running"}


def test_startup_shutdown():
    async def _run():
        with patch("fastapi_app._start_background_workers") as mock_start, patch(
            "fastapi_app._stop_background_workers"
        ) as mock_stop:
            async with lifespan(app):
                assert mock_start.called
                assert not mock_stop.called
            assert mock_stop.called

    asyncio.run(_run())


def test_healthz_endpoint():
    client = TestClient(app)
    res = client.get("/api/healthz")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "agent"
    assert "time" in body


def test_analyze_endpoint_rejects_invalid_json():
    client = TestClient(app)
    res = client.post(
        "/api/analyze",
        content="not-json",
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 400
    assert "error" in res.json()


def test_analyze_endpoint_delegates_to_service(monkeypatch):
    monkeypatch.setattr(
        service,
        "analyze_failed_runbook_payload",
        lambda body: {"exec_id": body.get("exec_id")},
    )

    client = TestClient(app)
    res = client.post("/api/analyze", json={"exec_id": "abc"})

    assert res.status_code == 200
    assert res.json() == {"exec_id": "abc"}
