"""Backoffice, administration side: config doctor, users/tokens/sessions,
log retention and queue inspection.

Admin-only; every mutation is audited. Destructive actions (purge) need an
explicit typed confirmation and are capped per call.
"""

import itertools
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from core.config import (
    AI_ANALYSIS_QUEUE_NAME,
    APPROVAL_SECRET,
    NOTIFICATION_QUEUE_NAME,
    SESSION_SECRET,
    TABLE_NAME,
    TABLE_SCHEDULES,
    TABLE_SCHEMAS,
    TABLE_TEAMS,
    TABLE_USERS,
    TABLE_WORKERS_SCHEMAS,
)
from core.http import HttpRequest, HttpResponse
from fastapi import APIRouter
from routes.backoffice import (
    _admin,
    _int_param,
    _json,
    _operator,
    _read_autoclose_minutes,
    _read_body,
    _route,
)
from utils import create_cors_response

from core import audit, log_blobs, maintenance, security, storage, team_access

router = APIRouter()

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@+-]{1,128}$")
_QUEUE_RE = re.compile(r"^[a-z0-9-]{3,63}$")
_PEEK_FIELDS = (
    "exec_id",
    "id",
    "name",
    "runbook",
    "status",
    "team",
    "worker",
    "requestedAt",
    "initiator",
    "severity",
)
_FALLBACK_QUEUE = "cloudo-default"
_MIN_RETENTION_DAYS = 30
_PURGE_ROWS_PER_CALL = 1500
_COUNT_CAP = 20000


# --------------------------------------------------------------- config doctor


def _check(
    check_id: str,
    title: str,
    problems: list[str],
    *,
    severity: str = "warn",
    ok_detail: str = "No issue found.",
    detail: str = "",
    link: Optional[str] = None,
) -> dict:
    return {
        "id": check_id,
        "title": title,
        "status": severity if problems else "ok",
        "detail": detail if problems else ok_detail,
        "items": problems[:30],
        "count": len(problems),
        "link": link,
    }


def _truthy(value: Any, default: bool = True) -> bool:
    text = str(value if value is not None else default).strip().lower()
    return text in {"true", "1", "yes"}


def _worker_pools(workers: list[dict]) -> dict[str, list[dict]]:
    pools: dict[str, list[dict]] = {}
    for w in workers:
        pools.setdefault(str(w.get("PartitionKey") or ""), []).append(w)
    return pools


def _pool_state(pools: dict[str, list[dict]], pool: str, team: str) -> str:
    """'ok' | 'offline' | 'missing' for a capability as seen by `team`."""
    import worker_routing

    candidates = [
        w
        for w in pools.get(pool, [])
        if team_access.entity_team(w) in {"default", team}
    ]
    if not candidates:
        return "missing"
    return "ok" if worker_routing.get_active_workers(candidates, 3) else "offline"


def _safe_list(table_name: str) -> list[dict]:
    try:
        return list(storage.get_table_client(table_name).list_entities())
    except Exception:
        logging.exception("doctor: could not read %s", table_name)
        return []


def _team_notification_problems(team: str) -> list[str]:
    from smart_routing import load_routing_config
    from smart_routing.settings import (
        get_setting,
        resolve_jsm_apikey,
        resolve_slack_token,
    )

    suffix = team.upper().replace("-", "_")
    cfg = (load_routing_config().get("teams") or {}).get(team) or {}
    channel = (cfg.get("slack") or {}).get("channel") or get_setting(
        f"SLACK_CHANNEL_{suffix}"
    )
    problems = []
    if not channel:
        problems.append(f"{team}: no Slack channel")
    if not resolve_slack_token(team):
        problems.append(f"{team}: no Slack token (not even a default one)")
    if not resolve_jsm_apikey(team):
        problems.append(f"{team}: no JSM API key (not even a default one)")
    return problems


def run_doctor() -> list[dict]:
    schemas = _safe_list(TABLE_SCHEMAS)
    workers = _safe_list(TABLE_WORKERS_SCHEMAS)
    schedules = [
        s for s in _safe_list(TABLE_SCHEDULES) if s.get("PartitionKey") == "Schedule"
    ]
    teams = {
        team_access.normalize_team(t.get("RowKey"))
        for t in _safe_list(TABLE_TEAMS)
        if t.get("PartitionKey") == "Team"
    } | {"default"}
    users = [u for u in _safe_list(TABLE_USERS) if u.get("PartitionKey") == "Operator"]
    pools = _worker_pools(workers)
    checks: list[dict] = []

    # Schemas ---------------------------------------------------------------
    no_worker, offline, incomplete, no_team = [], [], [], []
    for e in schemas:
        if not _truthy(e.get("enabled"), True):
            continue
        sid = str(e.get("RowKey") or e.get("id") or e.get("Id") or "?")
        team = team_access.entity_team(e)
        pool = str(e.get("worker") or "").strip()
        if not str(e.get("runbook") or "").strip():
            incomplete.append(f"{sid}: no runbook set")
        if not e.get("team") and not e.get("Team"):
            no_team.append(f"{sid}: no team")
        if not pool:
            no_worker.append(f"{sid}: no worker pool set")
            continue
        state = _pool_state(pools, pool, team)
        if state == "missing":
            no_worker.append(f"{sid}: no worker registered for '{pool}'")
        elif state == "offline":
            offline.append(f"{sid}: every '{pool}' worker is offline")
    checks.append(
        _check(
            "schema_workers",
            "Enabled runbooks without a worker to run on",
            no_worker,
            severity="error",
            detail="These runbooks will fail to dispatch: nothing has ever registered for their worker pool.",
            link="/workers",
        )
    )
    checks.append(
        _check(
            "schema_offline",
            "Runbooks whose workers are all offline",
            offline,
            detail="The pool is known but no worker sent a heartbeat in the last 3 minutes.",
            link="/workers",
        )
    )
    checks.append(
        _check(
            "schema_incomplete",
            "Enabled runbooks with no runbook set",
            incomplete,
            severity="error",
            link="/schemas",
        )
    )
    checks.append(
        _check(
            "schema_team",
            "Runbooks with no team",
            no_team,
            detail="Without a team they fall back to 'default' for notifications and access.",
            link="/schemas",
        )
    )

    # Schedules ------------------------------------------------------------
    sched_problems = []
    for s in schedules:
        if not _truthy(s.get("enabled"), True):
            continue
        name = str(s.get("name") or s.get("RowKey"))
        if not str(s.get("runbook") or "").strip():
            sched_problems.append(f"{name}: no runbook set")
            continue
        pool = str(s.get("worker_pool") or "").strip()
        if not pool:
            sched_problems.append(
                f"{name}: no worker pool (falls back to {_FALLBACK_QUEUE})"
            )
            continue
        state = _pool_state(pools, pool, team_access.entity_team(s))
        if state != "ok":
            sched_problems.append(f"{name}: worker pool '{pool}' is {state}")
    checks.append(
        _check(
            "schedules",
            "Enabled schedules that cannot run",
            sched_problems,
            detail="A schedule fires on time but nobody picks the run up.",
            link="/schedules",
        )
    )

    # Notifications / routing ---------------------------------------------
    notif_problems: list[str] = []
    for team in sorted(teams):
        try:
            notif_problems += _team_notification_problems(team)
        except Exception:
            notif_problems.append(f"{team}: could not be checked")
    checks.append(
        _check(
            "team_notifications",
            "Teams that cannot be notified",
            notif_problems,
            detail="Alerts for these teams have nowhere to go.",
            link="/settings",
        )
    )
    routing_problems = []
    try:
        from smart_routing import load_routing_config

        cfg = load_routing_config()
        rules = cfg.get("rules") or []
        if not rules:
            routing_problems.append("No routing rule: only the JSM fallback remains")
        for idx, rule in enumerate(rules):
            rule_team = rule.get("team")
            if rule_team and team_access.normalize_team(rule_team) not in teams:
                routing_problems.append(f"Rule #{idx}: unknown team '{rule_team}'")
    except Exception:
        routing_problems.append("ROUTING_RULES could not be loaded")
    checks.append(
        _check(
            "routing_rules",
            "Smart routing rules",
            routing_problems,
            link="/smart-routing",
        )
    )

    # Security -------------------------------------------------------------
    secret_problems = []
    if not SESSION_SECRET:
        secret_problems.append("SESSION_SECRET is not set: nobody can log in")
    needs_approval = any(_truthy(e.get("require_approval"), False) for e in schemas)
    if needs_approval and not APPROVAL_SECRET:
        secret_problems.append(
            "APPROVAL_SECRET is not set but runbooks require approval"
        )
    checks.append(
        _check("secrets", "Signing secrets", secret_problems, severity="error")
    )
    legacy = [
        f"{u.get('RowKey')}: API token stored in clear"
        for u in users
        if u.get("api_token")
        and not str(u["api_token"]).startswith(security.API_TOKEN_HASH_PREFIX)
    ]
    checks.append(
        _check(
            "legacy_tokens",
            "API tokens stored in clear text",
            legacy,
            detail="Hash them from the Users tab: they keep working.",
        )
    )

    # Users ------------------------------------------------------------------
    pending = [
        f"{u.get('RowKey')}: waiting for a role"
        for u in users
        if u.get("role") == "PENDING"
    ]
    checks.append(
        _check(
            "users_pending",
            "Registrations waiting for approval",
            pending,
            link="/users",
        )
    )
    orphan = [
        f"{u.get('RowKey')}: team '{u.get('team')}' does not exist"
        for u in users
        if team_access.normalize_team(u.get("team")) not in teams
    ]
    checks.append(_check("users_team", "Users in unknown teams", orphan, link="/users"))

    # System ---------------------------------------------------------------
    state = maintenance.get_state()
    checks.append(
        _check(
            "maintenance",
            "Maintenance mode",
            ["Active: runbooks are routed, not executed"] if state["active"] else [],
            ok_detail="Off.",
            link="/settings",
        )
    )
    checks.append(
        _check(
            "autoclose",
            "Auto-close of stuck executions",
            []
            if _read_autoclose_minutes()
            else ["Off: stuck executions stay open until closed by hand"],
            severity="info",
            ok_detail="Enabled.",
        )
    )
    return checks


def doctor(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    try:
        checks = run_doctor()
    except Exception:
        logging.exception("backoffice doctor failed")
        return _json({"error": "Failed to run checks"}, 500)
    return _json(
        {
            "checks": checks,
            "errors": sum(1 for c in checks if c["status"] == "error"),
            "warnings": sum(1 for c in checks if c["status"] == "warn"),
        }
    )


# ------------------------------------------------------------------------ users


def _user_view(entity: dict) -> dict:
    token = str(entity.get("api_token") or "")
    return {
        "username": entity.get("RowKey"),
        "email": entity.get("email"),
        "role": entity.get("role"),
        "team": entity.get("team") or "default",
        "created_at": entity.get("created_at"),
        "sso": bool(entity.get("sso_provider")),
        "has_api_token": bool(token),
        "legacy_token": bool(token)
        and not token.startswith(security.API_TOKEN_HASH_PREFIX),
        "sessions_valid_after": entity.get("sessions_valid_after"),
    }


def _users_table():
    return storage.get_table_client(TABLE_USERS)


def users_overview(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    try:
        rows = _users_table().query_entities(query_filter="PartitionKey eq 'Operator'")
        users = sorted((_user_view(u) for u in rows), key=lambda u: str(u["username"]))
    except Exception:
        logging.exception("backoffice users failed")
        return _json({"error": "Failed to read users"}, 500)
    return _json({"users": users})


def _username(req: HttpRequest) -> Optional[str]:
    name = str(req.route_params.get("username") or "").strip()
    return name if _USERNAME_RE.match(name) else None


def revoke_token(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    username = _username(req)
    if not username:
        return _json({"error": "Invalid username"}, 400)
    from azure.core.exceptions import ResourceNotFoundError
    from azure.data.tables import UpdateMode

    table = _users_table()
    try:
        entity = table.get_entity(partition_key="Operator", row_key=username)
    except ResourceNotFoundError:
        return _json({"error": "User not found"}, 404)
    if not entity.get("api_token"):
        return _json({"error": "User has no API token"}, 409)
    entity.pop("api_token", None)
    table.update_entity(entity=entity, mode=UpdateMode.REPLACE)
    audit.log_audit(
        user=_operator(session), action="BACKOFFICE_REVOKE_TOKEN", target=username
    )
    return _json({"username": username, "revoked": True})


def revoke_sessions(req: HttpRequest) -> HttpResponse:
    """Invalidate every session token issued so far (stateless tokens: see
    security.refresh_session, which compares issue time with this marker)."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    username = _username(req)
    if not username:
        return _json({"error": "Invalid username"}, 400)
    from azure.core.exceptions import ResourceNotFoundError
    from azure.data.tables import UpdateMode

    table = _users_table()
    try:
        table.get_entity(partition_key="Operator", row_key=username)
    except ResourceNotFoundError:
        return _json({"error": "User not found"}, 404)
    marker = datetime.now(timezone.utc).isoformat()
    table.update_entity(
        entity={
            "PartitionKey": "Operator",
            "RowKey": username,
            "sessions_valid_after": marker,
        },
        mode=UpdateMode.MERGE,
    )
    audit.log_audit(
        user=_operator(session), action="BACKOFFICE_REVOKE_SESSIONS", target=username
    )
    return _json({"username": username, "sessions_valid_after": marker})


def secure_tokens(req: HttpRequest) -> HttpResponse:
    """Hash every API token still stored in clear; they keep working."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    from azure.data.tables import UpdateMode

    table = _users_table()
    count = 0
    try:
        for u in table.query_entities(query_filter="PartitionKey eq 'Operator'"):
            token = str(u.get("api_token") or "")
            if token and not token.startswith(security.API_TOKEN_HASH_PREFIX):
                table.update_entity(
                    entity={
                        "PartitionKey": "Operator",
                        "RowKey": u["RowKey"],
                        "api_token": security.hash_api_token(token),
                    },
                    mode=UpdateMode.MERGE,
                )
                count += 1
    except Exception:
        logging.exception("backoffice secure tokens failed")
        return _json({"error": "Failed while hashing tokens", "hashed": count}, 500)
    audit.log_audit(
        user=_operator(session),
        action="BACKOFFICE_HASH_TOKENS",
        target="*",
        details=f"{count} tokens",
    )
    return _json({"hashed": count})


# --------------------------------------------------------------------- retention


def _cutoff_partition(days: int) -> str:
    cutoff = datetime.now(timezone.utc).astimezone(ZoneInfo("Europe/Rome")) - timedelta(
        days=days
    )
    return cutoff.strftime("%Y%m%d")


def _retention_days(raw: Any) -> Optional[int]:
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return None
    return days if _MIN_RETENTION_DAYS <= days <= 3650 else None


def retention_preview(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    days = _retention_days(req.params.get("olderThanDays"))
    if days is None:
        return _json(
            {"error": f"olderThanDays must be between {_MIN_RETENTION_DAYS} and 3650"},
            400,
        )
    cutoff = _cutoff_partition(days)
    try:
        rows = storage.get_table_client(TABLE_NAME).query_entities(
            query_filter=f"PartitionKey lt '{cutoff}'", select=["PartitionKey"]
        )
        partitions: set[str] = set()
        count = 0
        for row in itertools.islice(rows, _COUNT_CAP + 1):
            count += 1
            partitions.add(str(row.get("PartitionKey")))
    except Exception:
        logging.exception("backoffice retention preview failed")
        return _json({"error": "Failed to count rows"}, 500)
    return _json(
        {
            "older_than_days": days,
            "cutoff_partition": cutoff,
            "rows": min(count, _COUNT_CAP),
            "capped": count > _COUNT_CAP,
            "days_affected": len(partitions),
            "oldest_partition": min(partitions) if partitions else None,
        }
    )


def retention_purge(req: HttpRequest) -> HttpResponse:
    """Delete one bounded batch of old log rows (and their blobs). Call again
    until `remaining` is false."""
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    body = _read_body(req)
    days = _retention_days(body.get("olderThanDays"))
    if days is None:
        return _json(
            {"error": f"olderThanDays must be between {_MIN_RETENTION_DAYS} and 3650"},
            400,
        )
    if body.get("confirm") != "PURGE":
        return _json({"error": "Type PURGE to confirm"}, 400)
    cutoff = _cutoff_partition(days)
    table = storage.get_table_client(TABLE_NAME)
    try:
        rows = list(
            itertools.islice(
                table.query_entities(
                    query_filter=f"PartitionKey lt '{cutoff}'",
                    select=["PartitionKey", "RowKey", "Log"],
                ),
                _PURGE_ROWS_PER_CALL + 1,
            )
        )
    except Exception:
        logging.exception("backoffice purge: read failed")
        return _json({"error": "Failed to read rows"}, 500)
    remaining = len(rows) > _PURGE_ROWS_PER_CALL
    rows = rows[:_PURGE_ROWS_PER_CALL]

    deleted = blobs = 0
    by_partition: dict[str, list[dict]] = {}
    for row in rows:
        by_partition.setdefault(str(row["PartitionKey"]), []).append(row)
    service = None
    for partition, group in by_partition.items():
        for i in range(0, len(group), 100):
            end = i + 100
            chunk = group[i:end]
            try:
                table.submit_transaction(
                    [
                        (
                            "delete",
                            {"PartitionKey": r["PartitionKey"], "RowKey": r["RowKey"]},
                        )
                        for r in chunk
                    ]
                )
                deleted += len(chunk)
            except Exception:
                logging.exception("backoffice purge: batch failed for %s", partition)
                continue
            for r in chunk:
                parsed = log_blobs.parse_blob_ref(r.get("Log"))
                if not parsed or parsed[0] != log_blobs.LOGS_BLOB_CONTAINER:
                    continue
                try:
                    service = service or storage.get_blob_service()
                    service.get_blob_client(
                        container=parsed[0], blob=parsed[1]
                    ).delete_blob()
                    blobs += 1
                except Exception:
                    logging.debug(
                        "backoffice purge: blob already gone or not deletable"
                    )
    audit.log_audit(
        user=_operator(session),
        action="BACKOFFICE_PURGE_LOGS",
        target=f"before {cutoff}",
        details=f"rows={deleted} blobs={blobs} older_than_days={days}",
    )
    return _json(
        {
            "deleted": deleted,
            "blobs_deleted": blobs,
            "remaining": remaining and deleted > 0,
        }
    )


# ------------------------------------------------------------------------ queues


def known_queue_names() -> list[str]:
    names = [NOTIFICATION_QUEUE_NAME, AI_ANALYSIS_QUEUE_NAME, _FALLBACK_QUEUE]
    for w in _safe_list(TABLE_WORKERS_SCHEMAS):
        queue = str(w.get("Queue") or "").strip()
        if queue and queue not in names:
            names.append(queue)
    return names


def _queue_target(req: HttpRequest) -> tuple[Optional[str], Optional[HttpResponse]]:
    name = str(req.route_params.get("name") or "").strip()
    if not _QUEUE_RE.match(name) or name not in known_queue_names():
        return None, _json({"error": "Unknown queue"}, 404)
    return name, None


def _peek_view(msg: Any) -> dict:
    """Only identifying fields: payloads carry Slack/JSM credentials."""
    view: dict[str, Any] = {
        "id": msg.id,
        "inserted_on": str(msg.inserted_on) if msg.inserted_on else None,
        "dequeue_count": msg.dequeue_count,
    }
    try:
        content = json.loads(msg.content)
    except Exception:
        view["note"] = "not a JSON message"
        return view
    if isinstance(content, dict):
        for key in _PEEK_FIELDS:
            if content.get(key) not in (None, ""):
                view[key] = str(content[key])[:200]
    return view


def peek_queue(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = _admin(req)
    if error_res:
        return error_res
    name, bad = _queue_target(req)
    if bad:
        return bad
    limit = _int_param(req, "limit", 5, 1, 10)
    try:
        messages = storage.get_queue_client(name).peek_messages(max_messages=limit)
        return _json({"queue": name, "messages": [_peek_view(m) for m in messages]})
    except Exception:
        logging.exception("backoffice peek failed")
        return _json({"error": "Failed to read the queue"}, 500)


def purge_queue(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    session, error_res = _admin(req)
    if error_res:
        return error_res
    name, bad = _queue_target(req)
    if bad:
        return bad
    if _read_body(req).get("confirm") != name:
        return _json({"error": "Type the queue name to confirm"}, 400)
    try:
        client = storage.get_queue_client(name)
        before = int(client.get_queue_properties().approximate_message_count or 0)
        client.clear_messages()
    except Exception:
        logging.exception("backoffice purge queue failed")
        return _json({"error": "Failed to purge the queue"}, 500)
    audit.log_audit(
        user=_operator(session),
        action="BACKOFFICE_PURGE_QUEUE",
        target=name,
        details=f"~{before} messages discarded",
    )
    return _json({"queue": name, "discarded": before})


for _path, _handler, _methods, _name in (
    ("/backoffice/doctor", doctor, ["GET", "OPTIONS"], "backoffice_doctor"),
    ("/backoffice/users", users_overview, ["GET", "OPTIONS"], "backoffice_users"),
    (
        "/backoffice/users/secure-tokens",
        secure_tokens,
        ["POST", "OPTIONS"],
        "backoffice_secure_tokens",
    ),
    (
        "/backoffice/users/{username}/revoke-token",
        revoke_token,
        ["POST", "OPTIONS"],
        "backoffice_revoke_token",
    ),
    (
        "/backoffice/users/{username}/revoke-sessions",
        revoke_sessions,
        ["POST", "OPTIONS"],
        "backoffice_revoke_sessions",
    ),
    (
        "/backoffice/retention",
        retention_preview,
        ["GET", "OPTIONS"],
        "backoffice_retention",
    ),
    (
        "/backoffice/retention/purge",
        retention_purge,
        ["POST", "OPTIONS"],
        "backoffice_retention_purge",
    ),
    (
        "/backoffice/queues/{name}/peek",
        peek_queue,
        ["GET", "OPTIONS"],
        "backoffice_queue_peek",
    ),
    (
        "/backoffice/queues/{name}/purge",
        purge_queue,
        ["POST", "OPTIONS"],
        "backoffice_queue_purge",
    ),
):
    router.add_api_route(_path, _route(_handler), methods=_methods, name=_name)
