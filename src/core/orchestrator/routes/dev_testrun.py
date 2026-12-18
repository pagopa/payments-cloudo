"""Development-only endpoint to test-run a runbook without a schema."""

import json
import logging
import os
import re
import uuid

from core.config import TABLE_NAME, TABLE_WORKERS_SCHEMAS
from core.http import HttpRequest, HttpResponse, Out, from_starlette, to_starlette
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from core import audit, executions, security, storage

router = APIRouter()

MAX_LABEL_LENGTH = 40


def _slugify(value: object) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return slug[:MAX_LABEL_LENGTH].strip("-")


def _dev_test_name(label: object, script_type: object, exec_id: str) -> str:
    """Readable and unique run name"""
    slug = _slugify(label) or _slugify(script_type) or "script"
    return f"dev-test-{slug}-{exec_id[:8]}"


def dev_test_run(req: HttpRequest, log_table: Out, workers: str) -> HttpResponse:
    """
    Development endpoint to test runbook execution with feature flag.
    Accepts a runbook/script and arguments, selects a worker by capability using smart routing,
    and sends to worker via queue. Only available when FEATURE_DEV=true.

    Request body (JSON):
    {
      "script": "inline code",            // or:
      "scriptRef": "path/in/repo.sh",     // fetched from GitHub
      "branch": "optional_branch",        // only with scriptRef (default GITHUB_BRANCH)
      "label": "optional_readable_test_name",
      "args": "command_args",
      "body": {"json": "payload"},
      "capability": "worker_capability"
    }
    """
    # Feature flag for test execution
    if os.getenv("FEATURE_DEV", "false").lower() != "true":
        return HttpResponse("Not found", status_code=404)

    try:
        req_body = req.get_json() or {}
    except ValueError:
        return HttpResponse(
            json.dumps({"error": "Invalid JSON in request body"}, ensure_ascii=False),
            status_code=400,
            mimetype="application/json",
        )

    # Import utilities needed for this function
    import detection
    import utils
    from worker_routing import worker_routing

    script = (req_body.get("script") or "").strip()
    script_ref = (req_body.get("scriptRef") or "").strip()
    branch = (req_body.get("branch") or "").strip()
    run_args = req_body.get("args") or ""
    capability = str(req_body.get("capability") or "").strip()
    script_type = req_body.get("scriptType", "python").lower()  # Default to python

    # Get authenticated user
    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res
    if session.get("role") == "VIEWER":
        return HttpResponse(
            json.dumps({"error": "Unauthorized: Viewer cannot run scripts"}),
            status_code=403,
            mimetype="application/json",
        )
    initiator = session.get("username") or "dev-user"
    team = session.get("team") or "default"

    # Parse resource_info from the body using detection (same as Trigger endpoint)
    parsed_body = detection.parse_resource_fields(req_body.get("body"))
    resource_info = {
        "_raw": parsed_body.get("_raw"),
        "schema_id": parsed_body.get("schema_id"),
        "resource_name": parsed_body.get("resource_name"),
        "resource_rg": parsed_body.get("resource_group"),
        "resource_id": parsed_body.get("resource_id"),
        "aks_namespace": parsed_body.get("namespace"),
        "aks_pod": parsed_body.get("pod"),
        "aks_deployment": parsed_body.get("deployment"),
        "aks_job": parsed_body.get("job"),
        "aks_horizontalpodautoscaler": parsed_body.get("horizontalpodautoscaler"),
        "team": team,
        "payload": parsed_body.get("payload"),
    }

    # Check if AKS login is required based on resource_info fields
    aks_login_required = (
        True
        if resource_info["aks_namespace"]
        and resource_info["resource_name"]
        and resource_info["resource_rg"]
        else False
    )

    if not script and not script_ref:
        return HttpResponse(
            json.dumps(
                {"error": "missing 'script' or 'scriptRef' field in request body"},
                ensure_ascii=False,
            ),
            status_code=400,
            mimetype="application/json",
        )

    # Generate execution ID and unique test name for logging (instead of dumping full script)
    exec_id = str(uuid.uuid4())
    script_name = _dev_test_name(req_body.get("label"), script_type, exec_id)

    if not capability:
        return HttpResponse(
            json.dumps(
                {"error": "missing 'capability' field in request body"},
                ensure_ascii=False,
            ),
            status_code=400,
            mimetype="application/json",
        )

    requested_at = utils.format_requested_at()

    logging.debug(
        f"[DEV TEST] Scheduling test run: {script_name} with capability {capability} (exec_id={exec_id}, initiator={initiator})"
    )

    try:
        # Create a simple schema-like object for worker_routing
        class TestSchema:
            def __init__(self, worker):
                self.worker = worker

        schema = TestSchema(capability)

        # Use smart routing to select worker by capability
        target_queue = worker_routing(workers, schema)

        if not target_queue:
            return HttpResponse(
                json.dumps(
                    {
                        "status": "error",
                        "script": script_name,
                        "error": f"No active workers found for capability '{capability}'",
                    },
                    ensure_ascii=False,
                ),
                status_code=404,
                mimetype="application/json",
            )

        # Construct queue payload for worker (like Trigger endpoint does)
        queue_payload = {
            "runbook": script_name,
            "script": script,
            "script_type": script_type,
            "branch": branch,
            "run_args": run_args,
            "id": script_name,
            "name": "Dev Test Run",
            "requestedAt": requested_at,
            "exec_id": exec_id,
            "oncall": "false",
            "initiator": initiator,
            "monitor_condition": parsed_body.get("monitor_condition") or "Fired",
            "severity": parsed_body.get("severity") or "Sev4",
            "worker": capability,
            "team": team,
            "group": "-",
            "resource_info": resource_info or {},
            "routing_info": {},
            "aks_login_required": aks_login_required,
        }

        if script_ref and not script:
            # Repo mode: worker downloads the script by name from the given branch.
            queue_payload["runbook"] = script_ref
            queue_payload.pop("script")
            queue_payload["from_repo"] = True

        logging.debug(
            f"[DEV TEST] Selected queue '{target_queue}' for capability '{capability}'. Sending payload: {queue_payload}"
        )

        # Send to the selected queue
        storage.enqueue_queue_payload(target_queue, queue_payload)

        # Log audit entry for test run
        audit.log_audit(
            user=initiator,
            action="RUNBOOK_DEV_TEST_RUN",
            target=exec_id,
            details=f"Script: {script_name}, Capability: {capability}, Args: {run_args}",
        )

        # Write log entry to the table
        api_body = {"status": "accepted", "queue": target_queue}
        partition_key = utils.today_partition_key()
        start_log = executions.build_log_entry(
            status="accepted",
            partition_key=partition_key,
            exec_id=exec_id,
            row_key=exec_id,
            requested_at=requested_at,
            name="Dev Test Run" or "",
            schema_id=script_name,
            runbook=script_name,
            run_args=run_args,
            worker=capability,
            group="-",
            log_msg=api_body,
            oncall="false",
            initiator=initiator,
            monitor_condition=parsed_body.get("monitor_condition", "Fired"),
            severity=parsed_body.get("severity", "Sev4"),
            team=team,
            resource_info=resource_info,
        )
        log_table.set(json.dumps(start_log, ensure_ascii=False))

        response_body = json.dumps(
            {
                "status": "accepted",
                "exec_id": exec_id,
                "script": script_name,
                "capability": capability,
                "queue": target_queue,
                "message": "Test run scheduled on worker",
            },
            ensure_ascii=False,
        )
        return HttpResponse(response_body, status_code=202, mimetype="application/json")

    except Exception as e:
        logging.error(
            f"[DEV TEST] Error scheduling test run: {type(e).__name__}: {str(e)}"
        )
        error_body = json.dumps(
            {
                "status": "error",
                "script": script_name,
                "error": f"{type(e).__name__}: {str(e)}",
            },
            ensure_ascii=False,
        )
        return HttpResponse(error_body, status_code=500, mimetype="application/json")


@router.api_route("/dev/testrun", methods=["GET", "POST"], name="dev_test_run")
async def dev_test_run_route(request: Request):
    req = await from_starlette(request)

    def _work():
        out = Out()
        workers = storage.query_table_rows(TABLE_WORKERS_SCHEMAS)
        response = to_starlette(dev_test_run(req, out, workers))
        storage.flush_table_output(TABLE_NAME, out)
        return response

    return await run_in_threadpool(_work)
