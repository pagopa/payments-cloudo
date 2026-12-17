import asyncio
import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient


def test_configure_runtime_logging():
    from fastapi_app import _configure_runtime_logging

    _configure_runtime_logging()


def test_app_endpoints():
    from fastapi_app import _admin_host_status, _admin_warmup

    resp = _admin_warmup()
    assert resp.status_code == 200
    assert json.loads(resp.body.decode()) == {"status": "ok"}

    resp = _admin_host_status()
    assert resp.status_code == 200
    assert json.loads(resp.body.decode()) == {"state": "Running"}


def test_startup_shutdown():
    from fastapi_app import app, lifespan

    async def _run():
        with patch("fastapi_app._start_background_workers") as mock_start, patch(
            "fastapi_app._stop_background_workers"
        ) as mock_stop:
            async with lifespan(app):
                assert mock_start.called
                assert not mock_stop.called
            assert mock_stop.called

    asyncio.run(_run())


def test_healthz_route_is_wired_up():
    from fastapi_app import app

    client = TestClient(app)
    res = client.get("/api/healthz")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_worker_cleanup_tolerates_concurrent_delete(monkeypatch):
    from azure.core.exceptions import ResourceNotFoundError
    from routes import workers

    from core import storage

    table = MagicMock()
    table.query_entities.return_value = [
        {"PartitionKey": "p", "RowKey": "gone"},
        {"PartitionKey": "p", "RowKey": "alive"},
    ]
    table.delete_entity.side_effect = [ResourceNotFoundError("x"), None]
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)

    workers.worker_cleanup()

    assert table.delete_entity.call_count == 2
