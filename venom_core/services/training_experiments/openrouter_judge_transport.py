"""Private transport for a judge running on a remote GPU worker."""

import os
import stat
from pathlib import Path

import httpx

from venom_core.services.remote_training.paths import operator_path


def relay_socket() -> Path | None:
    configured = os.environ.get("VENOM_OPENROUTER_JUDGE_SOCKET")
    if not configured:
        return None
    path = operator_path(configured)
    mode = path.stat()
    if not (
        stat.S_ISSOCK(mode.st_mode)
        and mode.st_uid == os.geteuid()
        and mode.st_mode & 0o077 == 0
    ):
        raise ValueError("experiment_remote_judge_relay_invalid")
    return path


class JudgeRelayTransport(httpx.HTTPTransport):
    def __init__(self, path: Path, endpoint: str) -> None:
        super().__init__(uds=str(path))
        self._endpoint = httpx.URL(endpoint)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or request.url != self._endpoint:
            raise httpx.UnsupportedProtocol(
                "Unsupported OpenRouter judge relay request"
            )
        headers = request.headers.copy()
        headers["Host"] = "localhost"
        headers.pop("Authorization", None)
        redirected = httpx.Request(
            "POST",
            httpx.URL("http://localhost").copy_with(path=self._endpoint.path),
            headers=headers,
            stream=request.stream,
            extensions=request.extensions,
        )
        return super().handle_request(redirected)
