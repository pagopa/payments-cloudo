"""Health check endpoint and the worker registration heartbeat timer."""

import json
import logging
import os

import requests
from core.config import QUEUE_NAME, WORKER_TEAM
from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from fastapi import APIRouter, Request
from utils import _utc_now_iso

router = APIRouter()


def heartbeat(req: HttpRequest) -> HttpResponse:
    now_utc = _utc_now_iso()
    body = json.dumps(
        {
            "status": "ok",
            "time": now_utc,
            "service": "RunbookTest",
        },
        ensure_ascii=False,
    )
    return HttpResponse(body, status_code=200, mimetype="application/json")


def heartbeat_trigger() -> None:
    url = os.getenv("ORCHESTRATOR_URL", "http://orchestrator/api/workers/register")
    key = os.getenv("CLOUDO_SECRET_KEY")

    payload = {
        "capability": os.getenv("WORKER_CAPABILITY", "local"),
        "worker_id": os.getenv("WEBSITE_SITE_NAME", "azure-func-worker"),
        "queue": QUEUE_NAME,
        "region": os.getenv("REGION_NAME", "azure-cloud"),
        "team": WORKER_TEAM,
    }

    try:
        r = requests.post(url, json=payload, headers={"x-cloudo-key": key}, timeout=10)
        logging.debug(f"request {r.status_code}")
        logging.debug("Heartbeat sent successfully")
    except Exception as e:
        logging.error(f"Failed to send heartbeat: {e}")


@router.api_route("/healthz", methods=["GET", "POST"], name="heartbeat")
async def heartbeat_route(request: Request):
    req = await from_starlette(request)
    return to_starlette(heartbeat(req))
