"""Shared run store: cross-process listing, claim and stop requests."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from core.http import HttpRequest
from routes import processes

from core import registry, run_store, security


class FakeEntity(dict):
    metadata = {"etag": "1"}


class FakeTable:
    """Just enough of TableClient for run_store (no OData filter parsing)."""

    def __init__(self):
        self.rows = {}

    def create_entity(self, entity):
        key = (entity["PartitionKey"], entity["RowKey"])
        if key in self.rows:
            raise ResourceExistsError("exists")
        self.rows[key] = FakeEntity(entity)

    def get_entity(self, pk, rk):
        if (pk, rk) not in self.rows:
            raise ResourceNotFoundError("missing")
        return self.rows[(pk, rk)]

    def update_entity(self, entity, mode=None, **_):
        key = (entity["PartitionKey"], entity["RowKey"])
        if key not in self.rows:
            raise ResourceNotFoundError("missing")
        self.rows[key].update(entity)

    def delete_entity(self, pk, rk):
        if self.rows.pop((pk, rk), None) is None:
            raise ResourceNotFoundError("missing")

    def query_entities(self, query_filter="", select=None):
        rows = list(self.rows.values())
        if "stop_requested eq true" in query_filter:
            rows = [r for r in rows if r.get("stop_requested")]
            rows = [r for r in rows if r.get("owner") == run_store.OWNER]
        elif "heartbeat ge" in query_filter:
            floor = query_filter.split("heartbeat ge '")[1].rstrip("'")
            rows = [r for r in rows if r["heartbeat"] >= floor]
        elif "heartbeat lt" in query_filter:
            ceil = query_filter.split("heartbeat lt '")[1].split("'")[0]
            rows = [r for r in rows if r["heartbeat"] < ceil]
        return rows


@pytest.fixture
def table(monkeypatch):
    t = FakeTable()
    monkeypatch.setattr(run_store, "_table", t)
    registry.ACTIVE_RUNS.clear()
    registry.PROCESS_BY_EXEC.clear()
    return t


def _run(exec_id="e1", **extra):
    return {"exec_id": exec_id, "name": "n", "resource_info": {"a": 1}, **extra}


def _age(table, exec_id, seconds):
    old = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    table.rows[(run_store.site(), exec_id)]["heartbeat"] = old.isoformat()


def test_claim_is_exclusive_while_owner_is_alive(table):
    assert run_store.claim(_run()) is True
    assert run_store.claim(_run()) is False


def test_claim_takes_over_a_stale_row(table):
    run_store.claim(_run())
    _age(table, "e1", run_store.STALE_SECONDS + 10)
    assert run_store.claim(_run()) is True


def test_list_active_skips_stale_and_decodes_resource_info(table):
    run_store.claim(_run("live"))
    run_store.claim(_run("dead"))
    _age(table, "dead", run_store.STALE_SECONDS + 10)

    runs = run_store.list_active()

    assert [r["exec_id"] for r in runs] == ["live"]
    assert runs[0]["resource_info"] == {"a": 1}


def test_release_and_cleanup_stale(table):
    run_store.claim(_run("a"))
    run_store.claim(_run("b"))
    _age(table, "b", run_store.STALE_SECONDS + 10)

    run_store.cleanup_stale()
    run_store.release("a")
    run_store.release("a")  # idempotent

    assert table.rows == {}


def test_request_stop_flags_live_run_only(table):
    run_store.claim(_run("e1"))
    assert run_store.request_stop("missing") is None
    assert run_store.request_stop("e1")["exec_id"] == "e1"
    assert run_store.pending_stops() == ["e1"]


def test_store_failure_degrades_to_in_memory(monkeypatch):
    broken = MagicMock()
    broken.create_entity.side_effect = RuntimeError("storage down")
    broken.query_entities.side_effect = RuntimeError("storage down")
    monkeypatch.setattr(run_store, "_table", broken)

    assert run_store.claim(_run()) is True
    assert run_store.list_active() == []


def _req(**params):
    return HttpRequest(
        "DELETE", "https://x/api/processes/stop", params=params, headers={}, body=b""
    )


def test_stop_on_non_owner_process_requests_stop_via_store(table, monkeypatch):
    monkeypatch.setattr(security, "is_authorized_request", lambda req: True)
    run_store.claim(_run("remote"))  # owned by "another process": not in registry

    res = processes.stop_process(_req(exec_id="remote"), MagicMock())

    assert res.status_code == 202
    assert json.loads(res.get_body())["status"] == "stop_requested"
    assert table.rows[(run_store.site(), "remote")]["stop_requested"] is True


def test_stop_unknown_run_is_404(table, monkeypatch):
    monkeypatch.setattr(security, "is_authorized_request", lambda req: True)
    res = processes.stop_process(_req(exec_id="nope"), MagicMock())
    assert res.status_code == 404


def test_list_processes_merges_local_and_remote_runs(table, monkeypatch):
    monkeypatch.setattr(security, "is_authorized_request", lambda req: True)
    run_store.claim(_run("remote", startedAt="2026-01-01T00:00:00"))
    registry.ACTIVE_RUNS["local"] = _run("local", startedAt="2026-01-02T00:00:00")

    res = processes.list_processes(
        HttpRequest("GET", "https://x/api/processes", params={}, headers={}, body=b"")
    )

    ids = [r["exec_id"] for r in json.loads(res.get_body())["runs"]]
    assert ids == ["local", "remote"]
    registry.ACTIVE_RUNS.clear()


def test_terminate_local_stops_owned_process(table):
    proc = MagicMock()
    proc.poll.return_value = None
    registry.PROCESS_BY_EXEC["mine"] = proc
    registry.ACTIVE_RUNS["mine"] = _run("mine")

    out = processes.terminate_local("mine", MagicMock())

    assert out == ("stopped", 200)
    proc.terminate.assert_called_once()
    registry.ACTIVE_RUNS.clear()
    registry.PROCESS_BY_EXEC.clear()
