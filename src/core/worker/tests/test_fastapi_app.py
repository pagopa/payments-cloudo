import asyncio
import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient


def test_configure_runtime_logging():
    from fastapi_app import _configure_runtime_logging

    _configure_runtime_logging()


def test_admin_endpoints():
    from fastapi_app import _admin_host_status, _admin_warmup

    warmup_resp = _admin_warmup()
    assert warmup_resp.status_code == 200
    assert json.loads(warmup_resp.body.decode()) == {"status": "ok"}

    host_resp = _admin_host_status()
    assert host_resp.status_code == 200
    assert json.loads(host_resp.body.decode()) == {"state": "Running"}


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


def test_processes_route_requires_authorization():
    from fastapi_app import app

    client = TestClient(app)
    res = client.get("/api/processes")
    assert res.status_code == 401


def test_process_queue_message_renews_lease_until_done():
    import time

    import fastapi_app

    queue = MagicMock()
    queue.update_message.side_effect = [
        MagicMock(pop_receipt=f"receipt-{i}") for i in range(1, 100)
    ]
    msg = MagicMock(id="msg-1", pop_receipt="receipt-0", content='{"exec_id": "x"}')

    def slow_runbook(_payload):
        time.sleep(0.35)

    with (
        patch.object(fastapi_app, "get_queue_client", return_value=queue),
        patch.object(fastapi_app, "QUEUE_VISIBILITY_RENEW_SECONDS", 0.1),
        patch.object(fastapi_app.runbooks, "process_runbook", side_effect=slow_runbook),
    ):
        fastapi_app._process_queue_message(msg)

    assert queue.update_message.call_count >= 2
    first = queue.update_message.call_args_list[0]
    assert first.args == ("msg-1", "receipt-0")
    assert first.kwargs["visibility_timeout"] == fastapi_app.QUEUE_VISIBILITY_TIMEOUT
    last_receipt = f"receipt-{queue.update_message.call_count}"
    queue.delete_message.assert_called_once_with("msg-1", last_receipt)
