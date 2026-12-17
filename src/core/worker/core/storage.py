"""Cached Azure Storage Queue client and output-binding flush helper."""

import json
import os
from typing import Any

from core.config import STORAGE_CONNECTION
from core.http import Out

_queue_clients: dict[tuple[str, str], Any] = {}


def get_queue_client(queue_name: str, conn_env: str = STORAGE_CONNECTION):
    from azure.storage.queue import (
        QueueClient,
        TextBase64DecodePolicy,
        TextBase64EncodePolicy,
    )

    conn_str = (os.environ.get(conn_env) or "").strip()
    if not conn_str:
        raise ValueError(f"Missing storage connection string in env '{conn_env}'")

    key = (conn_str, queue_name)
    client = _queue_clients.get(key)
    if client is None:
        client = QueueClient.from_connection_string(
            conn_str=conn_str,
            queue_name=queue_name,
            message_encode_policy=TextBase64EncodePolicy(),
            message_decode_policy=TextBase64DecodePolicy(),
        )
        _queue_clients[key] = client
    return client


def flush_queue_output(queue_name: str, out: Out) -> None:
    queue_client = get_queue_client(queue_name)
    for raw in out.get_values():
        if raw is None:
            continue
        msg = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        queue_client.send_message(msg)
