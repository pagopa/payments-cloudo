from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from core.http import HttpRequest

from core import security, storage


def make_req(headers=None, params=None):
    return HttpRequest(
        method="GET", url="http://x", headers=headers or {}, params=params or {}
    )


def future(minutes=5):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def test_missing_secrets_are_rejected_outside_local_dev(monkeypatch):
    monkeypatch.delenv("LOCAL_DEV", raising=False)
    monkeypatch.setattr(security, "SESSION_SECRET", "")
    monkeypatch.setattr(security, "APPROVAL_SECRET", "")

    with pytest.raises(RuntimeError):
        security.create_session_token("u", "ADMIN", future())
    with pytest.raises(RuntimeError):
        security.sign_payload_b64("abc")
    # a token forged with an empty key must not verify
    assert security.verify_session_token("e30.deadbeef") == (False, {})


def test_local_dev_uses_a_dev_key_when_secrets_are_missing(monkeypatch):
    monkeypatch.setenv("LOCAL_DEV", "true")
    monkeypatch.setattr(security, "SESSION_SECRET", "")

    token = security.create_session_token("u", "OPERATOR", future())

    ok, session = security.verify_session_token(token)
    assert ok and session["username"] == "u"


def test_api_token_lookup_is_parameterized(monkeypatch):
    monkeypatch.delenv("CLOUDO_SECRET_KEY", raising=False)
    table = MagicMock()
    table.query_entities.return_value = []
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)
    injected = "' or PartitionKey eq 'Operator"

    session, error = security.get_authenticated_user(
        make_req(headers={"x-cloudo-key": injected})
    )

    assert session is None and error.status_code == 401
    kwargs = table.query_entities.call_args.kwargs
    assert kwargs["query_filter"] == "api_token eq @hashed or api_token eq @token"
    assert kwargs["parameters"] == {
        "hashed": security.hash_api_token(injected),
        "token": injected,
    }


def test_global_key_authenticates(monkeypatch):
    monkeypatch.setenv("CLOUDO_SECRET_KEY", "k")

    session, error = security.get_authenticated_user(
        make_req(headers={"x-cloudo-key": "k", "x-cloudo-user": "bot"})
    )

    assert error is None and session["username"] == "bot"


def test_odata_quote_escapes_single_quotes():
    assert storage.odata_quote("a'b") == "a''b"
    assert storage.odata_quote(None) == ""


def test_query_table_rows_escapes_partition_key(monkeypatch):
    table = MagicMock()
    table.query_entities.return_value = []
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)

    storage.query_table_rows("T", partition_key="x' or 'a'='a")

    assert (
        table.query_entities.call_args.kwargs["query_filter"]
        == "PartitionKey eq 'x'' or ''a''=''a'"
    )


def _user_table(monkeypatch, entity=None, error=None):
    table = MagicMock()
    if error:
        table.get_entity.side_effect = error
    else:
        table.get_entity.return_value = entity
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)
    return table


def test_bearer_session_uses_the_current_role_from_the_users_table(monkeypatch):
    _user_table(monkeypatch, {"role": "VIEWER", "team": "ops"})
    token = security.create_session_token("u", "ADMIN", future())

    session, error = security.get_authenticated_user(
        make_req(headers={"Authorization": f"Bearer {token}"})
    )

    assert error is None
    assert session["role"] == "VIEWER" and session["team"] == "ops"


def test_bearer_session_of_a_deleted_user_is_rejected(monkeypatch):
    _user_table(monkeypatch, error=KeyError("gone"))
    token = security.create_session_token("u", "ADMIN", future())

    session, error = security.get_authenticated_user(
        make_req(headers={"Authorization": f"Bearer {token}"})
    )

    assert session is None and error.status_code == 401


def test_stored_api_token_hash_cannot_be_used_as_a_credential(monkeypatch):
    monkeypatch.delenv("CLOUDO_SECRET_KEY", raising=False)
    table = MagicMock()
    table.query_entities.return_value = []
    monkeypatch.setattr(storage, "get_table_client", lambda name: table)
    stored = security.hash_api_token("cloudo_x")

    security.get_authenticated_user(make_req(headers={"x-cloudo-key": stored}))

    kwargs = table.query_entities.call_args.kwargs
    assert kwargs["query_filter"] == "api_token eq @hashed"
    assert kwargs["parameters"] == {"hashed": security.hash_api_token(stored)}
