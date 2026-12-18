"""Backoffice, operations side: held-alert replay, approvals oversight,
per-runbook reliability and the routing simulator.

Admin-only like the rest of the backoffice; every mutation is audited.
"""

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import detection
import smart_routing
import utils
from core.config import TABLE_NAME, TABLE_SCHEMAS
from core.http import HttpRequest, HttpResponse
from fastapi import APIRouter
from routes.backoffice import (
    _DETAIL_COLUMNS,
    _EXEC_ID_RE,
    _LIST_COLUMNS,
    _PARTITION_RE,
    _admin,
    _age_minutes,
    _close_entity,
    _exec_rows,
    _int_param,
    _json,
    _operator,
    _read_body,
    _recent_partitions,
    _route,
    _validate_target,
    enqueue_from_row,
)
from services import execution_request
from utils import create_cors_response

from core import audit, executions, maintenance, schema_lookup, storage

router = APIRouter()

REPLAYED_PREFIX = "Replayed as "
_MAX_REPLAY = 50
_SUCCESS = {"succeeded", "completed"}
_FAILURE = {"failed", "error"}
_DECISION_CLAIMS = "decision-claims"


# ---------------------------------------------------------------- replay inbox


def _group_by_exec(rows: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        exec_id = str(row.get("ExecId") or "").strip()
        if exec_id:
            grouped.setdefault(exec_id, []).append(row)
    return grouped


def _is_replay_marker(row: dict) -> bool:
    return str(row.get("Log") or "").startswith(REPLAYED_PREFIX)


def find_routed(days: int) -> list[dict]:
    """Executions whose final state is `routed` (held back, never executed)."""
    table = storage.get_table_client(TABLE_NAME)
    now = datetime.now(timezone.utc)
    items: list[dict] = []
    for partition in _recent_partitions(days):
        rows = table.query_entities(
            query_filter=(f"PartitionKey eq '{storage.odata_quote(partition)}'"),
            select=_LIST_COLUMNS + ["Log", "Severity", "MonitorCondition"],
        )
        for group in _group_by_exec(list(rows)).values():
            replayed = any(_is_replay_marker(r) for r in group)
            primary = [r for r in group if not _is_replay_marker(r)]
            latest = executions.latest_log_entity(primary)
            if not latest or str(latest.get("Status") or "").lower() != "routed":
                continue
            unmatched = str(latest.get("Runbook") or "") == "alarm routed"
            items.append(
                {
                    "exec_id": latest.get("ExecId"),
                    "partition": latest.get("PartitionKey"),
                    "schema_id": latest.get("Id"),
                    "name": latest.get("Name"),
                    "runbook": latest.get("Runbook"),
                    "severity": latest.get("Severity"),
                    "team": latest.get("team"),
                    "requested_at": latest.get("RequestedAt"),
                    "age_minutes": _age_minutes(latest.get("RequestedAt"), now),
                    # unmatched = no schema existed; otherwise held by maintenance/disabled
                    "kind": "unmatched" if unmatched else "held",
                    "replayed": replayed,
                }
            )
    items.sort(key=lambda i: i["age_minutes"] if i["age_minutes"] is not None else 0)
    return items


def _missing_runbooks(items: list[dict]) -> list[dict]:
    counts: dict[str, dict] = {}
    for item in items:
        if item["kind"] != "unmatched" or item["replayed"]:
            continue
        key = str(item.get("schema_id") or "—")
        entry = counts.setdefault(
            key, {"schema_id": key, "name": item.get("name"), "count": 0}
        )
        entry["count"] += 1
    return sorted(counts.values(), key=lambda e: e["count"], reverse=True)[:20]


def routed_overview(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    days = _int_param(req, "days", 2, 1, 14)
    try:
        items = find_routed(days)
    except Exception:
        logging.exception("backoffice routed: read failed")
        return _json({"error": "Failed to read executions"}, 500)
    return _json(
        {
            "days": days,
            "items": items[:300],
            "total": len(items),
            "missing_runbooks": _missing_runbooks(items),
            "maintenance": maintenance.get_state(),
        }
    )


def replay_routed(req: HttpRequest) -> HttpResponse:
    """Run held alerts for real: each becomes a new execution."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    body = _read_body(req)
    raw_items = body.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return _json({"error": "items must be a non-empty list"}, 400)
    if len(raw_items) > _MAX_REPLAY:
        return _json({"error": f"At most {_MAX_REPLAY} items per call"}, 400)
    if maintenance.is_active():
        return _json(
            {"error": "Maintenance mode is active: nothing would be executed"}, 503
        )

    operator = _operator(session)
    table = storage.get_table_client(TABLE_NAME)
    results: list[dict] = []
    for raw in raw_items:
        exec_id = str((raw or {}).get("exec_id") or "").strip()
        partition = str((raw or {}).get("partition") or "").strip()
        if not _EXEC_ID_RE.match(exec_id) or not _PARTITION_RE.match(partition):
            results.append({"exec_id": exec_id, "ok": False, "error": "Invalid item"})
            continue
        try:
            rows = _exec_rows(exec_id, partition, _DETAIL_COLUMNS + ["Log"])
            if any(_is_replay_marker(r) for r in rows):
                results.append(
                    {"exec_id": exec_id, "ok": False, "error": "Already replayed"}
                )
                continue
            latest = executions.latest_log_entity(rows)
            if not latest:
                results.append({"exec_id": exec_id, "ok": False, "error": "Not found"})
                continue
            if str(latest.get("Status") or "").lower() != "routed":
                results.append(
                    {"exec_id": exec_id, "ok": False, "error": "Not in routed state"}
                )
                continue
            new_exec_id = str(uuid.uuid4())
            result, err = enqueue_from_row(
                latest,
                exec_id=new_exec_id,
                partition=utils.today_partition_key(),
                row_key=new_exec_id,
                note=f"Replayed from {exec_id} by {operator}",
            )
            if err:
                results.append({"exec_id": exec_id, "ok": False, "error": err[0]})
                continue
            marker = _close_entity(
                latest,
                partition,
                exec_id,
                "routed",
                f"{REPLAYED_PREFIX}{new_exec_id} by {operator}",
            )
            marker["RowKey"] = f"{exec_id}_replayed"
            table.upsert_entity(entity=marker)
            audit.log_audit(
                user=operator,
                action="BACKOFFICE_REPLAY",
                target=exec_id,
                details=f"new_exec_id={new_exec_id} queue={result['queue']}",
                team=latest.get("team"),
            )
            results.append({"exec_id": exec_id, "ok": True, "new_exec_id": new_exec_id})
        except Exception:
            logging.exception("backoffice replay failed for %s", exec_id)
            results.append(
                {"exec_id": exec_id, "ok": False, "error": "Unexpected error"}
            )

    from routes import logs as logs_routes

    logs_routes._cache.clear()
    return _json({"results": results, "replayed": sum(1 for r in results if r["ok"])})


# ------------------------------------------------------------------ approvals


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"true", "1", "yes"}


def find_pending_approvals(days: int) -> list[dict]:
    from routes.backoffice import _approval_expired

    table = storage.get_table_client(TABLE_NAME)
    now = datetime.now(timezone.utc)
    items: list[dict] = []
    for partition in _recent_partitions(days):
        rows = table.query_entities(
            query_filter=f"PartitionKey eq '{storage.odata_quote(partition)}'",
            select=_LIST_COLUMNS,
        )
        for group in _group_by_exec(list(rows)).values():
            latest = executions.latest_log_entity(group)
            if not latest:
                continue
            if str(latest.get("Status") or "").lower() != "pending":
                continue
            if not _truthy(latest.get("ApprovalRequired")):
                continue
            items.append(
                {
                    "exec_id": latest.get("ExecId"),
                    "partition": latest.get("PartitionKey"),
                    "name": latest.get("Name"),
                    "runbook": latest.get("Runbook"),
                    "team": latest.get("team"),
                    "initiator": latest.get("Initiator"),
                    "requested_at": latest.get("RequestedAt"),
                    "expires_at": latest.get("ApprovalExpiresAt"),
                    "age_minutes": _age_minutes(latest.get("RequestedAt"), now),
                    "expired": _approval_expired(latest, now),
                }
            )
    items.sort(key=lambda i: i["age_minutes"] or 0, reverse=True)
    return items[:200]


def approvals_overview(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    days = _int_param(req, "days", 7, 1, 14)
    try:
        items = find_pending_approvals(days)
    except Exception:
        logging.exception("backoffice approvals: read failed")
        return _json({"error": "Failed to read approvals"}, 500)
    return _json({"days": days, "items": items})


def cancel_approval(req: HttpRequest) -> HttpResponse:
    """Reject a pending approval on behalf of nobody: orphaned or expired requests."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    body = _read_body(req)
    exec_id, partition, bad = _validate_target(req, body)
    if bad:
        return bad
    reason = str(body.get("reason") or "").strip()[:500]
    try:
        rows = _exec_rows(exec_id, partition, _DETAIL_COLUMNS)
    except Exception:
        logging.exception("backoffice cancel approval: read failed")
        return _json({"error": "Failed to read execution"}, 500)
    latest = executions.latest_log_entity(rows)
    if not latest:
        return _json({"error": "Execution not found"}, 404)
    status = str(latest.get("Status") or "").lower()
    if status != "pending" or not _truthy(latest.get("ApprovalRequired")):
        return _json({"error": f"Not awaiting approval ({status})"}, 409)

    # Same atomic claim the approve/reject links use: a late click on an old
    # Slack/JSM link must not run something the admin just cancelled.
    if not storage.claim_once(TABLE_NAME, _DECISION_CLAIMS, exec_id):
        return _json({"error": "Already decided"}, 409)
    operator = _operator(session)
    message = f"Approval cancelled by {operator} from backoffice"
    if reason:
        message += f": {reason}"
    try:
        storage.get_table_client(TABLE_NAME).upsert_entity(
            entity=_close_entity(latest, partition, exec_id, "rejected", message)
        )
    except Exception:
        logging.exception("backoffice cancel approval: write failed")
        try:
            storage.get_table_client(TABLE_NAME).delete_entity(
                partition_key=_DECISION_CLAIMS, row_key=exec_id
            )
        except Exception:
            logging.warning("backoffice cancel approval: could not release claim")
        return _json({"error": "Failed to write status"}, 500)

    from routes import logs as logs_routes

    logs_routes._cache.clear()
    audit.log_audit(
        user=operator,
        action="BACKOFFICE_CANCEL_APPROVAL",
        target=exec_id,
        details=reason,
        team=latest.get("team"),
    )
    return _json({"exec_id": exec_id, "status": "rejected"})


# ---------------------------------------------------------------- reliability

_RELIABILITY_TTL = 60
_reliability_cache: dict[int, tuple[float, dict]] = {}
_REL_COLUMNS = ["PartitionKey", "ExecId", "Status", "Id", "Name", "RequestedAt", "team"]


def _dt(value: Any) -> Optional[datetime]:
    parsed = executions.parse_dt_local(str(value or ""))
    return parsed.replace(tzinfo=None) if parsed else None


def _summarize_execution(group: list[dict]) -> Optional[dict]:
    latest = executions.latest_log_entity(group)
    if not latest:
        return None
    status = str(latest.get("Status") or "").lower()
    times = [t for t in (_dt(r.get("RequestedAt")) for r in group) if t]
    started = min(times) if times else None
    duration = None
    if status in _SUCCESS | _FAILURE and started:
        ended = _dt(latest.get("RequestedAt"))
        if ended and ended >= started:
            duration = (ended - started).total_seconds()
    outcome = (
        "success" if status in _SUCCESS else "failure" if status in _FAILURE else None
    )
    return {
        "schema_id": str(latest.get("Id") or ""),
        "name": latest.get("Name"),
        "team": latest.get("team"),
        "outcome": outcome,
        "started": started,
        "duration": duration,
    }


def _aggregate(execs: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for e in sorted(execs, key=lambda x: x["started"] or datetime.min):
        if not e["schema_id"]:
            continue
        agg = out.setdefault(
            e["schema_id"],
            {
                "name": e["name"],
                "team": e["team"],
                "runs": 0,
                "succeeded": 0,
                "failed": 0,
                "durations": [],
                "sequence": [],
            },
        )
        agg["runs"] += 1
        agg["name"] = e["name"] or agg["name"]
        if e["outcome"] == "success":
            agg["succeeded"] += 1
        elif e["outcome"] == "failure":
            agg["failed"] += 1
        if e["outcome"]:
            agg["sequence"].append(e["outcome"])
        if e["duration"] is not None:
            agg["durations"].append(e["duration"])
    return out


def _rate(agg: Optional[dict]) -> Optional[float]:
    if not agg:
        return None
    finished = agg["succeeded"] + agg["failed"]
    return round(agg["succeeded"] / finished * 100, 1) if finished else None


def _avg(agg: Optional[dict]) -> Optional[float]:
    if not agg or not agg["durations"]:
        return None
    return round(sum(agg["durations"]) / len(agg["durations"]), 1)


def is_flaky(sequence: list[str]) -> bool:
    """Alternating outcomes: enough runs, both outcomes common, many flips."""
    if len(sequence) < 4:
        return False
    flips = sum(1 for a, b in zip(sequence, sequence[1:]) if a != b)
    failures = sequence.count("failure") / len(sequence)
    return flips >= 3 and 0.2 <= failures <= 0.8


def compute_reliability(days: int) -> dict:
    table = storage.get_table_client(TABLE_NAME)
    partitions = _recent_partitions(days * 2)
    current_p = set(partitions[:days])
    current: list[dict] = []
    previous: list[dict] = []
    for partition in partitions:
        rows = table.query_entities(
            query_filter=f"PartitionKey eq '{storage.odata_quote(partition)}'",
            select=_REL_COLUMNS,
        )
        bucket = current if partition in current_p else previous
        for group in _group_by_exec(list(rows)).values():
            summary = _summarize_execution(group)
            if summary:
                bucket.append(summary)
    cur, prev = _aggregate(current), _aggregate(previous)

    runbooks = []
    for sid, agg in cur.items():
        before = prev.get(sid)
        rate, rate_before = _rate(agg), _rate(before)
        avg, avg_before = _avg(agg), _avg(before)
        regression = bool(
            avg is not None
            and avg_before
            and avg > avg_before * 1.5
            and avg - avg_before >= 30
        )
        runbooks.append(
            {
                "schema_id": sid,
                "name": agg["name"],
                "team": agg["team"],
                "runs": agg["runs"],
                "succeeded": agg["succeeded"],
                "failed": agg["failed"],
                "success_rate": rate,
                "previous_rate": rate_before,
                "previous_runs": before["runs"] if before else 0,
                "avg_seconds": avg,
                "previous_avg_seconds": avg_before,
                "flaky": is_flaky(agg["sequence"]),
                "slower": regression,
            }
        )
    runbooks.sort(key=lambda r: (r["failed"], r["runs"]), reverse=True)

    seen = set(cur) | set(prev)
    schema_rows = (
        storage.rows_from_binding(storage.query_table_rows(TABLE_SCHEMAS)) or []
    )
    unused = []
    for entity in schema_rows:
        sid = schema_lookup.get_entity_id(entity)
        if not sid or sid in seen:
            continue
        unused.append(
            {
                "schema_id": sid,
                "name": entity.get("name"),
                "team": entity.get("team") or "default",
                "enabled": str(entity.get("enabled", "true")).strip().lower() == "true",
            }
        )
    return {
        "days": days,
        "runbooks": runbooks[:100],
        "unused": unused[:200],
        "total_runs": sum(r["runs"] for r in runbooks),
    }


def reliability(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    days = _int_param(req, "days", 7, 1, 14)
    cached = _reliability_cache.get(days)
    if cached and time.monotonic() < cached[0]:
        return _json(cached[1])
    try:
        data = compute_reliability(days)
    except Exception:
        logging.exception("backoffice reliability failed")
        return _json({"error": "Failed to compute reliability"}, 500)
    _reliability_cache[days] = (time.monotonic() + _RELIABILITY_TTL, data)
    return _json(data)


# ------------------------------------------------------------ routing simulator

_SIM_STATUSES = {
    "accepted",
    "succeeded",
    "error",
    "failed",
    "timeout",
    "routed",
    "scheduled",
}


def _redact_action(action: Any) -> dict:
    return {
        "type": action.type,
        "channel": action.channel,
        "team": action.team,
        "has_token": bool(action.token),
        "has_api_key": bool(action.apiKey),
    }


def simulate_routing(req: HttpRequest) -> HttpResponse:
    """Dry run: what would Trigger do with this alert, and who gets notified."""
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    body = _read_body(req)
    payload = body.get("payload")
    if not isinstance(payload, dict) or not payload:
        return _json({"error": "payload must be a JSON object"}, 400)
    status = str(body.get("status") or "failed").strip().lower()
    if status not in _SIM_STATUSES:
        return _json({"error": f"status must be one of {sorted(_SIM_STATUSES)}"}, 400)
    explicit_id = str(body.get("schema_id") or "").strip()

    fake = HttpRequest(
        "POST",
        "http://simulation",
        params={"id": explicit_id} if explicit_id else {},
        body=json.dumps(payload).encode(),
    )
    try:
        parsed = detection.parse_resource_fields(fake)
        schema_ids = execution_request._schema_ids(fake, parsed)
    except Exception as e:
        return _json({"error": f"Could not parse the payload: {type(e).__name__}"}, 400)

    monitor_condition = parsed.get("monitorCondition") or ""
    severity = parsed.get("severity") or ""
    is_alert = bool(monitor_condition and severity)

    schema_rows = (
        storage.rows_from_binding(storage.query_table_rows(TABLE_SCHEMAS)) or []
    )
    entity = schema_lookup.find_schema_entity(schema_rows, schema_ids)
    schema_info: Optional[dict] = None
    if entity:
        enabled = str(entity.get("enabled", "true")).strip().lower() == "true"
        needs_approval = (
            str(entity.get("require_approval", "false")).strip().lower() == "true"
        )
        schema_info = {
            "id": schema_lookup.get_entity_id(entity),
            "name": entity.get("name"),
            "runbook": entity.get("runbook"),
            "worker": entity.get("worker"),
            "team": entity.get("team") or "default",
            "enabled": enabled,
            "require_approval": needs_approval,
            "oncall": str(entity.get("oncall", "false")).strip().lower() == "true",
        }
        if maintenance.is_active():
            outcome = "routed_maintenance"
        elif not enabled:
            outcome = "routed_disabled"
        elif needs_approval:
            outcome = "approval_requested"
        else:
            outcome = "dispatch"
    else:
        outcome = "routed_unmatched" if is_alert else "ignored"

    team = str(body.get("team") or (schema_info or {}).get("team") or "default")
    decision_out: Optional[dict] = None
    try:
        ctx_body = {
            "resource_id": parsed.get("resourceId"),
            "resource_group": parsed.get("resourceGroup"),
            "resource_name": parsed.get("resourceName"),
            "namespace": parsed.get("namespace"),
            "name": (schema_info or {}).get("name") or parsed.get("resourceName"),
            "id": (schema_info or {}).get("id")
            or (schema_ids[0] if schema_ids else ""),
            "severity": severity,
            "oncall": bool((schema_info or {}).get("oncall", True)),
            "exec_id": "simulation",
            "team": team,
        }
        from services.status_notifications import routing_context

        ctx = routing_context(ctx_body, status, {"team": team}, {"team": team})
        decision = smart_routing.route_alert(ctx)
        decision_out = {
            "reason": decision.reason,
            "matched_rule_index": decision.matched_rule_index,
            "matched_team": decision.matched_team,
            "jsm_allowed": decision.jsm_allowed,
            "actions": [_redact_action(a) for a in decision.actions],
        }
    except Exception:
        logging.exception("backoffice simulate: routing failed")
        decision_out = {"error": "Routing evaluation failed"}

    return _json(
        {
            "parsed": {
                "source": parsed.get("source"),
                "resource_name": parsed.get("resourceName"),
                "resource_group": parsed.get("resourceGroup"),
                "resource_id": parsed.get("resourceId"),
                "monitor_condition": monitor_condition,
                "severity": severity,
                "namespace": parsed.get("namespace"),
                "schema_ids": schema_ids,
                "is_alert": is_alert,
            },
            "schema": schema_info,
            "outcome": outcome,
            "maintenance": maintenance.is_active(),
            "status": status,
            "team": team,
            "routing": decision_out,
        }
    )


for _path, _handler, _methods, _name in (
    ("/backoffice/routed", routed_overview, ["GET", "OPTIONS"], "backoffice_routed"),
    (
        "/backoffice/routed/replay",
        replay_routed,
        ["POST", "OPTIONS"],
        "backoffice_replay",
    ),
    (
        "/backoffice/approvals",
        approvals_overview,
        ["GET", "OPTIONS"],
        "backoffice_approvals",
    ),
    (
        "/backoffice/approvals/{exec_id}/cancel",
        cancel_approval,
        ["POST", "OPTIONS"],
        "backoffice_cancel_approval",
    ),
    (
        "/backoffice/reliability",
        reliability,
        ["GET", "OPTIONS"],
        "backoffice_reliability",
    ),
    (
        "/backoffice/routing/simulate",
        simulate_routing,
        ["POST", "OPTIONS"],
        "backoffice_simulate",
    ),
):
    router.add_api_route(_path, _route(_handler), methods=_methods, name=_name)
