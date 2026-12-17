"""Service endpoints: feature flags and health check."""

import json
import os

from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

router = APIRouter()


def features(req: HttpRequest) -> HttpResponse:
    """Expose feature flags to frontend"""

    feature_dev_enabled = os.getenv("FEATURE_DEV", "false").lower() == "true"

    body = json.dumps(
        {
            "FEATURE_DEV": feature_dev_enabled,
        },
        ensure_ascii=False,
    )
    return HttpResponse(body, status_code=200, mimetype="application/json")


def heartbeat(req: HttpRequest) -> HttpResponse:
    import utils

    now_utc = utils.utc_now_iso()
    body = json.dumps(
        {
            "status": "ok",
            "time": now_utc,
            "service": "Trigger",
        },
        ensure_ascii=False,
    )
    return HttpResponse(
        body,
        status_code=200,
        mimetype="application/json",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@router.api_route("/features", methods=["GET", "POST"], name="features")
async def features_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(features(req))

    return await run_in_threadpool(_work)


@router.api_route("/healthz", methods=["GET", "POST"], name="heartbeat")
async def heartbeat_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(heartbeat(req))

    return await run_in_threadpool(_work)
