"""Maintenance mode: banner status, routed triggers/schedules, blocked approvals."""

import json
from unittest.mock import MagicMock

import pytest
from core.http import HttpRequest
from routes import maintenance as maintenance_routes
from routes import schedules

from core import maintenance, security, storage


def _settings_table(monkeypatch, values: dict):
    table = MagicMock()

    def get_entity(partition_key, row_key):
        if row_key not in values:
            raise KeyError(row_key)
        return {"value": values[row_key]}

    table.get_entity.side_effect = get_entity
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)
    return table


def test_inactive_by_default(monkeypatch):
    _settings_table(monkeypatch, {})
    assert maintenance.is_active() is False


def test_active_with_custom_message(monkeypatch):
    _settings_table(
        monkeypatch,
        {
            "SYSTEM_MAINTENANCE_MODE": "True",
            "SYSTEM_MAINTENANCE_MESSAGE": " DB upgrade ",
        },
    )
    assert maintenance.get_state() == {"active": True, "message": "DB upgrade"}


def test_active_without_message_uses_default(monkeypatch):
    _settings_table(monkeypatch, {"SYSTEM_MAINTENANCE_MODE": "true"})
    assert maintenance.get_state()["message"] == maintenance.DEFAULT_MESSAGE


def test_lookup_failure_fails_open(monkeypatch):
    def boom(name):
        raise RuntimeError("storage down")

    monkeypatch.setattr(storage, "get_table_client", boom)
    assert maintenance.is_active() is False


def test_state_is_cached_until_invalidated(monkeypatch):
    table = _settings_table(monkeypatch, {"SYSTEM_MAINTENANCE_MODE": "true"})
    maintenance.get_state()
    calls = table.get_entity.call_count
    maintenance.get_state()
    assert table.get_entity.call_count == calls

    maintenance.invalidate()
    maintenance.get_state()
    assert table.get_entity.call_count > calls


def test_status_endpoint_requires_authentication(monkeypatch):
    monkeypatch.setattr(
        security,
        "get_authenticated_user",
        lambda req: (None, maintenance_routes.HttpResponse("no", status_code=401)),
    )
    res = maintenance_routes.maintenance_status(HttpRequest("GET", "https://x/m"))
    assert res.status_code == 401


def test_status_endpoint_returns_state_to_any_role(monkeypatch):
    monkeypatch.setattr(
        security, "get_authenticated_user", lambda req: ({"role": "VIEWER"}, None)
    )
    _settings_table(monkeypatch, {"SYSTEM_MAINTENANCE_MODE": "true"})

    res = maintenance_routes.maintenance_status(HttpRequest("GET", "https://x/m"))

    assert res.status_code == 200
    assert json.loads(res.get_body())["active"] is True


@pytest.fixture
def active(monkeypatch):
    monkeypatch.setattr(maintenance, "is_active", lambda: True)


def test_scheduled_run_is_routed_not_enqueued(monkeypatch, active):
    queue = MagicMock()
    sent = []
    queue.send_message.side_effect = sent.append
    monkeypatch.setattr(storage, "get_queue_client", lambda *a, **k: queue)
    log_table = MagicMock()

    exec_id = schedules._dispatch_schedule_run(
        MagicMock(),
        log_table,
        {},
        {"RowKey": "s1", "name": "n", "runbook": "rb.sh", "worker_pool": "p"},
    )

    assert exec_id
    assert len(sent) == 1
    assert json.loads(sent[0])["status"] == "routed"
    log_table.create_entity.assert_not_called()
