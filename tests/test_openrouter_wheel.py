"""Installed artifact qualification; explicitly enabled by the local release gate."""

import asyncio
import importlib
import json
import os
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from tests import test_openrouter_runtime as boundary
from tests.test_openrouter_runtime import authorized_request, consume
from venom_core.services import openrouter_chat as chat
from venom_core.services import openrouter_runtime as rt

configured = boundary.configured

pytestmark = pytest.mark.skipif(
    os.environ.get("EXECUTION_CORE_WHEEL_TEST") != "1",
    reason="Local wheel qualification required; private artifact not distributed to GitHub runners",
)


@pytest.fixture
def installed(configured, monkeypatch):
    core = importlib.import_module("agent_execution_core")
    expected = Path(os.environ["EXECUTION_CORE_INSTALLED_ROOT"]).resolve()
    assert Path(core.__file__).resolve().is_relative_to(expected)
    monkeypatch.setattr(rt, "library", lambda: core)
    rt.select_model("vendor/test")
    return core


def test_real_wheel_quote_and_completion(installed, monkeypatch):
    def endpoint(req):
        assert req.url == rt.ENDPOINT
        assert json.loads(req.content)["model"] == "vendor/test"
        packets = [
            {
                "id": "gen-test",
                "model": "vendor/test",
                "provider": "fixture",
                "choices": [{"delta": {"content": "Answer"}}],
            },
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 3,
                    "total_tokens": 23,
                    "cost": 0.0001,
                },
            },
        ]
        body = (
            ": keepalive\n\n"
            + "".join("data: " + json.dumps(x) + "\n\n" for x in packets)
            + "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=body.encode())

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    item = authorized_request()
    quote = chat.quote(item)
    assert quote["input_token_upper_bound"] > len(item.content)
    assert not (rt._STATE / "budget.sqlite").exists(), (
        "Quote must not create the ledger"
    )
    body = consume(item)
    assert "event: done" in body
    assert "Answer" in body
    assert "gen-test" in body
    row = installed.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()[
        "reservations"
    ][0]
    assert row["status"] == "settled"
    assert row["cost"] == "0.0001"


def test_real_wheel_unknown_cost_survives_reopen(installed, monkeypatch):
    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200,
                    content=b'data: {"choices":[{"delta":{"content":"A"}}]}\n\ndata: [DONE]\n\n',
                )
            ),
            **kw,
        ),
    )
    body = consume(authorized_request())
    assert '"state": "pending"' in body
    row = installed.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()[
        "reservations"
    ][0]
    assert row["status"] == "pending"
    assert row["cost"] is None


def test_one_paid_selection_allows_two_turns_without_reapproval(installed, monkeypatch):
    """Reuse one paid selection across two settled turns with distinct budget reservations."""
    selected = rt.selection().copy()
    select_again = boundary.Mock(
        side_effect=AssertionError("selection must not repeat")
    )
    monkeypatch.setattr(rt, "select_model", select_again)
    calls = []

    def endpoint(req):
        """Return a mock stream with a known settled request cost."""
        payload = json.loads(req.content)
        calls.append(payload)
        packets = [
            {"model": "vendor/test", "choices": [{"delta": {"content": "Answer"}}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 3,
                    "total_tokens": 23,
                    "cost": "0.0001",
                },
            },
        ]
        body = "".join("data: " + json.dumps(item) + "\n\n" for item in packets)
        return httpx.Response(200, content=(body + "data: [DONE]\n\n").encode())

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    for history in (
        [],
        [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Answer"},
        ],
    ):
        item = boundary.SimpleChatRequest.model_validate(
            {**boundary.request().model_dump(), "history": history}
        )
        quote = chat.quote(item)
        assert Decimal(quote["estimated_usd"]) > 0
        item.expected_quote_hash = quote["quote_hash"]
        assert "event: done" in consume(item)

    assert len(calls) == 2
    assert all(item["model"] == selected["model"] for item in calls)
    assert calls[1]["messages"][-3:] == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Answer"},
        {"role": "user", "content": "Hello"},
    ]
    rows = installed.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()[
        "reservations"
    ]
    assert len(rows) == 2
    assert len({row["request_id"] for row in rows}) == 2
    assert all(row["status"] == "settled" for row in rows)
    assert sum(Decimal(row["cost"]) for row in rows) == Decimal("0.0002")
    assert rt.selection() == selected
    select_again.assert_not_called()


def test_one_selection_does_not_waive_pending_conversation_limit(
    installed, monkeypatch
):
    """Reject the next turn before HTTP when a pending reservation would exceed the conversation limit."""
    estimate = Decimal(chat.quote(boundary.request())["estimated_usd"])
    monkeypatch.setattr(
        boundary.SETTINGS,
        "OPENROUTER_CONVERSATION_LIMIT_USD",
        str(estimate * Decimal("1.5")),
    )
    rt.select_model("vendor/test")
    select_again = boundary.Mock(
        side_effect=AssertionError("selection must not repeat")
    )
    monkeypatch.setattr(rt, "select_model", select_again)
    calls = []

    def endpoint(req):
        """Return a mock stream without usage cost so the reservation remains pending."""
        calls.append(req)
        return httpx.Response(
            200,
            content=b'data: {"choices":[{"delta":{"content":"A"}}]}\n\ndata: [DONE]\n\n',
        )

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    assert '"state": "pending"' in consume(authorized_request())
    assert "openrouter_budget_exceeded" in consume(authorized_request())
    assert len(calls) == 1
    rows = installed.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()[
        "reservations"
    ]
    assert len(rows) == 1
    assert rows[0]["status"] == "pending"
    assert rows[0]["cost"] is None
    select_again.assert_not_called()


def test_real_wheel_stop_keeps_reservation(installed, monkeypatch):
    class Waiting(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"id":"gen-stop","model":"vendor/test","choices":[{"delta":{"content":"A"}}]}\n\n'
            await asyncio.Event().wait()

    def endpoint(req):
        return httpx.Response(200, stream=Waiting())

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )

    async def run():
        response = await chat.response(authorized_request())
        iterator = response.body_iterator
        assert "event: cost" in await anext(iterator)
        assert "event: start" in await anext(iterator)
        assert "event: content" in await anext(iterator)
        await iterator.aclose()

    asyncio.run(run())
    row = installed.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()[
        "reservations"
    ][0]
    assert row["status"] == "pending"
    receipt = json.loads(next((rt._STATE / "requests").glob("*.json")).read_text())
    assert receipt["state"] == "pending"
    assert "test-secret" not in json.dumps(receipt)


def test_real_wheel_invalid_price_prevents_execution(installed, configured):
    _, _, path = configured
    raw = json.loads(path.read_text())
    del raw["models"][0]["pricing"]["completion"]
    path.write_text(json.dumps(raw))
    with pytest.raises(HTTPException):
        rt.require_ready()


def test_public_direct_route_with_actual_installed_wheel(installed, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from venom_core.api.routes import llm_simple, openrouter
    from venom_core.api.routes.system_config import require_localhost_request
    from venom_core.services import llm_simple_service

    monkeypatch.setattr(
        llm_simple_service, "assert_runtime_request_allowed", lambda **kw: None
    )
    data = b'data: {"model":"vendor/test","choices":[{"delta":{"content":"HTTP answer"}}]}\n\ndata: [DONE]\n\n'
    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=data)
            ),
            **kw,
        ),
    )
    app = FastAPI()
    app.include_router(llm_simple.router)
    app.include_router(openrouter.router, prefix="/api/v1")
    app.dependency_overrides[require_localhost_request] = lambda: None
    item = authorized_request()
    with TestClient(app) as client:
        quote = client.post("/api/v1/openrouter/quote", json=item.model_dump())
        assert quote.status_code == 200
        item.expected_quote_hash = quote.json()["quote_hash"]
        result = client.post("/api/v1/llm/simple/stream", json=item.model_dump())
        assert result.status_code == 200
        assert "HTTP answer" in result.text
        assert "event: done" in result.text


def test_test_zero_uses_real_free_model_contract(installed):
    from scripts.cloud.openrouter.test_zero import generation_payload

    prices = installed.strict_prices({"prompt": "0", "completion": "0", "request": "0"})
    payload = generation_payload(
        installed,
        {
            "model": "cohere/north-mini-code:free",
            "prices": prices,
            "provider": "cohere",
            "reasoning_disabled": True,
        },
    )
    assert payload["model"] == "cohere/north-mini-code:free"
    assert payload["provider"]["allow_fallbacks"] is False
    assert payload["provider"]["max_price"] == {"prompt": 0, "completion": 0}


def test_test_zero_done_closes_without_waiting_for_network_eof(installed):
    from scripts.cloud.openrouter import test_zero as smoke

    class Keepalive(httpx.AsyncByteStream):
        async def __aiter__(self):
            packet = {
                "id": "gen-fixture",
                "model": "cohere/north-mini-code:free",
                "choices": [{"delta": {"content": smoke.MARKER}}],
            }
            yield ("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode()
            raise AssertionError("DONE must close the stream before another read")

    def factory(**kw):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, stream=Keepalive())
            ),
            **kw,
        )

    prices = installed.strict_prices({"prompt": "0", "completion": "0", "request": "0"})
    candidate = {
        "model": "cohere/north-mini-code:free",
        "provider": "cohere",
        "estimate": prices.estimate(1, 1),
        "prices": prices,
        "reasoning_disabled": False,
    }
    result = asyncio.run(smoke.generate(installed, "fixture", candidate, factory))
    assert result["answered"] is True
    assert result["marker_matched"] is True


def test_isolated_first_use_and_duplicate_blocked(installed, monkeypatch, tmp_path):
    monkeypatch.setattr(rt, "_STATE", tmp_path / "no-prior-runtime")
    calls = []

    def endpoint(request):
        calls.append(json.loads(request.content))
        packet = {
            "model": "vendor/test",
            "provider": "test-provider",
            "choices": [{"delta": {"content": "ok"}, "finish_reason": "length"}],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 1,
                "total_tokens": 13,
                "cost": "0.00001",
            },
        }
        return httpx.Response(
            200,
            content=("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode(),
        )

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    args = boundary._isolated_args()
    quote = chat.quote_isolated(**args)
    assert not rt._STATE.exists()
    result = boundary._dispatch(args, quote)
    assert rt.selection() is None
    assert result["text"] == "ok"
    assert result["finish_reason"] == "length"
    with pytest.raises(HTTPException) as exc:
        boundary._dispatch(args, quote)
    assert exc.value.detail == "openrouter_reservation_unknown"
    assert not getattr(exc.value, "openrouter_not_sent", False)
    assert len(calls) == 1
    rows = installed.BudgetLedger(rt._STATE / "budget.sqlite").snapshot()[
        "reservations"
    ]
    assert len(rows) == 1
    assert rows[0]["status"] == "settled"
