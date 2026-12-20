"""Run a runbook locally with the exact environment the worker gives it.

Used by the `cloudo run` CLI inside the worker image:

    python -m core.localrun --script /runbook/check.sh --payload /runbook/payload.json

It reuses `executor.run_script`, so the env contract (RESOURCE_*, AKS_*, CLOUDO_*,
MONITOR_CONDITION), secret masking, temp dir and python/shell dispatch cannot drift
from what runs in production. Nothing is sent to queues or storage and no login is done:
Azure/AKS credentials come from whatever the caller mounts (e.g. ~/.azure, KUBECONFIG).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from typing import Optional

# Local runs never push the running log to Blob Storage.
os.environ["LOG_STREAM_UPDATE_SECONDS"] = "0"

from core import executor, reporting  # noqa: E402


def _no_blob_upload(*_args, **_kwargs) -> None:
    """The executor always does one final forced upload; locally there is no storage."""


def _load_payload(path: Optional[str]) -> dict:
    if not path:
        return {}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise SystemExit("payload must be a JSON object")
    return data


def build_payload(script: str, base: dict, run_args: Optional[str]) -> dict:
    """Fill the fields the worker would receive from the orchestrator."""
    payload = dict(base)
    payload.setdefault("exec_id", f"local-{uuid.uuid4().hex[:8]}")
    payload.setdefault("name", os.path.basename(script))
    payload.setdefault("runbook", os.path.basename(script))
    payload.setdefault("worker", "local")
    payload.setdefault("requestedAt", "")
    payload.setdefault("oncall", False)
    payload.setdefault("resource_info", {})
    if run_args is not None:
        payload["run_args"] = run_args
    return payload


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="core.localrun")
    parser.add_argument("--script", required=True, help="path of the runbook")
    parser.add_argument("--payload", help="JSON payload like the one the worker gets")
    parser.add_argument("--args", dest="run_args", help="overrides payload run_args")
    ns = parser.parse_args(argv)

    if not os.path.isfile(ns.script):
        print(f"script not found: {ns.script}", file=sys.stderr)
        return 2

    reporting.update_running_log_blob = _no_blob_upload
    payload = build_payload(ns.script, _load_payload(ns.payload), ns.run_args)
    temp_dir = tempfile.mkdtemp(prefix=f"cloudo-{payload['exec_id']}-")
    try:
        result = executor.run_script(
            script_name=os.path.basename(ns.script),
            script_path=os.path.dirname(os.path.abspath(ns.script)),
            run_args=payload.get("run_args"),
            resource_info=payload.get("resource_info"),
            monitor_condition=payload.get("monitor_condition"),
            payload=payload,
            env=os.environ.copy(),
            temp_dir=temp_dir,
            on_line=lambda line: print(line, end="", flush=True),
        )
        if result and result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        return result.returncode if result else 0
    except subprocess.CalledProcessError as exc:
        if exc.stderr:
            print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode if exc.returncode > 0 else 1
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
