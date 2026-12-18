"""Backoffice ops: replay of held alerts, approvals, reliability, routing simulator."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from core.http import HttpRequest
from routes import backoffice, backoffice_ops

from core import audit, security, storage

ROME = ZoneInfo("Europe/Rome")


def _ago(minutes):
    return (
        datetime.now(timezone.utc).astimezone(ROME) - timedelta(minutes=minutes)
    ).strftime("%Y-%m-%d %H:%M:%S")


def _row(status, minutes_ago, exec_id="e1", **extra):
    row = {
        "PartitionKey": "20260101",
        "RowKey": f"{exec_id}_{status}",
        "ExecId": exec_id,
        "Status": status,
        "RequestedAt": _ago(minutes_ago),
        "Runbook": "rb",
        "Id": "rb1",
        "Name": "n",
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


def _table(monkeypatch, rows):
    table = MagicMock()
    table.query_entities.return_value = rows
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    return table


def test_routed_lists_held_and_unmatched(as_role, monkeypatch):
    _table(
        monkeypatch,
        [
            _row("routed", 30, exec_id="a", Runbook="alarm routed", Id="ghost"),
            _row("routed", 20, exec_id="b"),
            _row("succeeded", 10, exec_id="c"),
        ],
    )
    monkeypatch.setattr(
        backoffice.maintenance, "get_state", lambda: {"active": False, "message": ""}
    )
    data = json.loads(
        backoffice_ops.routed_overview(_req(params={"days": "1"})).get_body()
    )
    kinds = {i["exec_id"]: i["kind"] for i in data["items"]}
    assert kinds == {"a": "unmatched", "b": "held"}
    assert data["missing_runbooks"][0]["schema_id"] == "ghost"


def test_routed_hides_nothing_but_flags_replayed(as_role, monkeypatch):
    _table(
        monkeypatch,
        [
            _row("routed", 30, exec_id="a"),
            _row(
                "routed",
                29,
                exec_id="a",
                RowKey="a_replayed",
                Log="Replayed as zzz by root",
            ),
        ],
    )
    monkeypatch.setattr(
        backoffice.maintenance, "get_state", lambda: {"active": False, "message": ""}
    )
    data = json.loads(
        backoffice_ops.routed_overview(_req(params={"days": "1"})).get_body()
    )
    assert data["items"][0]["replayed"] is True


def test_replay_creates_new_execution_and_marks_original(as_role, monkeypatch):
    table = _table(monkeypatch, [_row("routed", 30)])
    monkeypatch.setattr(backoffice_ops.maintenance, "is_active", lambda: False)
    enqueue = MagicMock(return_value=({"queue": "q"}, None))
    monkeypatch.setattr(backoffice_ops, "enqueue_from_row", enqueue)
    res = backoffice_ops.replay_routed(
        _req(body={"items": [{"exec_id": "e1", "partition": "20260101"}]})
    )
    out = json.loads(res.get_body())
    assert out["replayed"] == 1
    new_id = out["results"][0]["new_exec_id"]
    assert new_id != "e1" and enqueue.call_args.kwargs["exec_id"] == new_id
    marker = table.upsert_entity.call_args.kwargs["entity"]
    assert marker["RowKey"] == "e1_replayed" and marker["Log"].startswith(
        "Replayed as "
    )


def test_replay_skips_already_replayed_and_non_routed(as_role, monkeypatch):
    monkeypatch.setattr(backoffice_ops.maintenance, "is_active", lambda: False)
    enqueue = MagicMock()
    monkeypatch.setattr(backoffice_ops, "enqueue_from_row", enqueue)
    _table(monkeypatch, [_row("failed", 30)])
    out = json.loads(
        backoffice_ops.replay_routed(
            _req(body={"items": [{"exec_id": "e1", "partition": "20260101"}]})
        ).get_body()
    )
    assert out["results"][0]["ok"] is False
    _table(
        monkeypatch,
        [_row("routed", 30), _row("routed", 29, RowKey="x", Log="Replayed as z by r")],
    )
    out = json.loads(
        backoffice_ops.replay_routed(
            _req(body={"items": [{"exec_id": "e1", "partition": "20260101"}]})
        ).get_body()
    )
    assert out["results"][0]["error"] == "Already replayed"
    enqueue.assert_not_called()


def test_replay_refused_during_maintenance(as_role, monkeypatch):
    monkeypatch.setattr(backoffice_ops.maintenance, "is_active", lambda: True)
    res = backoffice_ops.replay_routed(
        _req(body={"items": [{"exec_id": "e1", "partition": "20260101"}]})
    )
    assert res.status_code == 503


def test_replay_validates_input(as_role):
    assert backoffice_ops.replay_routed(_req(body={"items": []})).status_code == 400
    too_many = [{"exec_id": "e", "partition": "20260101"}] * 51
    assert (
        backoffice_ops.replay_routed(_req(body={"items": too_many})).status_code == 400
    )


def test_pending_approvals_listed_with_expiry(as_role, monkeypatch):
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    _table(
        monkeypatch,
        [
            _row(
                "pending",
                120,
                exec_id="a",
                ApprovalRequired=True,
                ApprovalExpiresAt=past,
            ),
            _row("pending", 5, exec_id="b"),  # not an approval
        ],
    )
    data = json.loads(
        backoffice_ops.approvals_overview(_req(params={"days": "1"})).get_body()
    )
    assert [i["exec_id"] for i in data["items"]] == ["a"]
    assert data["items"][0]["expired"] is True


def test_cancel_approval_claims_decision_and_rejects(as_role, monkeypatch):
    table = _table(monkeypatch, [_row("pending", 90, ApprovalRequired=True)])
    claim = MagicMock(return_value=True)
    monkeypatch.setattr(storage, "claim_once", claim)
    res = backoffice_ops.cancel_approval(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 200
    assert claim.call_args.args[1:] == ("decision-claims", "e1")
    assert table.upsert_entity.call_args.kwargs["entity"]["Status"] == "rejected"


def test_cancel_approval_refuses_when_already_decided(as_role, monkeypatch):
    table = _table(monkeypatch, [_row("pending", 90, ApprovalRequired=True)])
    monkeypatch.setattr(storage, "claim_once", MagicMock(return_value=False))
    res = backoffice_ops.cancel_approval(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 409
    table.upsert_entity.assert_not_called()


def test_cancel_approval_requires_pending_approval(as_role, monkeypatch):
    _table(monkeypatch, [_row("running", 90)])
    res = backoffice_ops.cancel_approval(
        _req(body={"partition": "20260101"}, route={"exec_id": "e1"})
    )
    assert res.status_code == 409


def test_is_flaky():
    assert backoffice_ops.is_flaky(
        ["success", "failure", "success", "failure", "success"]
    )
    assert not backoffice_ops.is_flaky(["success"] * 6)
    assert not backoffice_ops.is_flaky(["failure", "failure", "failure", "success"])
    assert not backoffice_ops.is_flaky(["success", "failure"])


def test_reliability_compares_periods_and_lists_unused(as_role, monkeypatch):
    backoffice_ops._reliability_cache.clear()
    parts = backoffice._recent_partitions(2)  # days=1 -> [today, yesterday]

    def rows_for(partition_filter):
        if parts[0] in partition_filter:
            return [
                _row("accepted", 30, exec_id="a"),
                _row("failed", 20, exec_id="a"),
                _row("accepted", 30, exec_id="b"),
                _row("succeeded", 25, exec_id="b"),
            ]
        return [_row("accepted", 30, exec_id="c"), _row("succeeded", 28, exec_id="c")]

    table = MagicMock()
    table.query_entities.side_effect = lambda query_filter, select=None: rows_for(
        query_filter
    )
    monkeypatch.setattr(storage, "get_table_client", lambda *a, **k: table)
    monkeypatch.setattr(storage, "query_table_rows", lambda *a, **k: "[]")
    monkeypatch.setattr(
        storage,
        "rows_from_binding",
        lambda r: [
            {"RowKey": "rb1", "Id": "rb1", "name": "x", "enabled": "true"},
            {"RowKey": "never", "Id": "never", "name": "y", "enabled": "true"},
        ],
    )
    data = json.loads(backoffice_ops.reliability(_req(params={"days": "1"})).get_body())
    rb = data["runbooks"][0]
    assert rb["runs"] == 2 and rb["failed"] == 1 and rb["success_rate"] == 50.0
    assert rb["previous_rate"] == 100.0 and rb["previous_runs"] == 1
    assert [u["schema_id"] for u in data["unused"]] == ["never"]


# ---- simulator

ALERT = {
    "data": {
        "essentials": {
            "monitorCondition": "Fired",
            "severity": "Sev2",
            "alertTargetIDs": ["/subscriptions/s/resourceGroups/rg/x/res1"],
            "alertRule": "rule1",
        }
    }
}


def _sim(monkeypatch, schemas, decision=None):
    monkeypatch.setattr(storage, "query_table_rows", lambda *a, **k: "[]")
    monkeypatch.setattr(storage, "rows_from_binding", lambda r: schemas)
    monkeypatch.setattr(backoffice_ops.maintenance, "is_active", lambda: False)
    from smart_routing.models import Action, RoutingDecision

    dec = decision or RoutingDecision(
        actions=[Action(type="slack", channel="#c", token="SECRET", team="t")],
        matched_rule_index=0,
        matched_team="t",
        reason="matched",
    )
    monkeypatch.setattr(backoffice_ops.smart_routing, "route_alert", lambda ctx: dec)


def test_simulate_matched_schema_redacts_secrets(as_role, monkeypatch):
    _sim(
        monkeypatch,
        [
            {
                "RowKey": "rule1",
                "Id": "rule1",
                "name": "N",
                "runbook": "r",
                "worker": "w",
                "enabled": "true",
                "team": "t",
            }
        ],
    )
    res = backoffice_ops.simulate_routing(_req(body={"payload": ALERT}))
    out = json.loads(res.get_body())
    assert out["outcome"] == "dispatch" and out["schema"]["id"] == "rule1"
    assert out["routing"]["actions"] == [
        {
            "type": "slack",
            "channel": "#c",
            "team": "t",
            "has_token": True,
            "has_api_key": False,
        }
    ]
    assert "SECRET" not in res.get_body().decode()


def test_simulate_outcomes(as_role, monkeypatch):
    _sim(monkeypatch, [])
    out = json.loads(
        backoffice_ops.simulate_routing(_req(body={"payload": ALERT})).get_body()
    )
    assert out["outcome"] == "routed_unmatched"
    _sim(monkeypatch, [{"RowKey": "rule1", "Id": "rule1", "enabled": "false"}])
    out = json.loads(
        backoffice_ops.simulate_routing(_req(body={"payload": ALERT})).get_body()
    )
    assert out["outcome"] == "routed_disabled"
    _sim(
        monkeypatch,
        [
            {
                "RowKey": "rule1",
                "Id": "rule1",
                "enabled": "true",
                "require_approval": "true",
            }
        ],
    )
    out = json.loads(
        backoffice_ops.simulate_routing(_req(body={"payload": ALERT})).get_body()
    )
    assert out["outcome"] == "approval_requested"


def test_simulate_validates_input_and_role(as_role):
    assert backoffice_ops.simulate_routing(_req(body={})).status_code == 400
    assert (
        backoffice_ops.simulate_routing(
            _req(body={"payload": ALERT, "status": "nope"})
        ).status_code
        == 400
    )
    as_role("OPERATOR")
    assert (
        backoffice_ops.simulate_routing(_req(body={"payload": ALERT})).status_code
        == 403
    )
