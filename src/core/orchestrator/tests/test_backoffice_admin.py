"""Backoffice admin: config doctor, users/tokens/sessions, retention, queues."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from azure.core.exceptions import ResourceNotFoundError
from core.http import HttpRequest
from routes import backoffice_admin as ba

from core import audit, security, storage


def _req(params=None, body=None, route=None):
    return HttpRequest(
        "POST" if body is not None else "GET",
        "http://x",
        params=params or {},
        route_params=route or {},
        body=json.dumps(body).encode() if body is not None else b"",
    )


@pytest.fixture
def as_role(monkeypatch):
    def _set(role):
        monkeypatch.setattr(
            security,
            "get_authenticated_user",
            lambda req: ({"role": role, "username": "root"}, None),
        )

    _set("ADMIN")
    monkeypatch.setattr(audit, "log_audit", MagicMock())
    return _set


def _body(res):
    return json.loads(res.get_body())


# ---- doctor


def _fake_tables(monkeypatch, **tables):
    def get(name, *a, **k):
        t = MagicMock()
        t.list_entities.return_value = tables.get(name, [])
        return t

    monkeypatch.setattr(storage, "get_table_client", get)


def _worker(pool="pool", age_s=10, team="default"):
    seen = (datetime.now(timezone.utc) - timedelta(seconds=age_s)).isoformat()
    return {
        "PartitionKey": pool,
        "RowKey": "w",
        "LastSeen": seen,
        "Queue": "q",
        "team": team,
    }


def _doctor(monkeypatch, **tables):
    _fake_tables(monkeypatch, **tables)
    monkeypatch.setattr(ba, "_team_notification_problems", lambda team: [])
    monkeypatch.setattr(
        ba.maintenance, "get_state", lambda: {"active": False, "message": ""}
    )
    monkeypatch.setattr(ba, "_read_autoclose_minutes", lambda: 0)
    monkeypatch.setattr(ba, "SESSION_SECRET", "x")
    return {c["id"]: c for c in ba.run_doctor()}


def test_doctor_flags_schema_without_worker_and_offline_pool(monkeypatch):
    schemas = [
        {"RowKey": "a", "runbook": "r", "worker": "ghost", "team": "default"},
        {"RowKey": "b", "runbook": "r", "worker": "pool", "team": "default"},
        {
            "RowKey": "c",
            "runbook": "r",
            "worker": "pool",
            "team": "default",
            "enabled": "false",
        },
    ]
    checks = _doctor(
        monkeypatch, RunbookSchemas=schemas, WorkersRegistry=[_worker(age_s=900)]
    )
    assert checks["schema_workers"]["items"] == ["a: no worker registered for 'ghost'"]
    assert checks["schema_offline"]["items"] == ["b: every 'pool' worker is offline"]


def test_doctor_all_clear_and_info_checks(monkeypatch):
    schemas = [{"RowKey": "a", "runbook": "r", "worker": "pool", "team": "default"}]
    checks = _doctor(monkeypatch, RunbookSchemas=schemas, WorkersRegistry=[_worker()])
    assert checks["schema_workers"]["status"] == "ok"
    assert checks["schema_offline"]["status"] == "ok"
    assert checks["autoclose"]["status"] == "info"


def test_doctor_schedules_users_and_legacy_tokens(monkeypatch):
    schedules = [
        {
            "PartitionKey": "Schedule",
            "RowKey": "s1",
            "name": "nightly",
            "runbook": "r",
            "worker_pool": "nope",
        },
    ]
    users = [
        {
            "PartitionKey": "Operator",
            "RowKey": "old",
            "api_token": "cloudo_plain",
            "team": "default",
            "role": "ADMIN",
        },
        {
            "PartitionKey": "Operator",
            "RowKey": "new",
            "api_token": "sha256:abc",
            "team": "ghost-team",
            "role": "PENDING",
        },
    ]
    checks = _doctor(monkeypatch, CloudoSchedules=schedules, CloudoUsers=users)
    assert checks["schedules"]["items"] == ["nightly: worker pool 'nope' is missing"]
    assert checks["legacy_tokens"]["items"] == ["old: API token stored in clear"]
    assert checks["users_pending"]["count"] == 1
    assert checks["users_team"]["items"] == ["new: team 'ghost-team' does not exist"]


def test_doctor_requires_admin(as_role):
    as_role("OPERATOR")
    assert ba.doctor(_req()).status_code == 403


# ---- users / sessions


def test_users_view_hides_token_and_marks_legacy(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = [
        {"RowKey": "a", "role": "ADMIN", "api_token": "plain"},
        {"RowKey": "b", "role": "VIEWER", "api_token": "sha256:x"},
        {"RowKey": "c", "role": "VIEWER"},
    ]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    res = ba.users_overview(_req())
    assert "plain" not in res.get_body().decode()
    flags = {
        u["username"]: (u["has_api_token"], u["legacy_token"])
        for u in _body(res)["users"]
    }
    assert flags == {"a": (True, True), "b": (True, False), "c": (False, False)}


def test_secure_tokens_hashes_only_plaintext(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = [
        {"RowKey": "a", "api_token": "plain"},
        {"RowKey": "b", "api_token": "sha256:x"},
    ]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    assert _body(ba.secure_tokens(_req(body={})))["hashed"] == 1
    sent = table.update_entity.call_args.kwargs["entity"]
    assert sent["api_token"] == security.hash_api_token("plain")


def test_revoke_token_removes_it(as_role, monkeypatch):
    table = MagicMock()
    table.get_entity.return_value = {
        "PartitionKey": "Operator",
        "RowKey": "a",
        "api_token": "x",
        "role": "ADMIN",
    }
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    res = ba.revoke_token(_req(body={}, route={"username": "a"}))
    assert res.status_code == 200
    assert "api_token" not in table.update_entity.call_args.kwargs["entity"]


def test_revoke_token_unknown_user_and_bad_name(as_role, monkeypatch):
    table = MagicMock()
    table.get_entity.side_effect = ResourceNotFoundError("nope")
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    assert (
        ba.revoke_token(_req(body={}, route={"username": "ghost"})).status_code == 404
    )
    assert ba.revoke_token(_req(body={}, route={"username": "a b;"})).status_code == 400


def test_revoke_sessions_sets_marker(as_role, monkeypatch):
    table = MagicMock()
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    res = ba.revoke_sessions(_req(body={}, route={"username": "a"}))
    assert res.status_code == 200
    assert table.update_entity.call_args.kwargs["entity"]["sessions_valid_after"]


def test_refresh_session_rejects_tokens_issued_before_revocation(monkeypatch):
    now = datetime.now(timezone.utc)
    issued = now - timedelta(hours=1)
    session = {
        "username": "a",
        "expires_at": (issued + security.SESSION_TTL).isoformat(),
    }
    table = MagicMock()
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    table.get_entity.return_value = {
        "role": "ADMIN",
        "team": "default",
        "sessions_valid_after": now.isoformat(),
    }
    assert security.refresh_session(session) is None
    # a session issued after the marker is fine
    table.get_entity.return_value = {
        "role": "ADMIN",
        "team": "default",
        "sessions_valid_after": (issued - timedelta(minutes=5)).isoformat(),
    }
    assert security.refresh_session(session)["role"] == "ADMIN"
    # no marker: unchanged behaviour
    table.get_entity.return_value = {"role": "ADMIN", "team": "default"}
    assert security.refresh_session(session)["role"] == "ADMIN"


def test_refresh_session_fails_closed_on_unparsable_marker(monkeypatch):
    table = MagicMock()
    table.get_entity.return_value = {"role": "ADMIN", "sessions_valid_after": "garbage"}
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    assert (
        security.refresh_session(
            {"username": "a", "expires_at": "2099-01-01T00:00:00+00:00"}
        )
        is None
    )


# ---- retention


def test_retention_rejects_short_windows(as_role):
    assert ba.retention_preview(_req(params={"olderThanDays": "7"})).status_code == 400
    assert (
        ba.retention_purge(
            _req(body={"olderThanDays": 7, "confirm": "PURGE"})
        ).status_code
        == 400
    )


def test_retention_preview_counts(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = [
        {"PartitionKey": "20250101"},
        {"PartitionKey": "20250101"},
        {"PartitionKey": "20250102"},
    ]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    out = _body(ba.retention_preview(_req(params={"olderThanDays": "90"})))
    assert (
        out["rows"] == 3
        and out["days_affected"] == 2
        and out["oldest_partition"] == "20250101"
    )
    assert "PartitionKey lt" in table.query_entities.call_args.kwargs["query_filter"]


def test_purge_requires_typed_confirmation(as_role, monkeypatch):
    table = MagicMock()
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    res = ba.retention_purge(_req(body={"olderThanDays": 90}))
    assert res.status_code == 400
    table.submit_transaction.assert_not_called()


def test_purge_deletes_rows_and_blobs_in_batches(as_role, monkeypatch):
    rows = [
        {
            "PartitionKey": "20250101",
            "RowKey": f"r{i}",
            "Log": "blobref://runbook-logs/20250101/e/x.log" if i == 0 else "text",
        }
        for i in range(120)
    ]
    table = MagicMock()
    table.query_entities.return_value = rows
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    blob_service = MagicMock()
    monkeypatch.setattr(storage, "get_blob_service", lambda *a, **k: blob_service)
    out = _body(
        ba.retention_purge(_req(body={"olderThanDays": 90, "confirm": "PURGE"}))
    )
    assert (
        out["deleted"] == 120
        and out["blobs_deleted"] == 1
        and out["remaining"] is False
    )
    assert table.submit_transaction.call_count == 2  # 100 + 20
    blob_service.get_blob_client.assert_called_once()


# ---- queues


def _queues(monkeypatch, messages=None, depth=4):
    monkeypatch.setattr(ba, "known_queue_names", lambda: ["cloudo-notification", "q-w"])
    client = MagicMock()
    client.peek_messages.return_value = messages or []
    client.get_queue_properties.return_value.approximate_message_count = depth
    monkeypatch.setattr(storage, "get_queue_client", lambda *a, **k: client)
    return client


def test_peek_whitelists_fields_and_hides_credentials(as_role, monkeypatch):
    msg = SimpleNamespace(
        id="1",
        inserted_on=None,
        dequeue_count=2,
        content=json.dumps(
            {
                "exec_id": "e1",
                "runbook": "rb",
                "routing_info": {"slack_token": "xoxb-SECRET"},
                "run_args": "--x",
            }
        ),
    )
    _queues(monkeypatch, [msg])
    res = ba.peek_queue(_req(route={"name": "q-w"}))
    text = res.get_body().decode()
    assert "xoxb-SECRET" not in text and "--x" not in text
    assert _body(res)["messages"][0]["exec_id"] == "e1"


def test_queue_actions_only_on_known_queues(as_role, monkeypatch):
    _queues(monkeypatch)
    assert ba.peek_queue(_req(route={"name": "someone-elses"})).status_code == 404
    assert (
        ba.purge_queue(
            _req(body={"confirm": "x"}, route={"name": "../etc"})
        ).status_code
        == 404
    )


def test_purge_queue_needs_name_confirmation(as_role, monkeypatch):
    client = _queues(monkeypatch, depth=7)
    assert (
        ba.purge_queue(_req(body={"confirm": "yes"}, route={"name": "q-w"})).status_code
        == 400
    )
    client.clear_messages.assert_not_called()
    out = _body(ba.purge_queue(_req(body={"confirm": "q-w"}, route={"name": "q-w"})))
    assert out["discarded"] == 7
    client.clear_messages.assert_called_once()
