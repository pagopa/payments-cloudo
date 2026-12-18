"""Maintenance mode: while active, runbooks are ROUTED (notified) instead of executed.

State lives in the settings table (GlobalConfig): SYSTEM_MAINTENANCE_MODE
("true"/"false") and an optional SYSTEM_MAINTENANCE_MESSAGE for the UI banner.
"""

import logging
import time
from typing import Any

from core.config import TABLE_SETTINGS

from core import storage

MODE_KEY = "SYSTEM_MAINTENANCE_MODE"
MESSAGE_KEY = "SYSTEM_MAINTENANCE_MESSAGE"
DEFAULT_MESSAGE = (
    "Maintenance mode is active: runbooks are routed to the on-call "
    "channels and are not executed."
)
CACHE_TTL_SECONDS = 5

_cache: dict[str, Any] = {"expires_at": 0.0, "state": None}


def invalidate() -> None:
    _cache["expires_at"] = 0.0
    _cache["state"] = None


def _read_setting(table, key: str) -> str:
    try:
        entity = table.get_entity(partition_key="GlobalConfig", row_key=key)
    except Exception:
        return ""
    return str(entity.get("value") or "").strip()


def get_state() -> dict[str, Any]:
    """{"active": bool, "message": str}; fails open (inactive) if settings are unreadable."""
    now = time.monotonic()
    if _cache["state"] is not None and now < _cache["expires_at"]:
        return dict(_cache["state"])
    try:
        table = storage.get_table_client(TABLE_SETTINGS)
        active = _read_setting(table, MODE_KEY).lower() == "true"
        message = _read_setting(table, MESSAGE_KEY) if active else ""
        state = {"active": active, "message": message or DEFAULT_MESSAGE}
    except Exception as e:
        logging.warning(f"Maintenance mode lookup failed, assuming inactive: {e}")
        return {"active": False, "message": DEFAULT_MESSAGE}
    _cache["state"] = state
    _cache["expires_at"] = now + CACHE_TTL_SECONDS
    return dict(state)


def is_active() -> bool:
    return bool(get_state()["active"])
