"""logs_query reads slim columns for the partition and full rows only for the page."""

import json
import re

import pytest
from core.http import HttpRequest, HttpResponse
from routes import logs

from core import security, storage


class FakeTable:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def query_entities(self, query_filter="", select=None):
        self.calls.append((query_filter, select))
        rows = self.rows
        if "RowKey eq" in query_filter:
            wanted = set(re.findall(r"RowKey eq '([^']*)'", query_filter))
            rows = [r for r in rows if r["RowKey"] in wanted]
        if select:
            rows = [{k: v for k, v in r.items() if k in select} for r in rows]
        return rows


def _row(exec_id, status, requested_at, **extra):
    return {
        "PartitionKey": "20261217",
        "RowKey": f"{exec_id}-{status}",
        "ExecId": exec_id,
        "Status": status,
        "RequestedAt": requested_at,
        "team": "default",
        "Name": f"name-{exec_id}",
        "Log": f"log-{exec_id}-{status}",
        **extra,
    }


@pytest.fixture
def table(monkeypatch):
    t = FakeTable(
        [
            _row("a", "accepted", "2026-12-17T10:00:00"),
            _row("a", "succeeded", "2026-12-17T10:00:05"),
            _row("b", "accepted", "2026-12-17T11:00:00"),
            _row("c", "failed", "2026-12-17T12:00:00"),
        ]
    )
    monkeypatch.setattr(storage, "get_table_client", lambda name: t)
    monkeypatch.setattr(
        security, "get_authenticated_user", lambda req: ({"role": "ADMIN"}, None)
    )
    return t


def _query(**params):
    params.setdefault("partitionKey", "20261217")
    return logs.logs_query(
        HttpRequest(
            "GET", "https://x/api/logs/query", params=params, headers={}, body=b""
        )
    )


def _items(res):
    assert res.status_code == 200
    return json.loads(res.get_body())["items"]


def test_scan_reads_slim_columns_and_page_gets_full_rows(table):
    items = _items(_query(limit="2"))

    assert [i["ExecId"] for i in items] == ["c", "b"]
    assert all(i["Name"] == f"name-{i['ExecId']}" for i in items)
    assert all("Log" in i for i in items)
    scan_select = table.calls[0][1]
    assert "Log" not in scan_select and "Name" not in scan_select
    assert "Log" in table.calls[1][1]


def test_latest_only_collapses_to_current_status(table):
    items = {i["ExecId"]: i["Status"] for i in _items(_query())}
    assert items == {"a": "succeeded", "b": "accepted", "c": "failed"}


def test_status_filter_applies_after_collapse(table):
    items = _items(_query(status="succeeded"))
    assert [i["ExecId"] for i in items] == ["a"]


def test_include_log_content_false_omits_log(table):
    items = _items(_query(includeLogContent="false"))
    assert items and all("Log" not in i for i in items)


def test_free_text_search_keeps_single_full_scan(table):
    items = _items(_query(q="log-b"))

    assert [i["ExecId"] for i in items] == ["b"]
    assert len(table.calls) == 1
    assert "Log" in table.calls[0][1]


def test_requires_partition_key(table):
    res = logs.logs_query(
        HttpRequest("GET", "https://x/api/logs/query", params={}, headers={}, body=b"")
    )
    assert res.status_code == 400


def test_cached_logs_query_reuses_identical_requests(table, monkeypatch):
    monkeypatch.setattr(logs._cache, "ttl", 60)
    logs._cache.clear()

    def req(key):
        return HttpRequest(
            "GET",
            "https://x/api/logs/query",
            params={"partitionKey": "20261217"},
            headers={"x-cloudo-key": key},
            body=b"",
        )

    first = logs.cached_logs_query(req("k1"))
    scans = len(table.calls)
    assert logs.cached_logs_query(req("k1")) is first
    assert len(table.calls) == scans
    # A different caller never reuses another caller's response.
    assert logs.cached_logs_query(req("k2")) is not first
    logs._cache.clear()


def test_cached_logs_query_does_not_cache_errors(table, monkeypatch):
    monkeypatch.setattr(logs._cache, "ttl", 60)
    logs._cache.clear()
    bad = HttpRequest(
        "GET", "https://x/api/logs/query", params={}, headers={}, body=b""
    )

    assert logs.cached_logs_query(bad).status_code == 400
    assert logs._cache._entries == {}


def test_audit_route_cache_reuses_response(monkeypatch):
    from routes import audit_logs

    calls = []

    def fake(req):
        calls.append(1)
        return HttpResponse("[]", status_code=200, mimetype="application/json")

    monkeypatch.setattr(audit_logs._cache, "ttl", 60)
    audit_logs._cache.clear()
    req = HttpRequest("GET", "https://x/api/audit", params={}, headers={}, body=b"")
    audit_logs._cache.get_or_compute(req, fake)
    audit_logs._cache.get_or_compute(req, fake)
    assert len(calls) == 1
    audit_logs._cache.clear()
