"""Framework-agnostic HTTP request/response/output-binding types.

These replace the equivalent `azure.functions` types (`HttpRequest`,
`HttpResponse`, `Out`) with plain Python objects that have no dependency on
an Azure Functions host, so route handlers written against this interface
don't need to change when wired up as native FastAPI routes.
"""

import json
from typing import Any, Optional

from fastapi import Request
from fastapi.responses import JSONResponse, Response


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
        self.headers = headers or {}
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
