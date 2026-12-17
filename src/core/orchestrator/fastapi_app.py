import concurrent.futures
import logging
import os
import threading
from contextlib import asynccontextmanager

from core.config import NOTIFICATION_QUEUE_NAME, TABLE_NAME
from core.http import Out
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from log_stream import stream_execution_logs, stream_executions
from routes import (
    approvals,
    audit_logs,
    auth,
    dev_testrun,
    logs,
    receiver,
    runbooks,
    schedules,
    schemas,
    settings,
    system,
    teams,
    trigger,
    users,
    workers,
)

from core import storage

API_PREFIX = os.getenv("API_PREFIX", "/api")
POLL_SECONDS = float(os.getenv("FASTAPI_QUEUE_POLL_SECONDS", "2"))
SCHEDULER_SECONDS = int(os.getenv("FASTAPI_SCHEDULER_SECONDS", "60"))
NOTIF_QUEUE_CONCURRENCY = max(
    1, int(os.getenv("FASTAPI_NOTIFICATION_CONCURRENCY", "4"))
)
NOTIF_QUEUE_BATCH_SIZE = max(1, int(os.getenv("FASTAPI_NOTIFICATION_BATCH_SIZE", "8")))
NOTIF_QUEUE_VISIBILITY_TIMEOUT = int(
    os.getenv("FASTAPI_NOTIFICATION_VISIBILITY_TIMEOUT", "300")
)

_STOP_EVENT = threading.Event()
_BACKGROUND_THREADS: list[threading.Thread] = []


_LOG_FORMAT = "| %(levelname)-8s | orchestrator | %(name)s | %(message)s"
_LOG_DATEFMT = "%Y-%m-%dT%H:%M:%S%z"
# Third-party SDKs are chatty at INFO (full HTTP request/response dumps);
# keep them quiet so application logs aren't drowned out.
_NOISY_LOGGERS = ("azure", "urllib3", "openai", "httpx", "httpcore")


def _configure_runtime_logging() -> None:
    """Configure structured, leveled logging for the orchestrator service.

    Without an explicit basicConfig() call the root logger defaults to
    WARNING with no handler attached, so every logging.info()/debug() call
    in the codebase is silently dropped and only errors/warnings show up.
    """
    level_name = os.getenv(
        "ORCHESTRATOR_LOG_LEVEL", os.getenv("LOG_LEVEL", "INFO")
    ).upper()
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


def _process_notification_message(msg) -> None:
    payload = msg.content or ""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", errors="replace")
    if payload:
        out = Out()
        receiver.Receiver(payload, out)
        storage.flush_table_output(TABLE_NAME, out)
    queue = storage.get_queue_client(NOTIFICATION_QUEUE_NAME)
    queue.delete_message(msg.id, msg.pop_receipt)


def _poll_notification_queue() -> None:
    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=NOTIF_QUEUE_CONCURRENCY,
        thread_name_prefix="orchestrator-notification",
    )
    in_flight: set[concurrent.futures.Future] = set()
    while not _STOP_EVENT.is_set():
        try:
            queue = storage.get_queue_client(NOTIFICATION_QUEUE_NAME)

            done = {f for f in in_flight if f.done()}
            in_flight -= done

            for f in done:
                try:
                    f.result()
                except Exception as exc:  # noqa: PERF203
                    logging.warning("Orchestrator queue message failed: %s", exc)

            available = max(0, NOTIF_QUEUE_CONCURRENCY - len(in_flight))
            if available <= 0:
                _STOP_EVENT.wait(0.2)
                continue

            messages = list(
                queue.receive_messages(
                    messages_per_page=min(NOTIF_QUEUE_BATCH_SIZE, available),
                    visibility_timeout=NOTIF_QUEUE_VISIBILITY_TIMEOUT,
                )
            )
            if not messages:
                _STOP_EVENT.wait(POLL_SECONDS)
                continue

            for msg in messages:
                in_flight.add(executor.submit(_process_notification_message, msg))
        except Exception as exc:
            logging.warning("Orchestrator queue poll failed: %s", exc)
            _STOP_EVENT.wait(max(POLL_SECONDS, 5.0))

    executor.shutdown(wait=False, cancel_futures=True)


def _run_scheduler_timers() -> None:
    def _wait_until_next_minute() -> None:
        """Sleep until the next minute boundary so now.second ≈ 0 on each call,
        matching the Azure cron format where the first field is seconds."""
        from datetime import datetime

        now = datetime.now()
        secs = 60 - now.second - now.microsecond / 1_000_000
        if secs < 1:
            secs += 60
        _STOP_EVENT.wait(secs)

    _wait_until_next_minute()

    while not _STOP_EVENT.is_set():
        try:
            schedules.scheduler_engine()
        except Exception:
            logging.exception("Scheduler engine failed")
        try:
            workers.worker_cleanup()
        except Exception:
            logging.exception("Worker cleanup failed")
        # Recalculate sleep to next minute boundary after each run,
        # so drift from execution time never accumulates.
        _wait_until_next_minute()


_LEADER_LOCK_FILE = None


def _acquire_background_leadership() -> bool:
    """With several uvicorn workers only one must run the scheduler and queue
    poller, or schedules fire N times. The flock is released on process exit."""
    global _LEADER_LOCK_FILE
    try:
        import fcntl

        lock = open(
            os.getenv("CLOUDO_LEADER_LOCK", "/tmp/cloudo-orchestrator.lock"), "w"
        )
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:  # no fcntl (Windows): single process only
        return True
    except OSError:
        return False
    _LEADER_LOCK_FILE = lock  # keep the fd open for the process lifetime
    return True


def _start_background_workers() -> None:
    _STOP_EVENT.clear()
    for target, name in (
        (_poll_notification_queue, "orchestrator-queue-poller"),
        (_run_scheduler_timers, "orchestrator-scheduler"),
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
\033[1;36m
   ______  __                   ______      ___
 .' ___  |[  |                 |_   _ `.  .'   `.
/ .'   \_| | |  .--.   __   _    | | `. \/  .-.  \
| |        | |/ .'`\ \[  | | |   | |  | || |   | |
\ `.___.'\ | || \__. | | \_/ |, _| |_.' /\  `-'  /
 `.____ .'[___]'.__.'  '.__.'_/|______.'  `.___.'
\033[0m
  service  : ORCHESTRATOR
  role     : Event-driven orchestration engine
  port     : 80
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    _configure_runtime_logging()
    print(BANNER.replace("\\033", "\033"))
    leader = _acquire_background_leadership()
    if leader:
        _start_background_workers()
    try:
        yield
    finally:
        if leader:
            _stop_background_workers()


app = FastAPI(
    title="CloudDO Orchestrator", version="fastapi-migration", lifespan=lifespan
)


@app.get("/admin/warmup")
def _admin_warmup() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/admin/host/status")
def _admin_host_status() -> JSONResponse:
    return JSONResponse({"state": "Running"})


app.add_api_websocket_route(
    f"{API_PREFIX}/ws/logs/{{partitionKey}}/{{execId}}",
    stream_execution_logs,
    name="stream_execution_logs",
)
app.add_api_websocket_route(
    f"{API_PREFIX}/ws/executions/{{partitionKey}}",
    stream_executions,
    name="stream_executions",
)

for _module in (
    auth,
    teams,
    users,
    settings,
    audit_logs,
    trigger,
    approvals,
    receiver,
    dev_testrun,
    system,
    logs,
    workers,
    schedules,
    schemas,
    runbooks,
):
    app.include_router(_module.router, prefix=API_PREFIX)
