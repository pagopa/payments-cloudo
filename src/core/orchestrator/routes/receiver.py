"""Execution status receiver (notification queue trigger + HTTP fast path)."""

import base64
import hmac
import json
import logging
import os

from core.config import TABLE_NAME
from core.http import HttpRequest, HttpResponse, Out, from_starlette, to_starlette
from fastapi import APIRouter, Request
from services import status_update
from starlette.concurrency import run_in_threadpool

from core import storage

router = APIRouter()


def _decode_queue_message_text(raw: str) -> dict:
    """Parse a queue message body as JSON.

    Messages are sent base64-encoded (matching the TextBase64EncodePolicy used
    by senders); the Storage Queue SDK's decode policy already turns that back
    into plain text before it reaches us, so this is normally just json.loads.
    Fall back to decoding it manually in case that decode is ever bypassed.
    """
    text = raw or ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        try:
            decoded = base64.b64decode(text).decode("utf-8")
        except Exception:
            raise
        return json.loads(decoded)


def Receiver(raw_payload: str, log_table: Out) -> None:
    """Queue consumer for receiving execution status from workers."""
    try:
        body = _decode_queue_message_text(raw_payload)
        status_update.process(body, log_table)
    except Exception as e:
        logging.error(f"[Receiver] Failed to process queue message: {e}")


def _authorized(req: HttpRequest) -> bool:
    """Workers authenticate with the shared CLOUDO_SECRET_KEY (x-cloudo-key)."""
    expected = os.environ.get("CLOUDO_SECRET_KEY") or ""
    provided = req.headers.get("x-cloudo-key") or ""
    return bool(expected) and hmac.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    )


def ReceiverHttp(req: HttpRequest, log_table: Out) -> HttpResponse:
    """HTTP endpoint for direct status calls from workers (faster than queue)."""
    if not _authorized(req):
        return HttpResponse(
            json.dumps({"error": "Unauthorized"}, ensure_ascii=False),
            status_code=401,
            mimetype="application/json",
        )
    try:
        body = req.get_json()
        if not isinstance(body, dict):
            return HttpResponse(
                json.dumps(
                    {"error": "Invalid JSON: expected object"}, ensure_ascii=False
                ),
                status_code=400,
                mimetype="application/json",
            )
        status_update.process(body, log_table)
        return HttpResponse(
            json.dumps({"status": "ok", "message": "Status received"}),
            status_code=200,
            mimetype="application/json",
        )
    except ValueError as e:
        return HttpResponse(
            json.dumps({"error": f"Invalid JSON: {e}"}, ensure_ascii=False),
            status_code=400,
            mimetype="application/json",
        )
    except Exception as e:
        logging.error(f"[ReceiverHttp] Error processing request: {e}")
        return HttpResponse(
            json.dumps(
                {"error": f"Internal error: {type(e).__name__}"}, ensure_ascii=False
            ),
            status_code=500,
            mimetype="application/json",
        )


@router.post("/receiver", name="ReceiverHttp")
async def receiver_http_route(request: Request):
    req = await from_starlette(request)

    def _work():
        out = Out()
        response = to_starlette(ReceiverHttp(req, out))
        storage.flush_table_output(TABLE_NAME, out)
        return response

    return await run_in_threadpool(_work)
