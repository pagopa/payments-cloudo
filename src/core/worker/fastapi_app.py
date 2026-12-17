import concurrent.futures
import logging
import os
import threading
import time
from contextlib import asynccontextmanager

from core.config import QUEUE_NAME
from core.storage import get_queue_client
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from routes import processes, runbooks, system

from core import registry, run_store

API_PREFIX = os.getenv("API_PREFIX", "/api")
POLL_SECONDS = float(os.getenv("FASTAPI_QUEUE_POLL_SECONDS", "2"))
HEARTBEAT_SECONDS = int(os.getenv("FASTAPI_HEARTBEAT_SECONDS", "60"))
QUEUE_CONCURRENCY = max(1, int(os.getenv("FASTAPI_QUEUE_CONCURRENCY", "4")))
QUEUE_VISIBILITY_TIMEOUT = int(os.getenv("FASTAPI_QUEUE_VISIBILITY_TIMEOUT", "3600"))
QUEUE_BATCH_SIZE = max(1, int(os.getenv("FASTAPI_QUEUE_BATCH_SIZE", "8")))

# Renew the message lease well before it expires, otherwise long-running
# runbooks become visible again and get picked up a second time.
QUEUE_VISIBILITY_RENEW_SECONDS = max(
    1,
    int(
        os.getenv(
            "FASTAPI_QUEUE_VISIBILITY_RENEW_SECONDS",
            str(max(1, QUEUE_VISIBILITY_TIMEOUT // 2)),
        )
    ),
)

_STOP_EVENT = threading.Event()
_BACKGROUND_THREADS: list[threading.Thread] = []


_LOG_FORMAT = "| %(levelname)-8s | worker       | %(name)s | %(message)s"
_LOG_DATEFMT = "%Y-%m-%dT%H:%M:%S%z"
# Third-party SDKs are chatty at INFO (full HTTP request/response dumps);
# keep them quiet so application logs aren't drowned out.
_NOISY_LOGGERS = ("azure", "urllib3", "openai", "httpx", "httpcore")


def _configure_runtime_logging() -> None:
    """Configure structured, leveled logging for the worker service."""
    level_name = os.getenv("WORKER_LOG_LEVEL", os.getenv("LOG_LEVEL", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format=_LOG_FORMAT,
        datefmt=_LOG_DATEFMT,
        force=True,
    )

    for noisy_logger in _NOISY_LOGGERS:
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    # Disable per-request access logs (GET/POST lines) to reduce noise.
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.disabled = True


def _process_queue_message(msg) -> None:
    queue = get_queue_client(QUEUE_NAME)
    lease = {"pop_receipt": msg.pop_receipt}
    done = threading.Event()

    def _keep_invisible() -> None:
        while not done.wait(QUEUE_VISIBILITY_RENEW_SECONDS):
            try:
                updated = queue.update_message(
                    msg.id,
                    lease["pop_receipt"],
                    visibility_timeout=QUEUE_VISIBILITY_TIMEOUT,
                )
                lease["pop_receipt"] = updated.pop_receipt
            except Exception as exc:
                logging.warning(
                    "Worker queue message %s lease renewal failed: %s", msg.id, exc
                )

    renewer = threading.Thread(
        target=_keep_invisible, name=f"worker-lease-{msg.id}", daemon=True
    )
    renewer.start()
    try:
        payload = msg.content or ""
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8", errors="replace")
        if payload:
            runbooks.process_runbook(payload)
    finally:
        done.set()
        renewer.join()
    queue.delete_message(msg.id, lease["pop_receipt"])


def _poll_runbook_queue() -> None:
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=QUEUE_CONCURRENCY, thread_name_prefix="worker-runbook"
    )
    in_flight: set[concurrent.futures.Future] = set()
    while not _STOP_EVENT.is_set():
        try:
            queue = get_queue_client(QUEUE_NAME)

            done = {f for f in in_flight if f.done()}
            in_flight -= done

            for f in done:
                try:
                    f.result()
                except Exception as exc:  # noqa: PERF203
                    logging.warning("Worker queue message failed: %s", exc)

            available = max(0, QUEUE_CONCURRENCY - len(in_flight))
            if available <= 0:
                _STOP_EVENT.wait(0.5)
                continue

            messages = list(
                queue.receive_messages(
                    messages_per_page=min(QUEUE_BATCH_SIZE, available),
                    visibility_timeout=QUEUE_VISIBILITY_TIMEOUT,
                )
            )
            if not messages:
                _STOP_EVENT.wait(POLL_SECONDS)
                continue

            for msg in messages:
                in_flight.add(executor.submit(_process_queue_message, msg))
        except Exception as exc:
            logging.warning("Worker queue poll failed: %s", exc)
            _STOP_EVENT.wait(max(POLL_SECONDS, 5.0))

    executor.shutdown(wait=False, cancel_futures=True)


def _run_heartbeat_timer() -> None:
    while not _STOP_EVENT.is_set():
        try:
            system.heartbeat_trigger()
        except Exception as exc:
            logging.warning("Worker heartbeat trigger failed: %s", exc)
        _STOP_EVENT.wait(HEARTBEAT_SECONDS)


RUN_HEARTBEAT_SECONDS = max(
    1.0, float(os.getenv("FASTAPI_RUN_HEARTBEAT_SECONDS", "15"))
)
STOP_POLL_SECONDS = max(0.5, float(os.getenv("FASTAPI_STOP_POLL_SECONDS", "2")))


def _run_store_loop() -> None:
    """Keep this process's runs alive in the shared store and honor stop requests."""
    last_beat = 0.0
    while not _STOP_EVENT.is_set():
        try:
            for exec_id in run_store.pending_stops():
                logging.info("[%s] stop requested via shared store", exec_id)
                processes.terminate_local(exec_id)

            now = time.monotonic()
            if now - last_beat >= RUN_HEARTBEAT_SECONDS:
                with registry.ACTIVE_LOCK:
                    mine = list(registry.ACTIVE_RUNS)
                run_store.touch(mine)
                run_store.cleanup_stale()
                last_beat = now
        except Exception as exc:
            logging.warning("Worker run store loop failed: %s", exc)
        _STOP_EVENT.wait(STOP_POLL_SECONDS)


def _start_background_workers() -> None:
    _STOP_EVENT.clear()
    for target, name in (
        (_poll_runbook_queue, "worker-queue-poller"),
        (_run_heartbeat_timer, "worker-heartbeat"),
        (_run_store_loop, "worker-run-store"),
    ):
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        _BACKGROUND_THREADS.append(thread)


def _stop_background_workers() -> None:
    _STOP_EVENT.set()
    for thread in _BACKGROUND_THREADS:
        thread.join(timeout=1.0)
    _BACKGROUND_THREADS.clear()


BANNER = r"""
\033[1;33m
   ______  __                   ______      ___
 .' ___  |[  |                 |_   _ `.  .'   `.
/ .'   \_| | |  .--.   __   _    | | `. \/  .-.  \
| |        | |/ .'`\ \[  | | |   | |  | || |   | |
\ `.___.'\ | || \__. | | \_/ |, _| |_.' /\  `-'  /
 `.____ .'[___]'.__.'  '.__.'_/|______.'  `.___.'
\033[0m
  service  : WORKER
  role     : Runbook queue processor
  port     : 80
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    _configure_runtime_logging()
    print(BANNER.replace("\\033", "\033"))
    _start_background_workers()
    try:
        yield
    finally:
        _stop_background_workers()


app = FastAPI(title="CloudDO Worker", version="fastapi-migration", lifespan=lifespan)


@app.get("/admin/warmup")
def _admin_warmup() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/admin/host/status")
def _admin_host_status() -> JSONResponse:
    return JSONResponse({"state": "Running"})


app.include_router(system.router, prefix=API_PREFIX)
app.include_router(processes.router, prefix=API_PREFIX)
