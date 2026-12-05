"""Public access boundary for the shared operator entry and localhost administration.

The Node entry overwrites transport metadata. Only a loopback TCP peer may supply
it. A shared LAN entry never proves localhost, including Windows portproxy relays.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from venom_core.config import SETTINGS

_LOCALHOSTS = {"127.0.0.1", "::1", "localhost"}
_SHARED_ENTRY_SCOPE_KEY = "venom.shared_entry"
_PROXY_HEADERS = {
    b"x-venom-proxy",
    b"x-venom-client-address",
    b"x-venom-shared-entry",
}


def is_shared_entry(request: HTTPConnection | None) -> bool:
    scope = getattr(request, "scope", {})
    return isinstance(scope, Mapping) and bool(
        scope.get(_SHARED_ENTRY_SCOPE_KEY, False)
    )


def is_localhost_request(request: HTTPConnection) -> bool:
    return bool(
        request.client
        and request.client.host in _LOCALHOSTS
        and not is_shared_entry(request)
    )


def local_panel_origins() -> list[str]:
    """Allow configured loopback panels to call localhost administration directly."""
    if SETTINGS.VENOM_OPERATOR_ACCESS != "trusted_lan":
        return []
    origins = (value.strip() for value in SETTINGS.VENOM_LAN_ORIGINS.split(","))
    return [
        origin
        for origin in origins
        if re.fullmatch(
            r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?",
            origin,
            flags=re.ASCII,
        )
    ]


def require_operator_request(request: HTTPConnection) -> None:
    """Explicit opt-in for operator routes; route tokens/mutation guards still apply."""
    if is_localhost_request(request):
        return
    origins = {
        value.strip().rstrip("/")
        for value in SETTINGS.VENOM_LAN_ORIGINS.split(",")
        if value.strip()
    }
    origin = request.headers.get("origin", "").rstrip("/")
    host = request.headers.get("host", "").lower()
    allowed_hosts = {urlsplit(value).netloc.lower() for value in origins}
    allowed_origin = (
        origin in origins if origin else request.scope.get("method") in {"GET", "HEAD"}
    )
    if (
        SETTINGS.VENOM_OPERATOR_ACCESS == "trusted_lan"
        and request.scope.get("venom.verified_proxy", False)
        and host in allowed_hosts
        and allowed_origin
    ):
        return
    raise HTTPException(
        status_code=403, detail={"reason_code": "OPERATOR_ACCESS_DENIED"}
    )


def allows_operator_conversation(connection: HTTPConnection) -> bool:
    """Use the verified operator transport and the same origin as its panel."""
    url = connection.url
    schemes = {"ws": "http", "wss": "https"}
    origin = f"{schemes.get(url.scheme, url.scheme)}://{url.netloc}"
    if connection.headers.get("origin") != origin:
        return False
    if is_localhost_request(connection) and url.hostname not in _LOCALHOSTS:
        return False
    try:
        require_operator_request(connection)
    except HTTPException:
        return False
    return True


class TransportAccessMiddleware:
    """ASGI-only metadata normalization; HTTP/SSE/WS bodies are never buffered."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in {"http", "websocket"}:
            headers = dict(scope.get("headers", []))
            peer = scope.get("client")
            if (
                peer
                and peer[0] in _LOCALHOSTS
                and headers.get(b"x-venom-proxy") == b"1"
            ):
                # A proxy marker never proves localhost when its provenance is
                # incomplete. Valid metadata below can establish the exact policy.
                scope[_SHARED_ENTRY_SCOPE_KEY] = True
                try:
                    address = str(
                        ipaddress.ip_address(
                            headers.get(b"x-venom-client-address", b"").decode("ascii")
                        )
                    )
                except ValueError:
                    address = ""
                if address:
                    scope["client"] = (address, 0)
                    scope["venom.verified_proxy"] = True
                    scope[_SHARED_ENTRY_SCOPE_KEY] = (
                        headers.get(b"x-venom-shared-entry") == b"1"
                        or SETTINGS.VENOM_OPERATOR_ACCESS == "trusted_lan"
                    )
            scope["headers"] = [
                (key, value)
                for key, value in scope.get("headers", [])
                if key not in _PROXY_HEADERS
            ]
        await self.app(scope, receive, send)
