"""Read-only maintenance mode status, used by the UI banner (any signed-in role)."""

import json

from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from utils import create_cors_response

from core import maintenance, security

router = APIRouter()


def maintenance_status(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()
    _, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res
    return HttpResponse(
        json.dumps(maintenance.get_state(), ensure_ascii=False),
        status_code=200,
        mimetype="application/json",
        headers={"Access-Control-Allow-Origin": "*"},
    )


@router.api_route("/maintenance", methods=["GET", "OPTIONS"], name="maintenance_status")
async def maintenance_status_route(request: Request):
    req = await from_starlette(request)
    return await run_in_threadpool(lambda: to_starlette(maintenance_status(req)))
