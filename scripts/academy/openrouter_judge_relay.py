"""Send bounded Academy judge requests through a private SSH-forwarded socket."""

import argparse
import json
import os
import signal
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import UnixStreamServer

import httpx

from venom_core.services import openrouter_runtime
from venom_core.services.remote_training.lifecycle import atomic_json, file_lock
from venom_core.services.remote_training.paths import operator_path
from venom_core.services.training_experiments import openrouter_semantic_judge as judge

_PATH = "/api/v1/chat/completions"
_PER_CALL = Decimal("0.0048")


def permitted(body: dict) -> bool:
    messages = body.get("messages")
    if not (
        isinstance(messages, list)
        and len(messages) == 2
        and messages[0] == {"role": "system", "content": judge.PROMPT}
        and isinstance(messages[1], dict)
        and set(messages[1]) == {"role", "content"}
        and messages[1]["role"] == "user"
        and isinstance(messages[1]["content"], str)
    ):
        return False
    packet = json.loads(messages[1]["content"])
    if not isinstance(packet, dict):
        return False
    material = {k: v for k, v in packet.items() if k != "decimal_notation"}
    if len(json.dumps(material, ensure_ascii=False).encode()) > 16_000:
        return False
    ids = [row["id"] for row in material["criteria"]]
    if (
        not ids
        or not all(isinstance(item, str) for item in ids)
        or len(set(ids)) != len(ids)
    ):
        return False
    expected = judge.fields.request(
        judge.MODEL, material, ids, schema=judge._QuoteDecision.model_json_schema()
    )
    if packet != json.loads(expected["messages"][1]["content"]):
        return False
    fixed = {
        "model": judge.MODEL,
        "max_completion_tokens": judge.OUTPUT,
        "reasoning": {"effort": "low", "exclude": True},
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "factual_quote_review",
                "strict": True,
                "schema": expected["format"],
            },
        },
        "provider": {
            "only": [judge.ROUTE],
            "allow_fallbacks": False,
            "require_parameters": True,
            "max_price": {
                "prompt": float(judge.INPUT_PRICE),
                "completion": float(judge.OUTPUT_PRICE),
                "request": 0,
            },
        },
    }
    return {k: v for k, v in body.items() if k != "messages"} == fixed


class JudgeRelay(UnixStreamServer):
    timeout = 1

    def __init__(self, path, ledger, upstream, budget, max_calls, seconds):
        self.ledger = ledger
        self.upstream = upstream
        self.budget = budget
        self.max_calls = max_calls
        self.deadline = time.time() + seconds
        self.accounted = Decimal(0)
        self.calls = 0
        super().__init__(str(path), _Request)
        self.persist()

    def persist(self):
        atomic_json(
            self.ledger,
            {
                "budget_usd": str(self.budget),
                "accounted_usd": str(self.accounted),
                "calls": self.calls,
                "max_calls": self.max_calls,
                "deadline_unix": self.deadline,
            },
        )

    def forward(self, body):
        reservation = judge.reserve(body)
        if (
            reservation > _PER_CALL
            or self.accounted + reservation > self.budget
            or self.calls >= self.max_calls
            or time.time() >= self.deadline
        ):
            return 429, b'{"error":{"message":"Academy relay budget exhausted"}}'
        self.calls += 1
        self.accounted += reservation
        self.persist()
        try:
            response = self.upstream.post(judge.ENDPOINT, json=body)
        except httpx.HTTPError:
            return 502, b'{"error":{"message":"OpenRouter relay transport failed"}}'
        try:
            payload = response.json()
            reported = (
                judge.reported_cost(payload) if isinstance(payload, dict) else None
            )
            if reported is not None:
                cost = Decimal(reported)
                if cost.is_finite() and cost >= 0:
                    self.accounted += cost - reservation
                    self.persist()
        except (ValueError, KeyError, TypeError, ArithmeticError):
            pass  # Keep the reservation when provider cost is unknown.
        return response.status_code, response.content


class _Request(BaseHTTPRequestHandler):
    server: JudgeRelay

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        pass

    def reply(self, status, data):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz" and time.time() < self.server.deadline:
            self.reply(200, b'{"status":"ok"}')
        else:
            self.reply(404, b'{"error":"unavailable"}')

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.path != _PATH or not 0 < length <= 65_536:
                raise ValueError("invalid request")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict) or not permitted(body):
                raise ValueError("invalid judge payload")
        except (OSError, ValueError, TypeError, KeyError):
            self.reply(400, b'{"error":"invalid_judge_payload"}')
            return
        self.reply(*self.server.forward(body))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--budget-usd", required=True, type=Decimal)
    parser.add_argument("--max-calls", required=True, type=int)
    parser.add_argument("--seconds", required=True, type=int)
    args = parser.parse_args()
    socket, ledger = operator_path(args.socket), operator_path(args.ledger)
    key = openrouter_runtime.credential()
    parent = socket.parent.stat()
    if not (
        key
        and openrouter_runtime.is_enabled()
        and openrouter_runtime.cloud_allowed()
        and args.budget_usd.is_finite()
        and args.budget_usd > 0
        and args.max_calls > 0
        and args.seconds > 0
        and parent.st_uid == os.geteuid()
        and parent.st_mode & 0o077 == 0
    ):
        parser.error(
            "Relay requires a private socket directory and bounded OpenRouter access"
        )
    os.umask(0o177)
    with file_lock(ledger.with_suffix(".lock"), blocking=False):
        if ledger.exists() or socket.exists():
            parser.error("Relay ledger or socket already exists")
        try:
            with (
                httpx.Client(
                    trust_env=False,
                    follow_redirects=False,
                    headers={"Authorization": "Bearer " + key},
                    timeout=70,
                ) as upstream,
                JudgeRelay(
                    socket,
                    ledger,
                    upstream,
                    args.budget_usd,
                    args.max_calls,
                    args.seconds,
                ) as relay,
            ):

                def stop(_signal, _frame):
                    relay.deadline = 0

                signal.signal(signal.SIGTERM, stop)
                while time.time() < relay.deadline:
                    relay.handle_request()
        finally:
            socket.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
