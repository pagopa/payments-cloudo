"""Regression tests for worker proxy SSRF, user role escalation and Google SSO mapping."""

import json
from unittest.mock import MagicMock

import pytest
import requests
from azure.core.exceptions import ResourceNotFoundError
from core.http import HttpRequest, Out
from routes import auth, dev_testrun, users, workers

from core import audit, security, storage


def req(method="GET", params=None, body=None):
    return HttpRequest(
        method=method,
        url="https://x/api",
        params=params or {},
        body=json.dumps(body).encode() if body is not None else b"",
    )


def as_session(monkeypatch, **session):
    monkeypatch.setattr(
        security, "get_authenticated_user", lambda r: (dict(session), None)
    )
    monkeypatch.setattr(audit, "log_audit", MagicMock())


# ---------- worker proxy ----------


@pytest.mark.parametrize(
    "worker",
    ["evil.com/x?", "evil.com#", "a@evil.com", "a b", "w:80", "../x", ""],
)
@pytest.mark.parametrize("call", ["processes", "stop"])
def test_worker_proxies_reject_non_host_values(monkeypatch, worker, call):
    monkeypatch.delenv("LOCAL_DEV", raising=False)
    as_session(monkeypatch, username="u", role="ADMIN")
    sent = MagicMock()
    monkeypatch.setattr(requests, "get", sent)
    monkeypatch.setattr(requests, "delete", sent)
    params = {"worker": worker, "exec_id": "e1"}

    if call == "processes":
        res = workers.get_worker_processes(req(params=params))
    else:
        res = workers.stop_worker_process(req("POST", params=params))

    assert res.status_code == 400
    sent.assert_not_called()


def test_worker_proxy_builds_azure_url_and_encodes_exec_id(monkeypatch):
    monkeypatch.delenv("LOCAL_DEV", raising=False)
    monkeypatch.setenv("CLOUDO_SECRET_KEY", "k")
    as_session(monkeypatch, username="u", role="ADMIN")
    delete = MagicMock(return_value=MagicMock(text="{}", status_code=200))
    monkeypatch.setattr(requests, "delete", delete)

    workers.stop_worker_process(
        req("POST", params={"worker": "wk-1", "exec_id": "a&b=c"})
    )

    assert (
        delete.call_args.args[0] == "https://wk-1.azurewebsites.net/api/processes/stop"
    )
    assert delete.call_args.kwargs["params"] == {"exec_id": "a&b=c"}


# ---------- dev test run ----------


def test_viewer_cannot_run_dev_scripts(monkeypatch):
    monkeypatch.setenv("FEATURE_DEV", "true")
    as_session(monkeypatch, username="v", role="VIEWER")
    enqueue = MagicMock()
    monkeypatch.setattr(storage, "enqueue_queue_payload", enqueue)

    res = dev_testrun.dev_test_run(
        req("POST", body={"script": "id", "capability": "c"}), Out(), "[]"
    )

    assert res.status_code == 403
    enqueue.assert_not_called()


# ---------- users ----------


class FakeUsersTable:
    def __init__(self, rows):
        self.rows = rows
        self.upserts = []
        self.deleted = []

    def get_entity(self, partition_key, row_key):
        if row_key not in self.rows:
            raise ResourceNotFoundError("nope")
        return dict(self.rows[row_key])

    def upsert_entity(self, entity, mode=None):
        self.upserts.append(entity)

    def delete_entity(self, partition_key, row_key):
        self.deleted.append(row_key)


@pytest.fixture
def users_table(monkeypatch):
    table = FakeUsersTable(
        {
            "boss": {"RowKey": "boss", "role": "ADMIN", "team": "default"},
            "op": {"RowKey": "op", "role": "OPERATOR", "team": "default"},
        }
    )
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)
    return table


@pytest.mark.parametrize(
    "username, role",
    [("op", "ADMIN"), ("newbie", "ADMIN"), ("boss", "OPERATOR")],
    ids=["self-promotion", "create-admin", "demote-admin"],
)
def test_operator_cannot_manage_admin_accounts(
    monkeypatch, users_table, username, role
):
    as_session(monkeypatch, username="op", role="OPERATOR", team="default")

    res = users.users_management(req("POST", body={"username": username, "role": role}))

    assert res.status_code == 403
    assert users_table.upserts == []


def test_operator_cannot_delete_admin(monkeypatch, users_table):
    as_session(monkeypatch, username="op", role="OPERATOR", team="default")

    res = users.users_management(req("DELETE", params={"username": "boss"}))

    assert res.status_code == 403
    assert users_table.deleted == []


def test_admin_can_grant_admin(monkeypatch, users_table):
    as_session(monkeypatch, username="boss", role="ADMIN", team="default")

    res = users.users_management(
        req("POST", body={"username": "op", "role": "ADMIN", "email": "o@x.it"})
    )

    assert res.status_code == 200
    assert users_table.upserts[0]["role"] == "ADMIN"


def test_storage_error_does_not_overwrite_an_existing_user(monkeypatch, users_table):
    as_session(monkeypatch, username="boss", role="ADMIN", team="default")
    users_table.get_entity = MagicMock(
        side_effect=[ResourceNotFoundError("x"), RuntimeError("storage down")]
    )

    res = users.users_management(req("POST", body={"username": "op", "role": "ADMIN"}))

    assert res.status_code == 500
    assert users_table.upserts == []


# ---------- Google SSO ----------


def google(monkeypatch, userinfo, table):
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)
    monkeypatch.setattr(audit, "log_audit", MagicMock())
    monkeypatch.setattr(
        requests,
        "get",
        lambda *a, **k: MagicMock(ok=True, json=lambda: userinfo),
    )
    return auth.auth_google(req("POST", body={"access_token": "t"}))


def test_google_login_requires_a_verified_email(monkeypatch, users_table):
    res = google(monkeypatch, {"email": "boss@gmail.com"}, users_table)

    assert res.status_code == 403


def test_google_login_cannot_take_over_account_with_same_local_part(
    monkeypatch, users_table
):
    users_table.rows["boss"]["email"] = "boss@company.it"

    res = google(
        monkeypatch, {"email": "boss@gmail.com", "email_verified": True}, users_table
    )

    assert res.status_code == 403
    assert "token" not in res.get_body().decode()


def test_google_login_works_for_the_matching_email(monkeypatch, users_table):
    users_table.rows["boss"]["email"] = "boss@company.it"
    users_table.update_entity = MagicMock()

    res = google(
        monkeypatch, {"email": "Boss@Company.it", "email_verified": True}, users_table
    )

    assert res.status_code == 200
    assert json.loads(res.get_body())["user"]["role"] == "ADMIN"


def test_google_login_honours_allowed_domains(monkeypatch, users_table):
    monkeypatch.setenv("GOOGLE_ALLOWED_DOMAINS", "company.it")

    res = google(
        monkeypatch, {"email": "x@gmail.com", "email_verified": True}, users_table
    )

    assert res.status_code == 403


# ---- review batch: receiver auth, log refs, dispatch, detection ----


def test_receiver_http_requires_cloudo_key():
    from core.http import HttpRequest
    from routes.receiver import ReceiverHttp

    for headers in ({}, {"x-cloudo-key": "wrong"}):
        req = HttpRequest("POST", "https://x/api/receiver", headers=headers, body=b"{}")
        assert ReceiverHttp(req, object()).status_code == 401


def test_log_ref_outside_logs_container_is_not_reused_or_read(monkeypatch):
    from services import status_update

    from core import log_blobs

    ref = "blobref://secrets/other.txt"
    assert status_update._log_value({"log_ref": ref}, "ok", "", "pk", "") == ""
    called = []
    monkeypatch.setattr(
        log_blobs.storage, "get_blob_service", lambda *a: called.append(1)
    )
    assert log_blobs.download_log_from_blob_ref(ref) is None
    assert not called


def test_jsm_priority_handles_non_numeric_severity():
    from services.dispatch import _jsm_priority

    assert _jsm_priority("Sev0") == "P1"
    assert _jsm_priority("Sev3") == "P4"
    assert _jsm_priority("critical") == "P5"
    assert _jsm_priority(None) == "P5"
    assert _jsm_priority("Sev9") == "P5"


def test_format_jsm_description_accepts_none_resource_info():
    import escalation

    assert isinstance(escalation.format_jsm_description("e1", None, {"a": 1}), str)


def test_schema_id_extraction_tolerates_non_dict_data():
    import detection
    from core.http import HttpRequest

    for data in (None, "x", []):
        req = HttpRequest(
            "POST",
            "https://x/t",
            body=__import__("json").dumps({"data": data}).encode(),
        )
        assert detection.extract_schema_id_from_req(req) is None


def test_elastic_aks_keeps_attributes_and_tolerates_bad_attributes():
    import detection

    parser = detection.ElasticParser()
    body = {
        "source": "elastic",
        "payload": {"type": "aks", "attributes": {"namespace": "ns", "hpa": "h"}},
    }
    res = parser.parse(body)
    assert res["namespace"] == "ns"
    assert res["attributes"]["namespace"] == "ns"
    bad = {"source": "elastic", "payload": {"type": "aks", "attributes": "oops"}}
    assert parser.parse(bad)["namespace"] == ""


def test_generic_parser_without_rule_has_no_schema_ids():
    import detection

    assert detection.GenericSourceParser().parse({"source": "x"})["schema_id"] == []


def test_notification_tokens_come_from_headers_not_query_string():
    from types import SimpleNamespace

    from core.http import HttpRequest
    from services import execution_request

    sr = SimpleNamespace(
        resolve_slack_token=lambda team: "team-slack",
        resolve_jsm_apikey=lambda t: "team-jsm",
    )
    query = HttpRequest(
        "POST",
        "https://x/t?slack_token=evil&jsm_api_key=evil",
        params={"slack_token": "evil", "jsm_api_key": "evil"},
        body=b"{}",
    )
    info = execution_request._routing_info(query, "t", sr)
    assert info["slack_token"] == "team-slack" and info["jsm_token"] == "team-jsm"

    hdr = HttpRequest(
        "POST",
        "https://x/t",
        headers={"x-cloudo-slack-token": "h-slack", "x-cloudo-jsm-key": "h-jsm"},
        body=b"{}",
    )
    info = execution_request._routing_info(hdr, "t", sr)
    assert info["slack_token"] == "h-slack" and info["jsm_token"] == "h-jsm"
