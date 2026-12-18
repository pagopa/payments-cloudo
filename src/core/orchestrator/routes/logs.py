"""Execution log and AI analysis query endpoints."""

import json
import logging
from datetime import datetime
from typing import Any

from core.config import DEFAULT_TEAM, STORAGE_CONNECTION, TABLE_AI_ANALYSIS, TABLE_NAME
from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from core.response_cache import ResponseCache
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from utils import create_cors_response

from core import executions, log_blobs, security, storage, team_access

router = APIRouter()


# Columns needed to filter, group and sort; everything else is fetched only for
# the rows that survive the limit.
_SLIM_COLUMNS = ["PartitionKey", "RowKey", "ExecId", "Status", "RequestedAt", "team"]
_FULL_FETCH_CHUNK = 20


def _fetch_full_rows(table_client, partition_key: str, rows: list[dict], columns):
    """Replace slim rows with their full entities, keeping order."""

    def esc(value: str) -> str:
        return str(value or "").replace("'", "''")

    keys = [str(r.get("RowKey") or "") for r in rows]
    full: dict[str, dict] = {}
    for i in range(0, len(keys), _FULL_FETCH_CHUNK):
        end = i + _FULL_FETCH_CHUNK
        chunk = keys[i:end]
        row_filter = " or ".join(f"RowKey eq '{esc(k)}'" for k in chunk)
        for e in table_client.query_entities(
            query_filter=f"PartitionKey eq '{esc(partition_key)}' and ({row_filter})",
            select=columns,
        ):
            full[str(e.get("RowKey") or "")] = dict(e)
    return [full.get(k, r) for k, r in zip(keys, rows)]


# One scan serves a burst of identical dashboard polls (see core.response_cache).
_cache = ResponseCache("LOGS_QUERY_CACHE_SECONDS")


def cached_logs_query(req: HttpRequest) -> HttpResponse:
    return _cache.get_or_compute(req, logs_query)


def get_log(req: HttpRequest, log_entity: str) -> HttpResponse:
    """
    Returns the entity from the RunbookLogs table identified by PartitionKey and RowKey.
    Uso: GET /api/logs/{partitionKey}/{execId}
    """
    if req.method == "OPTIONS":
        return create_cors_response()

    # Security: check session token
    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res

    # If the entity does not exist, the binding returns None/empty.
    if not log_entity:
        return HttpResponse(
            json.dumps({"error": "Entity not found"}, ensure_ascii=False),
            status_code=404,
            mimetype="application/json",
        )

    try:
        parsed = json.loads(log_entity)
        if isinstance(parsed, list):
            parsed = parsed[0] if parsed else None
        if isinstance(parsed, dict):
            if not team_access.can_view_all_teams(
                req, session
            ) and team_access.entity_team(parsed) not in {
                DEFAULT_TEAM,
                team_access.session_team(session),
            }:
                return HttpResponse(
                    json.dumps({"error": "Execution belongs to another team"}),
                    status_code=403,
                    mimetype="application/json",
                )
            parsed = log_blobs.hydrate_log_field(parsed)
            log_entity = json.dumps(parsed, ensure_ascii=False)
    except Exception as e:
        logging.error(f"Failed to hydrate get_log entity: {e}")

    # log_entity is a JSON string of the complete entity
    return HttpResponse(
        log_entity,
        status_code=200,
        mimetype="application/json",
    )


def get_ai_analysis(req: HttpRequest) -> HttpResponse:
    """Returns the AI Agent's triage result for a given exec_id, if any."""
    if req.method == "OPTIONS":
        return create_cors_response()

    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res

    exec_id = req.route_params.get("execId")
    if not exec_id:
        return HttpResponse(
            json.dumps({"error": "Missing execId"}, ensure_ascii=False),
            status_code=400,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    try:
        from azure.core.exceptions import ResourceNotFoundError

        table_client = storage.get_table_client(
            TABLE_AI_ANALYSIS, conn_env=STORAGE_CONNECTION
        )
        try:
            entity = table_client.get_entity(
                partition_key="AiAnalysis", row_key=str(exec_id)
            )
        except ResourceNotFoundError:
            payload = {
                "status": "not_found",
                "analysis": None,
                "error": None,
                "updated_at": None,
            }
            return HttpResponse(
                json.dumps(payload, ensure_ascii=False),
                status_code=200,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        analysis_raw = entity.get("analysis")
        if not team_access.filter_entities_by_team([dict(entity)], req, session):
            return HttpResponse(
                json.dumps({"error": "Analysis belongs to another team"}),
                status_code=403,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        try:
            analysis = json.loads(analysis_raw) if analysis_raw else None
        except (TypeError, ValueError):
            analysis = None
        payload = {
            "status": entity.get("status") or "processing",
            "analysis": analysis,
            "error": entity.get("error"),
            "updated_at": entity.get("updated_at"),
        }
    except Exception as e:
        logging.error(f"[{exec_id}] Error fetching AI analysis: {e}")
        return HttpResponse(
            json.dumps({"error": "Failed to fetch AI analysis"}, ensure_ascii=False),
            status_code=502,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    return HttpResponse(
        json.dumps(payload, ensure_ascii=False),
        status_code=200,
        mimetype="application/json",
        headers={"Access-Control-Allow-Origin": "*"},
    )


def logs_query(req: HttpRequest) -> HttpResponse:
    """
    Query dei log via Table Input Binding:
    - partitionKey (required) -> used for the binding
    - execId, status -> filtered by memory
    - q (contains on some filed), from/to (range on RequestedAt), order, limit -> in memory
    """
    if req.method == "OPTIONS":
        return create_cors_response()

    # Security: check session token
    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res

    try:

        def _odata_escape(value: str) -> str:
            return str(value or "").replace("'", "''")

        parse_dt_local = executions.parse_dt_local

        partition_key = (req.params.get("partitionKey") or "").strip()
        if not partition_key:
            return HttpResponse(
                json.dumps({"error": "partitionKey required"}, ensure_ascii=False),
                status_code=400,
                mimetype="application/json",
            )

        exec_id = (req.params.get("execId") or "").strip()
        status_param = (
            (req.params.get("status") or req.params.get("statuses") or "")
            .strip()
            .lower()
        )
        statuses = {s.strip() for s in status_param.split(",") if s.strip()}
        latest_only_raw = (
            req.params.get("latestOnly") or req.params.get("latest_only") or "true"
        )
        latest_only = str(latest_only_raw).strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        q = (req.params.get("q") or "").strip()
        from_dt = (req.params.get("from") or "").strip()
        to_dt = (req.params.get("to") or "").strip()
        include_log_content_raw = (
            req.params.get("includeLogContent")
            or req.params.get("include_log_content")
            or req.params.get("includeLogs")
            or req.params.get("include_logs")
            or "true"
        )
        include_log_content = str(include_log_content_raw).strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )

        try:
            limit = min(max(int(req.params.get("limit") or 200), 1), 5000)
        except Exception:
            limit = 200
        order = (req.params.get("order") or "desc").strip().lower()

        table_client = storage.get_table_client(TABLE_NAME)

        filter_parts = [f"PartitionKey eq '{_odata_escape(partition_key)}'"]
        if exec_id:
            filter_parts.append(f"ExecId eq '{_odata_escape(exec_id)}'")
        if (not latest_only) and statuses:
            if len(statuses) == 1:
                filter_parts.append(
                    f"Status eq '{_odata_escape(next(iter(statuses)))}'"
                )
            else:
                status_filter = " or ".join(
                    f"Status eq '{_odata_escape(s)}'" for s in sorted(statuses)
                )
                filter_parts.append(f"({status_filter})")

        f_dt = parse_dt_local(from_dt)
        t_dt = parse_dt_local(to_dt)
        if f_dt:
            filter_parts.append(f"RequestedAt ge '{_odata_escape(f_dt.isoformat())}'")
        if t_dt:
            filter_parts.append(f"RequestedAt le '{_odata_escape(t_dt.isoformat())}'")

        filter_query = " and ".join(filter_parts)
        selected_columns = [
            "PartitionKey",
            "RowKey",
            "ExecId",
            "Status",
            "RequestedAt",
            "ApprovalRequired",
            "ApprovalExpiresAt",
            "Name",
            "Id",
            "Runbook",
            "Run_Args",
            "Worker",
            "Group",
            "OnCall",
            "Initiator",
            "Severity",
            "MonitorCondition",
            "ResourceInfo",
            "team",
            "Notifications",
            "AzureLoginStatus",
            "AksLoginStatus",
        ]
        if include_log_content or q:
            selected_columns.append("Log")

        # Without free-text search, filtering needs only a few small columns:
        # read those for the whole partition and load full rows for the page.
        two_phase = not q
        query_columns = _SLIM_COLUMNS if two_phase else selected_columns

        try:
            entities = table_client.query_entities(
                query_filter=filter_query, select=query_columns
            )
            data = list(entities)
            data = team_access.filter_entities_by_team(data, req, session)
        except Exception as e:
            logging.error(f"Table query failed: {e}")
            return HttpResponse(
                json.dumps(
                    {"error": "Failed to fetch data from storage"}, ensure_ascii=False
                ),
                status_code=500,
                mimetype="application/json",
            )

        def contains_any(e: dict, s: str) -> bool:
            s = s.lower()
            for k in (
                "Name",
                "Id",
                "Url",
                "Runbook",
                "Log",
                "Run_Args",
                "Initiator",
            ):
                v = e.get(k)
                if v is None:
                    continue
                if isinstance(v, (dict, list)):
                    v = json.dumps(v, ensure_ascii=False)
                if s in str(v).lower():
                    return True
            return False

        # Memory filters
        filtered: list[dict[str, Any]] = []
        for e in data:
            ok = True
            if exec_id and str(e.get("ExecId") or "").strip() != exec_id:
                ok = False
            # When latest_only is enabled we apply status filter after collapse,
            # so it matches the final state of each execution.
            if (
                ok
                and (not latest_only)
                and statuses
                and str(e.get("Status") or "").strip().lower() not in statuses
            ):
                ok = False
            if ok and q and not contains_any(e, q):
                ok = False
            if ok and (f_dt or t_dt):
                rd = parse_dt_local(str(e.get("RequestedAt") or ""))
                if not rd:
                    ok = False
                else:
                    if f_dt and rd < f_dt:
                        ok = False
                    if t_dt and rd > t_dt:
                        ok = False
            if ok:
                filtered.append(e)

        # Keep one entity per ExecId based on status priority and recency.
        if latest_only:
            grouped: dict[str, list[dict[str, Any]]] = {}
            for e in filtered:
                e_exec_id = str(e.get("ExecId") or "").strip()
                if e_exec_id:
                    grouped.setdefault(e_exec_id, []).append(e)

            filtered = [executions.latest_log_entity(rows) for rows in grouped.values()]

            if statuses:
                filtered = [
                    e
                    for e in filtered
                    if str(e.get("Status") or "").strip().lower() in statuses
                ]

        # Order by RequestedAt
        def key_dt(e: dict):
            d = parse_dt_local(str(e.get("RequestedAt") or "")) or datetime.min
            return d

        reverse = order != "asc"
        filtered.sort(key=key_dt, reverse=reverse)

        # Apply limits
        if len(filtered) > limit:
            filtered = filtered[:limit]

        if two_phase and filtered:
            try:
                filtered = _fetch_full_rows(
                    table_client, partition_key, filtered, selected_columns
                )
            except Exception as e:
                logging.error(f"Failed to load full log rows: {e}")
                return HttpResponse(
                    json.dumps(
                        {"error": "Failed to fetch data from storage"},
                        ensure_ascii=False,
                    ),
                    status_code=500,
                    mimetype="application/json",
                )

        hydrated_items = []
        for item in filtered:
            if not include_log_content:
                hydrated_items.append(item)
                continue
            try:
                hydrated_items.append(log_blobs.hydrate_log_field(item))
            except Exception as e:
                logging.error(f"Failed to hydrate log item {item.get('RowKey')}: {e}")
                hydrated_items.append(item)

        body = json.dumps({"items": hydrated_items}, ensure_ascii=False)
        return HttpResponse(
            body,
            status_code=200,
            mimetype="application/json",
            headers={
                "Access-Control-Allow-Origin": "*",
            },
        )

    except Exception as e:
        logging.exception("logs_query (binding) failed")
        return HttpResponse(
            json.dumps({"error": str(e)}, ensure_ascii=False),
            status_code=500,
            mimetype="application/json",
        )


@router.api_route(
    "/logs/{partitionKey}/{execId}", methods=["GET", "POST"], name="get_log"
)
async def get_log_route(request: Request, partitionKey: str, execId: str):
    req = await from_starlette(request)

    def _work():
        log_entity = storage.query_table_rows(
            "RunbookLogs",
            partition_key=partitionKey,
            query_filter=f"ExecId eq '{storage.odata_quote(execId)}'",
        )
        return to_starlette(get_log(req, log_entity))

    return await run_in_threadpool(_work)


@router.api_route(
    "/ai-analysis/{execId}", methods=["GET", "POST"], name="get_ai_analysis"
)
async def get_ai_analysis_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(get_ai_analysis(req))

    return await run_in_threadpool(_work)


@router.api_route("/logs/query", methods=["GET", "OPTIONS"], name="logs_query")
async def logs_query_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(cached_logs_query(req))

    return await run_in_threadpool(_work)
