"""Short-lived per-process response cache with single-flight, for read routes."""

import os
import threading
import time
from typing import Callable

from core.http import HttpRequest, HttpResponse

_CREDENTIAL_HEADERS = ("Authorization", "x-cloudo-key", "x-cloudo-user")


class ResponseCache:
    def __init__(self, env_var: str, default_seconds: float = 3, max_entries=256):
        self.ttl = float(os.getenv(env_var, str(default_seconds)))
        self.max_entries = max_entries
        self._entries: dict[tuple, tuple[float, HttpResponse]] = {}
        self._locks: dict[tuple, threading.Lock] = {}
        self._guard = threading.Lock()

    def clear(self) -> None:
        with self._guard:
            self._entries.clear()
            self._locks.clear()

    def _key(self, req: HttpRequest) -> tuple:
        # Credentials are part of the key: a response is only reused for the same caller.
        creds = tuple(req.headers.get(h) or "" for h in _CREDENTIAL_HEADERS)
        return (creds, tuple(sorted((req.params or {}).items())))

    def _evict_expired(self) -> None:
        now = time.monotonic()
        for k in [k for k, (t, _) in self._entries.items() if now - t >= self.ttl]:
            self._entries.pop(k, None)
            self._locks.pop(k, None)

    def get_or_compute(
        self, req: HttpRequest, compute: Callable[[HttpRequest], HttpResponse]
    ) -> HttpResponse:
        if self.ttl <= 0 or req.method != "GET":
            return compute(req)

        key = self._key(req)
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            hit = self._entries.get(key)
            if hit and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
            response = compute(req)
            with self._guard:
                if response.status_code == 200:
                    self._entries[key] = (time.monotonic(), response)
                if len(self._entries) > self.max_entries:
                    self._evict_expired()
            return response
