"""Admin backoffice: find stuck executions / AI analyses and fix them.

Every route is ADMIN-only and every mutation is audited. Closing an execution
writes a terminal status row silently (no notifications): it is a bookkeeping
fix for runs that will never report back, not a new run outcome.
"""

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import utils
import worker_routing
from azure.core.exceptions import ResourceNotFoundError
from core.config import (
    AI_ANALYSIS_QUEUE_NAME,
    NOTIFICATION_QUEUE_NAME,
    STORAGE_CONNECTION,
    TABLE_AI_ANALYSIS,
    TABLE_NAME,
    TABLE_SCHEMAS,
    TABLE_SETTINGS,
    TABLE_WORKERS_SCHEMAS,
)
from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from fastapi import APIRouter, Request
from models import Schema
from services import ai_triage, dispatch
from starlette.concurrency import run_in_threadpool
from utils import create_cors_response

from core import (
    audit,
    executions,
    log_blobs,
    maintenance,
    schema_lookup,
    security,
    storage,
    team_access,
)

router = APIRouter()

_ROME = ZoneInfo("Europe/Rome")
_PARTITION_RE = re.compile(r"^\d{8}$")
_EXEC_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
# Statuses that mean "still in flight". routed/scheduled/skipped/rejected/stopped are final.
_NON_TERMINAL = {"accepted", "pending", "running"}
_TERMINAL_FAILURE = {"failed", "error"}
_CLOSE_STATUSES = {"failed", "stopped"}
_LIST_COLUMNS = [
    "PartitionKey",
    "RowKey",
    "ExecId",
    "Status",
    "RequestedAt",
    "team",
    "Runbook",
    "Name",
    "Id",
    "Worker",
    "Initiator",
    "ApprovalRequired",
    "ApprovalExpiresAt",
]
_MAX_DAYS = 14
_MAX_ITEMS = 200


def _json(payload: Any, status_code: int = 200) -> HttpResponse:
    return HttpResponse(
        json.dumps(payload, ensure_ascii=False, default=str),
        status_code=status_code,
        mimetype="application/json",
        headers={"Access-Control-Allow-Origin": "*"},
    )


def _admin(req: HttpRequest) -> tuple[Optional[dict], Optional[HttpResponse]]:
    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return None, error_res
    if not team_access.is_admin(session):
        return None, _json({"error": "Administrator access required"}, 403)
    return session, None


def _int_param(req: HttpRequest, name: str, default: int, lo: int, hi: int) -> int:
    try:
        return min(max(int(req.params.get(name) or default), lo), hi)
    except (TypeError, ValueError):
        return default


def _age_minutes(requested_at: Any, now: datetime) -> Optional[int]:
    dt = executions.parse_dt_local(str(requested_at or ""))
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_ROME)
    return max(0, int((now - dt).total_seconds() // 60))


def _approval_expired(entity: dict, now: datetime) -> bool:
    raw = str(entity.get("ApprovalExpiresAt") or "")
    dt = executions.parse_dt_local(raw.replace("Z", "+00:00")) if raw else None
    if dt is None:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_ROME)
    return dt < now


def classify_stuck(entity: dict, stuck_minutes: int, now: datetime) -> Optional[dict]:
    """Return a stuck-execution descriptor for the latest row, or None if healthy."""
    status = str(entity.get("Status") or "").strip().lower()
    if status not in _NON_TERMINAL:
        return None
    age = _age_minutes(entity.get("RequestedAt"), now)
    if age is None:
        return None

    reason = "no_progress"
    if status == "pending" and entity.get("ApprovalRequired"):
        # A pending approval is a legitimate wait until it expires.
        if not _approval_expired(entity, now):
            return None
        reason = "approval_expired"
    elif age < stuck_minutes:
        return None

    return {
        "exec_id": entity.get("ExecId"),
        "partition": entity.get("PartitionKey"),
        "status": status,
        "reason": reason,
        "age_minutes": age,
        "requested_at": entity.get("RequestedAt"),
        "runbook": entity.get("Runbook"),
        "name": entity.get("Name"),
        "schema_id": entity.get("Id"),
        "worker": entity.get("Worker"),
        "initiator": entity.get("Initiator"),
        "team": entity.get("team"),
    }


def _recent_partitions(days: int) -> list[str]:
    today = datetime.now(timezone.utc).astimezone(_ROME)
    return [(today - timedelta(days=i)).strftime("%Y%m%d") for i in range(days)]


def find_stuck_executions(days: int, stuck_minutes: int) -> list[dict]:
    table = storage.get_table_client(TABLE_NAME)
    now = datetime.now(timezone.utc)
    stuck: list[dict] = []
    for partition in _recent_partitions(days):
        rows = table.query_entities(
            query_filter=f"PartitionKey eq '{storage.odata_quote(partition)}'",
            select=_LIST_COLUMNS,
        )
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            exec_id = str(row.get("ExecId") or "").strip()
            if exec_id:
                grouped.setdefault(exec_id, []).append(row)
        for group in grouped.values():
            latest = executions.latest_log_entity(group)
            item = classify_stuck(latest, stuck_minutes, now) if latest else None
            if item:
                stuck.append(item)
    stuck.sort(key=lambda i: i["age_minutes"], reverse=True)
    return stuck[:_MAX_ITEMS]


def find_stuck_analyses(stuck_minutes: int) -> list[dict]:
    table = storage.get_table_client(TABLE_AI_ANALYSIS, conn_env=STORAGE_CONNECTION)
    now = datetime.now(timezone.utc)
    items: list[dict] = []
    for entity in table.query_entities(
        query_filter="PartitionKey eq 'AiAnalysis'",
        select=["RowKey", "status", "updated_at", "team", "error"],
    ):
        status = str(entity.get("status") or "").lower()
        updated = executions.parse_dt_local(str(entity.get("updated_at") or ""))
        age = None
        if updated is not None:
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            age = max(0, int((now - updated).total_seconds() // 60))
        stuck = status == "processing" and (age is None or age >= stuck_minutes)
        if status in ("error", "failed") or stuck:
            items.append(
                {
                    "exec_id": entity.get("RowKey"),
                    "status": status,
                    "stuck": stuck,
                    "age_minutes": age,
                    "updated_at": entity.get("updated_at"),
                    "team": entity.get("team"),
                    "error": entity.get("error"),
                }
            )
    items.sort(key=lambda i: i["age_minutes"] or 0, reverse=True)
    return items[:_MAX_ITEMS]


def overview(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res

    days = _int_param(req, "days", 2, 1, _MAX_DAYS)
    stuck_minutes = _int_param(req, "stuckMinutes", 30, 1, 24 * 60)
    warnings: list[str] = []
    try:
        stuck_execs = find_stuck_executions(days, stuck_minutes)
    except Exception:
        logging.exception("backoffice overview: executions read failed")
        return _json({"error": "Failed to read executions"}, 500)
    try:
        analyses = find_stuck_analyses(stuck_minutes)
    except ResourceNotFoundError:
        # The analysis table is created lazily: no table means no analyses.
        analyses = []
    except Exception:
        # Do not lose the executions view because the AI side is unreachable.
        logging.exception("backoffice overview: analyses read failed")
        analyses = []
        warnings.append("AI analyses could not be read")
    return _json(
        {
            "days": days,
            "stuck_minutes": stuck_minutes,
            "executions": stuck_execs,
            "analyses": analyses,
            "warnings": warnings,
            "agent_enabled": ai_triage._agent_enabled(),
            "maintenance": maintenance.get_state(),
        }
    )


def _read_body(req: HttpRequest) -> dict:
    try:
        body = req.get_json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _exec_rows(exec_id: str, partition: str, columns: Optional[list] = None) -> list:
    table = storage.get_table_client(TABLE_NAME)
    return list(
        table.query_entities(
            query_filter=(
                f"PartitionKey eq '{storage.odata_quote(partition)}' "
                f"and ExecId eq '{storage.odata_quote(exec_id)}'"
            ),
            select=columns,
        )
    )


def _validate_target(
    req: HttpRequest, body: dict, partition_optional: bool = False
) -> tuple[str, str, Optional[HttpResponse]]:
    exec_id = str(req.route_params.get("exec_id") or "").strip()
    partition = str(body.get("partition") or "").strip()
    partition_ok = _PARTITION_RE.match(partition) or (
        partition_optional and not partition
    )
    if not _EXEC_ID_RE.match(exec_id) or not partition_ok:
        return "", "", _json({"error": "Invalid exec_id or partition"}, 400)
    return exec_id, partition, None


def _locate_rows(exec_id: str, partition: str) -> list:
    """Rows of an execution; without a partition, search the recent days."""
    if partition:
        return _exec_rows(exec_id, partition)
    for day in _recent_partitions(_MAX_DAYS):
        rows = _exec_rows(exec_id, day)
        if rows:
            return rows
    return []


def _operator(session: dict) -> str:
    return str(session.get("username") or session.get("email") or "admin")


def _close_entity(
    latest: dict, partition: str, exec_id: str, status: str, message: str
) -> dict:
    """Terminal status row for an execution, copied from its latest row."""
    try:
        resource_info = json.loads(latest.get("ResourceInfo") or "null")
    except Exception:
        resource_info = None
    return executions.build_log_entry(
        status=status,
        partition_key=partition,
        row_key=f"{exec_id}_{status}",
        exec_id=exec_id,
        requested_at=utils.format_requested_at(),
        name=latest.get("Name"),
        schema_id=latest.get("Id"),
        runbook=latest.get("Runbook"),
        run_args=latest.get("Run_Args"),
        worker=latest.get("Worker"),
        group=latest.get("Group"),
        log_msg=message,
        oncall=latest.get("OnCall"),
        initiator=latest.get("Initiator"),
        resource_info=resource_info if isinstance(resource_info, dict) else None,
        monitor_condition=latest.get("MonitorCondition"),
        severity=latest.get("Severity"),
        team=latest.get("team"),
    )


_DETAIL_COLUMNS = _LIST_COLUMNS + [
    "Run_Args",
    "Group",
    "ResourceInfo",
    "MonitorCondition",
    "Severity",
    "OnCall",
]


def close_execution(req: HttpRequest) -> HttpResponse:
    """Write a terminal status row for an execution that will never report back."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res

    body = _read_body(req)
    exec_id, partition, bad = _validate_target(req, body)
    if bad:
        return bad
    new_status = str(body.get("status") or "failed").strip().lower()
    if new_status not in _CLOSE_STATUSES:
        return _json({"error": f"status must be one of {sorted(_CLOSE_STATUSES)}"}, 400)
    reason = str(body.get("reason") or "").strip()[:500]

    try:
        rows = _exec_rows(exec_id, partition, _DETAIL_COLUMNS)
    except Exception:
        logging.exception("backoffice close: read failed")
        return _json({"error": "Failed to read execution"}, 500)
    latest = executions.latest_log_entity(rows)
    if not latest:
        return _json({"error": "Execution not found"}, 404)
    current = str(latest.get("Status") or "").strip().lower()
    if current not in _NON_TERMINAL:
        return _json({"error": f"Execution already finished ({current})"}, 409)

    operator = _operator(session)
    message = f"Closed by {operator} from backoffice"
    if reason:
        message += f": {reason}"
    entity = _close_entity(latest, partition, exec_id, new_status, message)
    try:
        storage.get_table_client(TABLE_NAME).upsert_entity(entity=entity)
    except Exception:
        logging.exception("backoffice close: write failed")
        return _json({"error": "Failed to write status"}, 500)

    from routes import logs as logs_routes

    logs_routes._cache.clear()
    audit.log_audit(
        user=operator,
        action="BACKOFFICE_CLOSE_EXECUTION",
        target=exec_id,
        details=f"{current} -> {new_status}. {reason}".strip(),
        team=latest.get("team"),
    )
    return _json({"exec_id": exec_id, "from": current, "status": new_status})


def reanalyze(req: HttpRequest) -> HttpResponse:
    """Re-queue the AI triage for a failed execution (or unstick a stale one)."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res

    body = _read_body(req)
    exec_id, partition, bad = _validate_target(req, body, partition_optional=True)
    if bad:
        return bad
    if not ai_triage._agent_enabled():
        return _json({"error": "AI agent is disabled (AI_AGENT_ENABLED)"}, 409)

    try:
        rows = _locate_rows(exec_id, partition)
    except Exception:
        logging.exception("backoffice reanalyze: read failed")
        return _json({"error": "Failed to read execution"}, 500)
    latest = executions.latest_log_entity(rows)
    if not latest:
        return _json({"error": "Execution not found"}, 404)
    status = str(latest.get("Status") or "").strip().lower()
    if status not in _TERMINAL_FAILURE:
        return _json(
            {"error": f"Only failed executions can be analyzed ({status})"}, 409
        )

    try:
        latest = log_blobs.hydrate_log_field(latest)
    except Exception:
        logging.warning("backoffice reanalyze: could not hydrate log blob")
    try:
        resource_info = json.loads(latest.get("ResourceInfo") or "{}")
    except Exception:
        resource_info = {}
    payload = {
        "exec_id": exec_id,
        "id": latest.get("Id"),
        "name": latest.get("Name"),
        "runbook": latest.get("Runbook"),
        "run_args": latest.get("Run_Args"),
        "monitor_condition": latest.get("MonitorCondition"),
        "severity": latest.get("Severity"),
        "initiator": latest.get("Initiator"),
        "team": latest.get("team"),
    }
    ai_triage.enqueue_analysis(
        body=payload,
        status_label=status,
        resource_info=resource_info if isinstance(resource_info, dict) else {},
        routing_info={"team": latest.get("team")},
        logs_raw=str(latest.get("Log") or ""),
    )
    audit.log_audit(
        user=_operator(session),
        action="BACKOFFICE_REANALYZE",
        target=exec_id,
        team=latest.get("team"),
    )
    return _json({"exec_id": exec_id, "queued": True})


def clear_analysis(req: HttpRequest) -> HttpResponse:
    """Drop a stale AI analysis entity so the UI stops showing 'processing'."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    exec_id = str(req.route_params.get("exec_id") or "").strip()
    if not _EXEC_ID_RE.match(exec_id):
        return _json({"error": "Invalid exec_id"}, 400)
    try:
        from azure.core.exceptions import ResourceNotFoundError

        table = storage.get_table_client(TABLE_AI_ANALYSIS, conn_env=STORAGE_CONNECTION)
        try:
            table.delete_entity(partition_key="AiAnalysis", row_key=exec_id)
        except ResourceNotFoundError:
            return _json({"error": "Analysis not found"}, 404)
    except Exception:
        logging.exception("backoffice clear analysis failed")
        return _json({"error": "Failed to clear analysis"}, 500)
    audit.log_audit(
        user=_operator(session),
        action="BACKOFFICE_CLEAR_ANALYSIS",
        target=exec_id,
    )
    return _json({"exec_id": exec_id, "cleared": True})


AUTOCLOSE_KEY = "BACKOFFICE_AUTOCLOSE_MINUTES"
_AUTOCLOSE_MIN = 15
_AUTOCLOSE_MAX = 7 * 24 * 60


def _read_autoclose_minutes() -> int:
    """Auto-close threshold in minutes; 0 (or unreadable/invalid) means disabled."""
    try:
        entity = storage.get_table_client(TABLE_SETTINGS).get_entity(
            partition_key="GlobalConfig", row_key=AUTOCLOSE_KEY
        )
        value = int(str(entity.get("value") or "0").strip())
    except Exception:
        return 0
    if value <= 0:
        return 0
    return max(_AUTOCLOSE_MIN, min(value, _AUTOCLOSE_MAX))


def auto_close_stuck_executions() -> int:
    """Close `no_progress` executions older than the configured threshold.

    Safe to run on several replicas: the terminal RowKey is deterministic, so a
    concurrent run just upserts the same row. Pending approvals are never touched.
    Returns the number of executions closed.
    """
    threshold = _read_autoclose_minutes()
    if not threshold:
        return 0
    days = max(2, threshold // (24 * 60) + 2)
    closed = 0
    table = storage.get_table_client(TABLE_NAME)
    for item in find_stuck_executions(min(days, _MAX_DAYS), threshold):
        if item.get("reason") != "no_progress":
            continue
        partition, exec_id = item["partition"], item["exec_id"]
        try:
            rows = _exec_rows(exec_id, partition, _DETAIL_COLUMNS)
            latest = executions.latest_log_entity(rows)
            if not latest:
                continue
            if str(latest.get("Status") or "").strip().lower() not in _NON_TERMINAL:
                continue
            message = (
                f"Auto-closed by backoffice: no progress for {item['age_minutes']} min"
            )
            table.upsert_entity(
                entity=_close_entity(latest, partition, exec_id, "failed", message)
            )
            audit.log_audit(
                user="system",
                action="BACKOFFICE_AUTOCLOSE_EXECUTION",
                target=exec_id,
                details=f"{item.get('status')} -> failed after {item['age_minutes']} min",
                team=latest.get("team"),
            )
            closed += 1
        except Exception:
            logging.exception("backoffice auto-close failed for %s", exec_id)
    if closed:
        from routes import logs as logs_routes

        logs_routes._cache.clear()
    return closed


def requeue(req: HttpRequest) -> HttpResponse:
    """Re-send an `accepted` execution that no worker picked up."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    body = _read_body(req)
    exec_id, partition, bad = _validate_target(req, body)
    if bad:
        return bad
    if maintenance.is_active():
        return _json(
            {"error": "Maintenance mode is active: runbooks are not executed"}, 503
        )

    try:
        rows = _exec_rows(exec_id, partition, _DETAIL_COLUMNS)
    except Exception:
        logging.exception("backoffice requeue: read failed")
        return _json({"error": "Failed to read execution"}, 500)
    latest = executions.latest_log_entity(rows)
    if not latest:
        return _json({"error": "Execution not found"}, 404)
    status = str(latest.get("Status") or "").strip().lower()
    if status != "accepted":
        return _json(
            {
                "error": f"Only 'accepted' executions can be re-queued ({status}): "
                "a running one could be executed twice"
            },
            409,
        )
    if str(latest.get("ApprovalRequired") or "").strip().lower() == "true":
        return _json({"error": "Executions awaiting approval cannot be re-queued"}, 409)

    operator = _operator(session)
    result, err = enqueue_from_row(
        latest,
        exec_id=exec_id,
        partition=partition,
        row_key=f"{exec_id}_requeue_{int(datetime.now(timezone.utc).timestamp())}",
        note=f"Re-queued by {operator} from backoffice",
    )
    if err:
        return _json({"error": err[0]}, err[1])

    from routes import logs as logs_routes

    logs_routes._cache.clear()
    audit.log_audit(
        user=operator,
        action="BACKOFFICE_REQUEUE",
        target=exec_id,
        details=f"queue={result['queue']}",
        team=latest.get("team"),
    )
    return _json({"exec_id": exec_id, "queue": result["queue"], "requeued": True})


def enqueue_from_row(
    latest: dict,
    *,
    exec_id: str,
    partition: str,
    row_key: str,
    note: str,
) -> tuple[Optional[dict], Optional[tuple[str, int]]]:
    """Rebuild the worker payload from a log row's schema and enqueue it.

    Returns ({"queue": name}, None) on success or (None, (message, http_status)).
    Writes an `accepted` row under `partition`/`row_key` for `exec_id`.
    """
    schema_rows = (
        storage.rows_from_binding(storage.query_table_rows(TABLE_SCHEMAS)) or []
    )
    entity = schema_lookup.find_schema_entity(
        schema_rows, [str(latest.get("Id") or "")]
    )
    if not entity:
        return None, ("Runbook schema no longer exists", 404)
    try:
        resource_info = json.loads(latest.get("ResourceInfo") or "{}")
    except Exception:
        resource_info = {}
    if not isinstance(resource_info, dict):
        resource_info = {}
    schema = Schema(
        id=schema_lookup.get_entity_id(entity),
        entity=entity,
        monitor_condition=latest.get("MonitorCondition"),
        severity=latest.get("Severity"),
    )
    if not schema.enabled:
        return None, ("Runbook is disabled", 409)
    if schema.require_approval:
        return None, (
            "Runbook requires approval: trigger it again to go through the gate",
            409,
        )
    workers_json = storage.query_table_rows(TABLE_WORKERS_SCHEMAS)
    queue = worker_routing.worker_routing(workers_json, schema)
    if not queue:
        return None, (f"No active worker available for {schema.worker}", 409)

    requested_at = utils.format_requested_at()
    payload = dispatch.build_queue_payload(
        schema,
        exec_id=exec_id,
        requested_at=requested_at,
        initiator=latest.get("Initiator"),
        monitor_condition=latest.get("MonitorCondition"),
        severity=latest.get("Severity"),
        resource_info=resource_info,
        routing_info={"team": latest.get("team")},
    )
    try:
        storage.enqueue_queue_payload(queue, payload)
    except Exception:
        logging.exception("backoffice enqueue failed")
        return None, ("Failed to enqueue", 500)

    marker = executions.build_log_entry(
        status="accepted",
        partition_key=partition,
        row_key=row_key,
        exec_id=exec_id,
        requested_at=requested_at,
        name=latest.get("Name"),
        schema_id=latest.get("Id"),
        runbook=latest.get("Runbook")
        if latest.get("Runbook") != "alarm routed"
        else schema.runbook,
        run_args=schema.run_args,
        worker=schema.worker,
        group=schema.group,
        log_msg=f"{note} on {queue}",
        oncall=schema.oncall,
        initiator=latest.get("Initiator"),
        monitor_condition=latest.get("MonitorCondition"),
        severity=latest.get("Severity"),
        team=latest.get("team"),
        resource_info=resource_info or None,
    )
    try:
        storage.get_table_client(TABLE_NAME).upsert_entity(entity=marker)
    except Exception:
        logging.exception("backoffice enqueue: status row write failed")
    return {"queue": queue}, None


def _queue_depth(name: str) -> dict:
    try:
        props = storage.get_queue_client(name).get_queue_properties()
        return {"name": name, "messages": int(props.approximate_message_count or 0)}
    except Exception as e:
        return {"name": name, "messages": None, "error": type(e).__name__}


def health(req: HttpRequest) -> HttpResponse:
    """Workers (heartbeat age) and queue depths."""
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    now = datetime.now(timezone.utc)
    workers_out: list[dict] = []
    try:
        rows = storage.get_table_client(TABLE_WORKERS_SCHEMAS).list_entities()
        for w in rows:
            seen = w.get("LastSeen")
            age = None
            try:
                dt = (
                    seen
                    if isinstance(seen, datetime)
                    else datetime.fromisoformat(str(seen).replace("Z", "+00:00"))
                )
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age = max(0, int((now - dt).total_seconds()))
            except Exception:
                pass
            workers_out.append(
                {
                    "worker": w.get("RowKey"),
                    "capability": w.get("PartitionKey"),
                    "queue": w.get("Queue"),
                    "team": w.get("team"),
                    "last_seen": str(seen) if seen else None,
                    "age_seconds": age,
                    "active": age is not None and age <= 180,
                }
            )
    except Exception:
        logging.exception("backoffice health: workers read failed")
        return _json({"error": "Failed to read workers"}, 500)
    workers_out.sort(key=lambda w: (not w["active"], str(w["worker"])))

    names = []
    for name in [w["queue"] for w in workers_out] + [
        NOTIFICATION_QUEUE_NAME,
        AI_ANALYSIS_QUEUE_NAME,
    ]:
        if name and name not in names:
            names.append(str(name))
    queues = [_queue_depth(n) for n in names]
    return _json(
        {
            "workers": workers_out,
            "queues": queues,
            "autoclose_minutes": _read_autoclose_minutes(),
        }
    )


def _route(handler):
    async def _endpoint(request: Request):
        req = await from_starlette(request)
        return await run_in_threadpool(lambda: to_starlette(handler(req)))

    return _endpoint


router.add_api_route(
    "/backoffice/overview",
    _route(overview),
    methods=["GET", "OPTIONS"],
    name="backoffice_overview",
)
router.add_api_route(
    "/backoffice/executions/{exec_id}/close",
    _route(close_execution),
    methods=["POST", "OPTIONS"],
    name="backoffice_close_execution",
)
router.add_api_route(
    "/backoffice/executions/{exec_id}/reanalyze",
    _route(reanalyze),
    methods=["POST", "OPTIONS"],
    name="backoffice_reanalyze",
)
router.add_api_route(
    "/backoffice/analyses/{exec_id}/clear",
    _route(clear_analysis),
    methods=["POST", "OPTIONS"],
    name="backoffice_clear_analysis",
)
router.add_api_route(
    "/backoffice/executions/{exec_id}/requeue",
    _route(requeue),
    methods=["POST", "OPTIONS"],
    name="backoffice_requeue",
)
router.add_api_route(
    "/backoffice/health",
    _route(health),
    methods=["GET", "OPTIONS"],
    name="backoffice_health",
)
