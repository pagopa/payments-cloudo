"""Running process inspection and stop endpoints."""

import json
import logging
from typing import Optional

from core.config import NOTIFICATION_QUEUE_NAME, WORKER_TEAM
from core.http import HttpRequest, HttpResponse, Out, from_starlette, to_starlette
from core.storage import flush_queue_output
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from utils import _utc_now_iso

from core import registry, reporting, run_store, security

router = APIRouter()


def list_processes(req: HttpRequest) -> HttpResponse:
    """
    Lists the "in progress" runs of the RunbookTest endpoint (jobs not yet completed).
    Parameters:
    - q: text filter on exec_id, id, name, runbook (optional)

    Example:
    - GET /api/processes — returns the running runs of this worker site (all processes/instances)
    - GET /api/processes?q=python — Filter by text on exec_id, id, name, runbook

    """
    if not security.is_authorized_request(req):
        return HttpResponse(
            json.dumps({"error": "Unauthorized"}, ensure_ascii=False),
            status_code=401,
            mimetype="application/json",
        )

    q = (req.params.get("q") or "").lower().strip()
    with registry.ACTIVE_LOCK:
        local = dict(registry.ACTIVE_RUNS)
    # Local entries win: they carry the live status of this process's runs.
    items = list(local.values()) + [
        r for r in run_store.list_active() if r.get("exec_id") not in local
    ]

    if q:

        def match(item: dict) -> bool:
            return any(
                (str(item.get(k) or "").lower().find(q) != -1)
                for k in ("exec_id", "id", "name", "runbook")
            )

        items = [i for i in items if match(i)]

    # Order by startedAt desc
    items.sort(key=lambda x: x.get("startedAt") or "", reverse=True)

    body = json.dumps(
        {
            "status": "ok",
            "time": _utc_now_iso(),
            "count": len(items),
            "runs": items,
        },
        ensure_ascii=False,
    )
    return HttpResponse(
        body,
        status_code=200,
        mimetype="application/json",
        headers={
            **{"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        },
    )


def terminate_local(
    exec_id: str, cloudo_notification_q: Optional[Out] = None
) -> Optional[tuple[str, int]]:
    """Stop a run owned by this process. None if this process doesn't own it."""
    with registry.ACTIVE_LOCK:
        proc = registry.PROCESS_BY_EXEC.get(exec_id)
        run_info = registry.ACTIVE_RUNS.get(exec_id)

    if not proc:
        return None

    try:
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception as e:
                logging.error(f"[{exec_id}] terminate error: {e}")
            try:
                proc.wait(timeout=10)
            except Exception:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except Exception as e:
                        logging.error(f"[{exec_id}] kill error: {e}")
        status = "stopped"
        code = 200
    except Exception as e:
        status = f"error: {type(e).__name__}: {e}"
        code = 500

    try:
        if run_info:
            run_info["status"] = "stopped"
            payload = {
                "runbook": run_info.get("runbook"),
                "run_args": run_info.get("run_args"),
                "id": run_info.get("id"),
                "name": run_info.get("name"),
                "exec_id": run_info.get("exec_id"),
                "worker": run_info.get("worker"),
                "group": run_info.get("group"),
                "initiator": run_info.get("initiator"),
                "oncall": None,
                "monitor_condition": None,
                "severity": None,
                "requestedAt": run_info.get("requestedAt"),
                "team": run_info.get("team") or WORKER_TEAM,
            }
            reporting.dispatch_status(
                payload,
                status="stopped",
                log_message=f"Execution {exec_id} stopped by request",
                queue_out=cloudo_notification_q,
            )
    except Exception:
        logging.warning("[%s] Unable to send status stop", exec_id)

    return status, code


def stop_process(req: HttpRequest, cloudo_notification_q: Out) -> HttpResponse:
    """
    Stop a job by exec_id.
    example: POST /api/processes/stop?exec_id=123
    """

    if not security.is_authorized_request(req):
        return HttpResponse(
            json.dumps({"error": "Unauthorized"}, ensure_ascii=False),
            status_code=401,
            mimetype="application/json",
        )

    exec_id = (req.params.get("exec_id") or req.headers.get("ExecId") or "").strip()
    if not exec_id:
        return HttpResponse(
            json.dumps({"error": "exec_id missing"}, ensure_ascii=False),
            status_code=400,
            mimetype="application/json",
        )

    result = terminate_local(exec_id, cloudo_notification_q)
    if result is None:
        # Not ours: ask the owning process (maybe on another instance) to stop it.
        if run_store.request_stop(exec_id) is None:
            return HttpResponse(
                json.dumps(
                    {"status": "not_found", "exec_id": exec_id}, ensure_ascii=False
                ),
                status_code=404,
                mimetype="application/json",
            )
        return HttpResponse(
            json.dumps({"status": "stop_requested", "exec_id": exec_id}),
            status_code=202,
            mimetype="application/json",
        )
    status, code = result
    return HttpResponse(
        json.dumps({"status": status, "exec_id": exec_id}, ensure_ascii=False),
        status_code=code,
        mimetype="application/json",
    )


@router.get("/processes", name="list_processes")
async def list_processes_route(request: Request):
    req = await from_starlette(request)
    return await run_in_threadpool(lambda: to_starlette(list_processes(req)))


@router.delete("/processes/stop", name="stop_process")
async def stop_process_route(request: Request):
    req = await from_starlette(request)

    def _work():
        out = Out()
        response = to_starlette(stop_process(req, out))
        flush_queue_output(NOTIFICATION_QUEUE_NAME, out)
        return response

    return await run_in_threadpool(_work)
