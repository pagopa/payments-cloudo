"""
Framework-agnostic HTTP request/response/output-binding types.
"""

import json
from typing import Any, Optional

from fastapi import Request
from fastapi.responses import JSONResponse, Response


class CaseInsensitiveDict(dict):
    """HTTP header names are case-insensitive; Starlette's own Headers type
    is too, but a plain dict() of it is not, so callers doing
    headers.get("Authorization") would silently get None."""

    def __init__(self, data: Optional[dict] = None):
        super().__init__()
        for k, v in dict(data or {}).items():
            self[k] = v

    def __setitem__(self, key, value):
        super().__setitem__(key.lower() if isinstance(key, str) else key, value)

    def __getitem__(self, key):
        return super().__getitem__(key.lower() if isinstance(key, str) else key)

    def __contains__(self, key):
        return super().__contains__(key.lower() if isinstance(key, str) else key)

    def get(self, key, default=None):
        return super().get(key.lower() if isinstance(key, str) else key, default)


class HttpResponse:
    def __init__(
        self,
        body: Any = b"",
        status_code: int = 200,
        mimetype: Optional[str] = None,
        headers: Optional[dict] = None,
    ):
        self.status_code = status_code
        self.mimetype = mimetype
        self.headers = headers or {}
        self._body = body if isinstance(body, bytes) else str(body).encode("utf-8")

    def get_body(self) -> bytes:
        return self._body


class HttpRequest:
    def __init__(
        self,
        method: str,
        url: str,
        headers: Optional[dict] = None,
        params: Optional[dict] = None,
        route_params: Optional[dict] = None,
        body: bytes = b"",
    ):
        self.method = method
        self.url = url
        self.headers = CaseInsensitiveDict(headers)
        self.params = params or {}
        self.route_params = route_params or {}
        self._body = body

    def get_body(self) -> bytes:
        return self._body

    def get_json(self):
        return json.loads(self._body.decode("utf-8") or "null")


class Out:
    def __init__(self) -> None:
        self._values: list = []

    def set(self, value) -> None:
        self._values.append(value)

    def get_values(self) -> list:
        return self._values


async def from_starlette(
    request: Request, route_params: Optional[dict] = None
) -> HttpRequest:
    body = await request.body()
    return HttpRequest(
        method=request.method,
        url=str(request.url),
        headers=dict(request.headers),
        params=dict(request.query_params),
        route_params=route_params
        if route_params is not None
        else dict(request.path_params),
        body=body,
    )


def to_starlette(result: Any) -> Response:
    if isinstance(result, HttpResponse):
        headers = dict(result.headers or {})
        body = result.get_body()
        media_type = result.mimetype or headers.get("content-type")
        return Response(
            content=body,
            status_code=result.status_code,
            headers=headers,
            media_type=media_type,
        )
    if isinstance(result, Response):
        return result
    if isinstance(result, (dict, list)):
        return JSONResponse(result)
    if result is None:
        return Response(status_code=204)
    return Response(content=str(result))
