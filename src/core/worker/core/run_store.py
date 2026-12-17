"""Shared (Table Storage) view of the runs executing on this worker site.

The Popen handles stay in-process (core.registry); this store lets any uvicorn
process or instance list every run and ask the owning process to stop one.
All helpers are best-effort: without storage they degrade to a no-op, so the
in-memory registry keeps working on its own.
"""

import json
import logging
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from core.config import STORAGE_CONNECTION

TABLE_NAME = os.environ.get("TABLE_WORKER_RUNS", "WorkerRuns")
# A row whose owner stopped touching it for this long belongs to a dead process.
STALE_SECONDS = int(os.environ.get("WORKER_RUN_STALE_SECONDS", "90"))

OWNER = f"{socket.gethostname()}:{os.getpid()}"
_table = None
_JSON_FIELDS = ("resource_info",)


def site() -> str:
    """Partition key: every process/instance of the same worker site shares it."""
    return os.getenv("WEBSITE_SITE_NAME", "azure-func-worker")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stale_before() -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=STALE_SECONDS)).isoformat()


def _client():
    global _table
    if _table is not None:
        return _table
    conn = (os.environ.get(STORAGE_CONNECTION) or "").strip()
    if not conn:
        return None
    from azure.data.tables import TableClient

    client = TableClient.from_connection_string(conn, table_name=TABLE_NAME)
    try:
        client.create_table()
    except Exception as exc:  # already exists (or transient): keep going
        if "TableAlreadyExists" not in str(exc):
            logging.debug("run_store create_table: %s", exc)
    _table = client
    return client


def _to_entity(run: dict) -> dict:
    entity: dict[str, Any] = {}
    for key, value in run.items():
        if value is None:
            continue
        entity[key] = json.dumps(value) if key in _JSON_FIELDS else value
    entity.update(
        PartitionKey=site(),
        RowKey=str(run["exec_id"]),
        owner=OWNER,
        heartbeat=_now(),
        stop_requested=False,
    )
    return entity


def _to_run(entity: Any) -> dict:
    run = {
        k: v
        for k, v in dict(entity).items()
        if k not in ("PartitionKey", "RowKey", "owner", "heartbeat", "stop_requested")
    }
    for key in _JSON_FIELDS:
        if isinstance(run.get(key), str):
            try:
                run[key] = json.loads(run[key])
            except ValueError:
                run[key] = {}
    run["owner"] = entity.get("owner")
    return run


def claim(run: dict) -> bool:
    """Atomically register a run. False if another live process already owns it."""
    from azure.core import MatchConditions
    from azure.core.exceptions import ResourceExistsError
    from azure.data.tables import UpdateMode

    try:
        table = _client()
        if table is None:
            return True
        entity = _to_entity(run)
        try:
            table.create_entity(entity)
            return True
        except ResourceExistsError:
            existing = table.get_entity(entity["PartitionKey"], entity["RowKey"])
            if str(existing.get("heartbeat") or "") >= _stale_before():
                return False
            # Leftover of a dead process (e.g. the queue message was redelivered).
            table.update_entity(
                entity,
                mode=UpdateMode.REPLACE,
                etag=existing.metadata["etag"],
                match_condition=MatchConditions.IfNotModified,
            )
            return True
    except Exception as exc:
        logging.warning("run_store.claim failed, continuing in-memory: %s", exc)
        return True


def release(exec_id: str) -> None:
    try:
        table = _client()
        if table is not None:
            table.delete_entity(site(), str(exec_id))
    except Exception as exc:
        if "ResourceNotFound" not in type(exc).__name__:
            logging.warning("run_store.release failed: %s", exc)


def touch(exec_ids: list[str]) -> None:
    from azure.data.tables import UpdateMode

    table = _client()
    if table is None:
        return
    for exec_id in exec_ids:
        try:
            table.update_entity(
                {"PartitionKey": site(), "RowKey": str(exec_id), "heartbeat": _now()},
                mode=UpdateMode.MERGE,
            )
        except Exception as exc:
            logging.debug("run_store.touch %s failed: %s", exec_id, exc)


def list_active() -> list[dict]:
    try:
        table = _client()
        if table is None:
            return []
        rows = table.query_entities(
            query_filter=f"PartitionKey eq '{site()}' and heartbeat ge '{_stale_before()}'"
        )
        return [_to_run(r) for r in rows]
    except Exception as exc:
        logging.warning("run_store.list_active failed: %s", exc)
        return []


def request_stop(exec_id: str) -> Optional[dict]:
    """Flag a live run for stopping. None if no live run has that exec_id."""
    from azure.data.tables import UpdateMode

    try:
        table = _client()
        if table is None:
            return None
        entity = table.get_entity(site(), str(exec_id))
        if str(entity.get("heartbeat") or "") < _stale_before():
            return None
        table.update_entity(
            {
                "PartitionKey": site(),
                "RowKey": str(exec_id),
                "stop_requested": True,
            },
            mode=UpdateMode.MERGE,
        )
        return _to_run(entity)
    except Exception as exc:
        if "ResourceNotFound" not in type(exc).__name__:
            logging.warning("run_store.request_stop failed: %s", exc)
        return None


def pending_stops() -> list[str]:
    """exec_ids owned by this process that someone asked to stop."""
    try:
        table = _client()
        if table is None:
            return []
        rows = table.query_entities(
            query_filter=(
                f"PartitionKey eq '{site()}' and owner eq '{OWNER}' "
                "and stop_requested eq true"
            ),
            select=["RowKey"],
        )
        return [r["RowKey"] for r in rows]
    except Exception as exc:
        logging.warning("run_store.pending_stops failed: %s", exc)
        return []


def cleanup_stale() -> None:
    try:
        table = _client()
        if table is None:
            return
        rows = table.query_entities(
            query_filter=f"PartitionKey eq '{site()}' and heartbeat lt '{_stale_before()}'",
            select=["RowKey"],
        )
        for row in rows:
            try:
                table.delete_entity(site(), row["RowKey"])
            except Exception:
                pass  # another process got there first
    except Exception as exc:
        logging.debug("run_store.cleanup_stale failed: %s", exc)
