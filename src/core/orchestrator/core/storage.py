"""Cached Azure Storage clients (tables, queues, blobs) and binding helpers."""

import json
import os
from typing import Any, Optional, Union

from core.config import STORAGE_CONN
from core.http import Out

_table_clients: dict[tuple[str, str], Any] = {}


_queue_clients: dict[tuple[str, str], Any] = {}


_blob_services: dict[str, Any] = {}

# Routes run in a threadpool (up to ~40 threads) sharing cached clients; the
# default requests pool of 10 connections would discard connections under load.
HTTP_POOL_SIZE = int(os.getenv("STORAGE_HTTP_POOL_SIZE", "50"))
_transport: Any = None


def _http_transport():
    """One shared requests transport with a pool sized for the threadpool."""
    global _transport
    if _transport is None:
        import requests
        from azure.core.pipeline.transport import RequestsTransport
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry

        session = requests.Session()
        adapter = HTTPAdapter(
            pool_connections=HTTP_POOL_SIZE,
            pool_maxsize=HTTP_POOL_SIZE,
            max_retries=Retry(total=False, redirect=False, raise_on_status=False),
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        _transport = RequestsTransport(session=session, session_owner=False)
    return _transport


def require_connection_string(conn_env: str = STORAGE_CONN) -> str:
    conn_str = (os.environ.get(conn_env) or "").strip()
    if not conn_str:
        raise ValueError(f"Missing storage connection string in env '{conn_env}'")
    return conn_str


def get_table_client(table_name: str, conn_env: str = STORAGE_CONN):
    from azure.data.tables import TableClient

    conn_str = require_connection_string(conn_env)
    key = (conn_str, table_name)
    client = _table_clients.get(key)
    if client is None:
        client = TableClient.from_connection_string(
            conn_str, table_name=table_name, transport=_http_transport()
        )
        _table_clients[key] = client
    return client


def get_queue_client(queue_name: str, conn_env: str = STORAGE_CONN):
    from azure.storage.queue import (
        QueueClient,
        TextBase64DecodePolicy,
        TextBase64EncodePolicy,
    )

    conn_str = require_connection_string(conn_env)
    key = (conn_str, queue_name)
    client = _queue_clients.get(key)
    if client is None:
        client = QueueClient.from_connection_string(
            conn_str=conn_str,
            queue_name=queue_name,
            message_encode_policy=TextBase64EncodePolicy(),
            message_decode_policy=TextBase64DecodePolicy(),
            transport=_http_transport(),
        )
        _queue_clients[key] = client
    return client


def get_blob_service(conn_env: str = STORAGE_CONN):
    from azure.storage.blob import BlobServiceClient

    conn_str = require_connection_string(conn_env)
    service = _blob_services.get(conn_str)
    if service is None:
        service = BlobServiceClient.from_connection_string(
            conn_str, transport=_http_transport()
        )
        _blob_services[conn_str] = service
    return service


def enqueue_queue_payload(
    queue_name: str, payload: dict, conn_env: str = STORAGE_CONN
) -> None:
    q_client = get_queue_client(queue_name, conn_env=conn_env)
    q_client.send_message(json.dumps(payload, ensure_ascii=False))


def rows_from_binding(rows: Union[str, list[dict], None]) -> Optional[list[dict]]:
    try:
        parsed = json.loads(rows) if isinstance(rows, str) else rows
    except Exception:
        return None
    return parsed if isinstance(parsed, list) else None


def odata_quote(value: object) -> str:
    """Escape a value for use inside a single-quoted OData string literal."""
    return str(value if value is not None else "").replace("'", "''")


def query_table_rows(
    table_name: str,
    partition_key: Optional[str] = None,
    query_filter: Optional[str] = None,
) -> str:
    """Fetch rows the same way the old table-input bindings did: a JSON-string
    list, consumed via `rows_from_binding()`."""
    table = get_table_client(table_name)
    filter_parts = []
    if partition_key is not None:
        filter_parts.append(f"PartitionKey eq '{odata_quote(partition_key)}'")
    if query_filter:
        filter_parts.append(query_filter)
    combined_filter = (
        " and ".join(filter_parts) if filter_parts else "PartitionKey ne ''"
    )
    rows = list(table.query_entities(query_filter=combined_filter))
    return json.dumps(rows, ensure_ascii=False)


def _normalize_table_entity(entity: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, value in entity.items():
        if isinstance(value, (dict, list, tuple)):
            normalized[key] = json.dumps(value, ensure_ascii=False)
        else:
            normalized[key] = value
    return normalized


def flush_table_output(table_name: str, out: Out) -> None:
    table = get_table_client(table_name)
    for raw in out.get_values():
        if raw is None:
            continue
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(parsed, dict):
            table.upsert_entity(entity=_normalize_table_entity(parsed))
        elif isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict):
                    table.upsert_entity(entity=_normalize_table_entity(item))


def claim_once(table_name: str, partition_key: str, row_key: str) -> bool:
    """Atomically create a marker row; False if it already exists (lost the race)."""
    from azure.core.exceptions import ResourceExistsError

    try:
        get_table_client(table_name).create_entity(
            entity={"PartitionKey": partition_key, "RowKey": row_key}
        )
        return True
    except ResourceExistsError:
        return False


def flush_queue_output(queue_name: str, out: Out) -> None:
    queue_client = get_queue_client(queue_name)
    for raw in out.get_values():
        if raw is None:
            continue
        msg = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        queue_client.send_message(msg)
