"""Admin backoffice: stuck detection, forced close, AI re-analysis."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from core.http import HttpRequest
from routes import backoffice

from core import audit, security, storage

ROME = ZoneInfo("Europe/Rome")


def _ago(minutes: int) -> str:
    return (
        datetime.now(timezone.utc).astimezone(ROME) - timedelta(minutes=minutes)
    ).strftime("%Y-%m-%d %H:%M:%S")


def _row(status, minutes_ago, **extra):
    row = {
        "PartitionKey": "20260101",
        "RowKey": f"e1_{status}",
        "ExecId": "e1",
        "Status": status,
        "RequestedAt": _ago(minutes_ago),
        "Runbook": "rb",
        "team": "default",
    }
    row.update(extra)
    return row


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


def test_classify_running_old_is_stuck():
    now = datetime.now(timezone.utc)
    item = backoffice.classify_stuck(_row("running", 90), 30, now)
    assert item["reason"] == "no_progress" and item["age_minutes"] >= 89


def test_classify_recent_or_terminal_is_healthy():
    now = datetime.now(timezone.utc)
    assert backoffice.classify_stuck(_row("running", 5), 30, now) is None
    assert backoffice.classify_stuck(_row("succeeded", 500), 30, now) is None
    assert backoffice.classify_stuck(_row("routed", 500), 30, now) is None


def test_pending_approval_waits_until_expiry():
    now = datetime.now(timezone.utc)
    waiting = _row(
        "pending",
        500,
        ApprovalRequired=True,
        ApprovalExpiresAt=(now + timedelta(hours=1)).isoformat(),
    )
    expired = _row(
        "pending",
        500,
        ApprovalRequired=True,
        ApprovalExpiresAt=(now - timedelta(hours=1)).isoformat(),
    )
    assert backoffice.classify_stuck(waiting, 30, now) is None
    assert backoffice.classify_stuck(expired, 30, now)["reason"] == "approval_expired"


def test_non_admin_forbidden(as_role):
    as_role("OPERATOR")
    res = backoffice.overview(_req())
    assert res.status_code == 403


def test_close_writes_terminal_row(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = [_row("accepted", 120)]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    res = backoffice.close_execution(
        _req(
            body={"partition": "20260101", "status": "failed", "reason": "worker died"},
            route={"exec_id": "e1"},
        )
    )
    assert res.status_code == 200
    entity = table.upsert_entity.call_args.kwargs["entity"]
    assert entity["Status"] == "failed" and entity["RowKey"] == "e1_failed"
    assert "worker died" in entity["Log"]


def test_close_rejects_finished_execution(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = [_row("accepted", 120), _row("succeeded", 100)]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    res = backoffice.close_execution(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 409
    table.upsert_entity.assert_not_called()


def test_close_validates_input(as_role):
    res = backoffice.close_execution(
        _req(body={"partition": "bad"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 400
    res = backoffice.close_execution(
        _req(
            body={"partition": "20260101", "status": "succeeded"},
            route={"exec_id": "e1"},
        )
    )
    assert res.status_code == 400


def test_reanalyze_requires_agent(as_role, monkeypatch):
    monkeypatch.setattr(backoffice.ai_triage, "_agent_enabled", lambda: False)
    res = backoffice.reanalyze(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 409


def test_reanalyze_enqueues_failed_execution(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = [_row("failed", 10, Log="boom")]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    monkeypatch.setattr(backoffice.ai_triage, "_agent_enabled", lambda: True)
    enqueue = MagicMock()
    monkeypatch.setattr(backoffice.ai_triage, "enqueue_analysis", enqueue)
    res = backoffice.reanalyze(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 200
    assert enqueue.call_args.kwargs["logs_raw"] == "boom"
    assert enqueue.call_args.kwargs["status_label"] == "failed"


def test_reanalyze_without_partition_searches_recent_days(as_role, monkeypatch):
    table = MagicMock()
    table.query_entities.side_effect = [[], [_row("error", 10, Log="x")]]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    monkeypatch.setattr(backoffice.ai_triage, "_agent_enabled", lambda: True)
    monkeypatch.setattr(backoffice.ai_triage, "enqueue_analysis", MagicMock())
    res = backoffice.reanalyze(_req(body={}, route={"exec_id": "e1"}))
    assert res.status_code == 200


# ---- requeue / health / auto-close ----

SCHEMA = {
    "PartitionKey": "s",
    "RowKey": "rb1",
    "Id": "rb1",
    "Name": "n",
    "Runbook": "rb",
    "Worker": "w",
    "Enabled": "true",
}


def _patch_requeue(monkeypatch, latest_rows, queue="q-w", maintenance_on=False):
    table = MagicMock()
    table.query_entities.return_value = latest_rows
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    monkeypatch.setattr(backoffice.maintenance, "is_active", lambda: maintenance_on)
    monkeypatch.setattr(storage, "query_table_rows", lambda *a, **k: "[]")
    monkeypatch.setattr(storage, "rows_from_binding", lambda r: [SCHEMA])
    monkeypatch.setattr(backoffice.worker_routing, "worker_routing", lambda w, s: queue)
    enqueue = MagicMock()
    monkeypatch.setattr(storage, "enqueue_queue_payload", enqueue)
    return table, enqueue


def _accepted(**extra):
    return _row("accepted", 40, Id="rb1", **extra)


def test_requeue_accepted_enqueues_and_marks(as_role, monkeypatch):
    table, enqueue = _patch_requeue(monkeypatch, [_accepted()])
    res = backoffice.requeue(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 200
    assert enqueue.call_args.args[0] == "q-w"
    assert enqueue.call_args.args[1]["exec_id"] == "e1"
    assert "_requeue_" in table.upsert_entity.call_args.kwargs["entity"]["RowKey"]


@pytest.mark.parametrize("status", ["running", "failed", "pending"])
def test_requeue_refuses_other_statuses(as_role, monkeypatch, status):
    _, enqueue = _patch_requeue(monkeypatch, [_row(status, 40, Id="rb1")])
    res = backoffice.requeue(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 409
    enqueue.assert_not_called()


def test_requeue_refused_in_maintenance(as_role, monkeypatch):
    _, enqueue = _patch_requeue(monkeypatch, [_accepted()], maintenance_on=True)
    res = backoffice.requeue(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 503
    enqueue.assert_not_called()


def test_requeue_without_worker_queue(as_role, monkeypatch):
    _, enqueue = _patch_requeue(monkeypatch, [_accepted()], queue=None)
    res = backoffice.requeue(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 409
    enqueue.assert_not_called()


def test_requeue_requires_admin(as_role, monkeypatch):
    as_role("OPERATOR")
    res = backoffice.requeue(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 403


def test_health_reports_workers_and_queues(as_role, monkeypatch):
    now = datetime.now(timezone.utc)
    table = MagicMock()
    table.list_entities.return_value = [
        {
            "PartitionKey": "c",
            "RowKey": "w1",
            "Queue": "q1",
            "LastSeen": now.isoformat(),
        },
        {
            "PartitionKey": "c",
            "RowKey": "w2",
            "Queue": "q1",
            "LastSeen": (now - timedelta(minutes=10)).isoformat(),
        },
    ]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    qc = MagicMock()
    qc.get_queue_properties.return_value.approximate_message_count = 3
    monkeypatch.setattr(storage, "get_queue_client", lambda *a, **k: qc)
    res = backoffice.health(_req())
    data = json.loads(res.get_body())
    assert [w["active"] for w in data["workers"]] == [True, False]
    assert data["queues"][0] == {"name": "q1", "messages": 3}
    assert len(data["queues"]) == 3  # q1 deduped + notification + ai


def test_autoclose_disabled_by_default(monkeypatch):
    table = MagicMock()
    table.get_entity.side_effect = Exception("missing")
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    assert backoffice.auto_close_stuck_executions() == 0
    table.upsert_entity.assert_not_called()


def test_autoclose_closes_only_no_progress(monkeypatch):
    monkeypatch.setattr(audit, "log_audit", MagicMock())
    monkeypatch.setattr(backoffice, "_read_autoclose_minutes", lambda: 30)
    stuck = [
        {
            "exec_id": "e1",
            "partition": "20260101",
            "status": "running",
            "reason": "no_progress",
            "age_minutes": 90,
        },
        {
            "exec_id": "e2",
            "partition": "20260101",
            "status": "pending",
            "reason": "approval_expired",
            "age_minutes": 900,
        },
    ]
    monkeypatch.setattr(backoffice, "find_stuck_executions", lambda d, m: stuck)
    table = MagicMock()
    table.query_entities.return_value = [_row("running", 90)]
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    assert backoffice.auto_close_stuck_executions() == 1
    entity = table.upsert_entity.call_args.kwargs["entity"]
    assert entity["Status"] == "failed" and entity["RowKey"] == "e1_failed"


def test_overview_survives_missing_or_broken_analysis_table(as_role, monkeypatch):
    from azure.core.exceptions import ResourceNotFoundError

    monkeypatch.setattr(
        backoffice, "find_stuck_executions", lambda d, m: [{"exec_id": "e1"}]
    )
    monkeypatch.setattr(backoffice.ai_triage, "_agent_enabled", lambda: False)

    def missing(_m):
        raise ResourceNotFoundError("TableNotFound")

    monkeypatch.setattr(backoffice, "find_stuck_analyses", missing)
    body = json.loads(backoffice.overview(_req()).get_body())
    assert body["executions"] == [{"exec_id": "e1"}] and body["analyses"] == []
    assert body["warnings"] == []

    def broken(_m):
        raise RuntimeError("boom")

    monkeypatch.setattr(backoffice, "find_stuck_analyses", broken)
    res = backoffice.overview(_req())
    assert res.status_code == 200
    assert json.loads(res.get_body())["warnings"] == ["AI analyses could not be read"]
