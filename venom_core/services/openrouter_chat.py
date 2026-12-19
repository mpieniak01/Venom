"""Bounded Direct and isolated OpenRouter calls using the installed shared core."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from contextlib import aclosing, asynccontextmanager, suppress
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

import httpx
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from venom_core.services import openrouter_runtime as runtime
from venom_core.services.runtime_admission import (
    REJECTED_BEFORE_WORK_HTTP_STATUSES,
    RuntimeOperationRejection,
)
from venom_core.services.runtime_switch_gate import runtime_request_guard

FREE_VARIANT_SUFFIX = ":free"
_ACTIVE = asyncio.Lock()
client_factory = httpx.AsyncClient


def event(kind: str, value: dict[str, Any]) -> str:
    return "event: " + kind + "\ndata: " + json.dumps(value, ensure_ascii=True) + "\n\n"


def _request_limit(request, row):
    """Reject unsupported features and enforce the selected model output bound."""
    if request.stream is False or any(
        getattr(request, k, None) is not None
        for k in (
            "tools",
            "tool_choice",
            "response_format",
            "format",
            "logprobs",
            "top_logprobs",
            "think",
        )
    ):
        raise HTTPException(400, "openrouter_text_chat_only")
    if not request.session_id or len(request.session_id) > 256:
        raise HTTPException(400, "openrouter_session_required")
    maximum = (
        request.max_tokens
        if request.max_tokens is not None
        else min(1024, row["max_output_tokens"])
    )
    if type(maximum) is not int or not 0 < maximum <= row["max_output_tokens"]:
        raise HTTPException(400, "openrouter_output_limit")
    return maximum


def prepare(request) -> dict[str, Any]:
    """Freeze the destination and reserve the entire conservative request estimate."""
    from venom_core.services.chat_material_payload import text_material_request

    request = text_material_request(request)
    row = runtime.assert_identity(request)
    maximum = _request_limit(request, row)
    from venom_core.config import SETTINGS

    messages = []
    system_prompt = "\n\n".join(
        filter(
            None,
            (SETTINGS.SIMPLE_MODE_SYSTEM_PROMPT, request._operator_preference_hint),
        )
    )
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.extend(v.model_dump(exclude={"material_ids"}) for v in request.history)
    messages.append({"role": "user", "content": request.content})
    turn = _prepare_turn(
        row,
        messages,
        maximum,
        request.temperature if request.temperature is not None else 0.7,
        request.session_id,
        uuid4().hex,
        request.expected_runtime_id,
        request.expected_config_hash,
    )
    for field in ("seed", "top_p"):
        if getattr(request, field, None) is not None:
            turn["payload"][field] = getattr(request, field)
    return turn


def _prepare_turn(
    row, messages, maximum, temperature, session_id, request_id, runtime_id, config_hash
):
    # UTF-8 bytes plus framing is deliberately conservative; this is not usage.
    input_bound = sum(len(v["content"].encode("utf-8")) + 128 for v in messages) + 256
    if input_bound + maximum > row["context_length"]:
        raise HTTPException(400, "openrouter_context_limit")
    core = runtime.library()
    prices = core.strict_prices(row["pricing"])
    amount = prices.estimate(input_bound, maximum)
    conversation = json.dumps(
        ["openrouter", row["id"], session_id], separators=(",", ":")
    )
    try:
        payload = core.build_chat_payload(
            core.ChatRequest(
                model=core.ModelSpec(
                    row["id"],
                    prices,
                    row["context_length"],
                    row["max_output_tokens"],
                    row["provider_endpoint"],
                ),
                messages=messages,
                max_tokens=maximum,
                temperature=temperature,
                request_id=request_id,
            )
        )
    except ValueError as exc:
        raise HTTPException(400, "openrouter_request_invalid") from exc
    payload["provider"] = {
        "order": [row["provider_endpoint"]],
        "allow_fallbacks": False,
        "require_parameters": True,
        "data_collection": "deny",
    }
    payload["provider"]["max_price"] = {
        "prompt": float(prices.input_per_million),
        "completion": float(prices.output_per_million),
        "request": float(prices.request),
    }
    if row.get("zdr_required", False):
        payload["provider"]["zdr"] = True
    if row["id"].endswith(FREE_VARIANT_SUFFIX):
        payload["provider"]["max_price"] = {"prompt": 0, "completion": 0, "request": 0}
    return {
        "id": request_id,
        "model": row["id"],
        "payload": payload,
        "core": core,
        "estimated": str(amount),
        "reserved_usd": "0",
        "credential": runtime.credential(),
        "runtime_id": runtime_id,
        "config_hash": config_hash,
        "conversation": conversation,
        "input_bound": input_bound,
        "context_length": row["context_length"],
    }


def quote_hash(turn):
    payload = {
        k: v for k, v in turn["payload"].items() if k not in {"request_id", "user"}
    }
    value = {
        "payload": payload,
        "config_hash": turn["config_hash"],
        "conversation": turn.get("quote_scope", turn["conversation"]),
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _validate_hash(turn, expected):
    if expected != quote_hash(turn):
        raise HTTPException(409, "openrouter_quote_changed")


def quote(request):
    turn = prepare(request)
    return {
        "estimated_usd": turn["estimated"],
        "reserved_usd": "0",
        "currency": "USD",
        "max_output_tokens": turn["payload"]["max_tokens"],
        "input_token_upper_bound": turn["input_bound"],
        "context_length": turn["context_length"],
        "config_hash": turn["config_hash"],
        "quote_hash": quote_hash(turn),
    }


def _conversation_cost(turn):
    value = {
        "conversation_reported_usd": None,
        "conversation_reserved_usd": None,
        "conversation_state": "unknown",
    }
    if "ledger" not in turn:
        return value
    snapshot = turn["ledger"].snapshot(conversation_id=turn["conversation"])
    if not isinstance(snapshot, dict):
        return value
    rows = snapshot["reservations"]
    amount = turn["core"].decimal_amount
    reported = sum(
        (amount(row["cost"]) for row in rows if row["status"] == "settled"),
        start=amount(0),
    )
    held = sum(
        (amount(row["amount"]) for row in rows if row["status"] != "settled"),
        start=amount(0),
    )
    pending = any(row["status"] != "settled" for row in rows)
    return {
        "conversation_reported_usd": str(reported),
        "conversation_reserved_usd": str(held),
        "conversation_state": "pending" if pending else "settled",
    }


def cost(turn, actual, state):
    reserved = turn.get("reserved_usd", "0")
    if not turn.get("reservation_created", False) and actual is None:
        actual = turn["core"].decimal_amount(0)
        state = "settled"
    return {
        "estimated_usd": turn["estimated"],
        "reserved_usd": reserved,
        "reported_usd": str(actual) if actual is not None else None,
        "state": state,
        "currency": "USD",
        **_conversation_cost(turn),
    }


def _apply_metadata(item, turn, state):
    state["metadata"].update(
        {
            out: item[key]
            for key, out in (
                ("generation_id", "generation_id"),
                ("model", "confirmed_model"),
                ("provider", "confirmed_provider"),
            )
            if key in item
        }
    )
    allowed = {None, turn["model"]}
    if turn["model"].endswith(FREE_VARIANT_SUFFIX):
        allowed.add(turn["model"].removesuffix(FREE_VARIANT_SUFFIX))
    if turn.get("isolated") and "provider" in item:
        expected = turn["payload"]["provider"]["order"][0].casefold()
        actual = item["provider"].casefold()
        # Catalog route tags and streamed display names are distinct.
        display = turn.get("provider_name", "").casefold()
        if actual not in {expected, display or expected} and (expected, actual) not in {
            ("google-ai-studio", "google ai studio"),
            ("deepinfra/fp8", "deepinfra"),
            ("deepinfra/fp8/flex", "deepinfra"),
            ("amazon-bedrock/us-east-2", "amazon bedrock"),
        }:
            raise ValueError("provider_mismatch")
    if state["metadata"]["confirmed_model"] not in allowed:
        raise ValueError("model_mismatch")


def _handle_packet(item, turn, state):
    kind = item["type"]
    if kind == "metadata":
        _apply_metadata(item, turn, state)
    elif kind == "text":
        if turn.get("isolated"):
            state["chunks"].append(item["text"])
            return None
        return event("content", {"text": item["text"]})
    elif kind == "usage":
        state["usage"] = item["usage"]
        state["actual"] = turn["core"].usage_cost(state["usage"])
    elif kind == "error":
        raise ValueError("upstream_stream_error")
    elif kind == "done":
        state["metadata"]["finish_reason"] = item.get("finish_reason")
        state["complete"] = True
    return None


class _PreflightRejection(HTTPException, RuntimeOperationRejection):
    def __init__(self, status: int, detail: str) -> None:
        HTTPException.__init__(self, status, detail)
        RuntimeOperationRejection.__init__(self)


class _UpstreamRejection(HTTPException, RuntimeOperationRejection):
    """Bind a pre-stream HTTP rejection to this host operation only."""

    def __init__(self, status: int) -> None:
        HTTPException.__init__(self, 502, f"openrouter_http_{status}")
        RuntimeOperationRejection.__init__(self)


def _rate_limit_message(body: bytearray) -> str:
    """Never treat a free-form proxy body or a generation as proof of refusal."""
    try:
        packet = json.loads(body)
    except (ValueError, RecursionError):
        return ""
    if not isinstance(packet, dict) or any(
        key in packet for key in ("id", "generation_id", "usage", "choices")
    ):
        return ""
    error = packet.get("error")
    if not isinstance(error, dict) or error.get("code", 429) != 429:
        return ""
    metadata = error.get("metadata")
    raw = metadata.get("raw") if isinstance(metadata, dict) else None
    return " ".join(
        part.casefold() for part in (error.get("message"), raw) if isinstance(part, str)
    )


async def _http_diagnostic(response: httpx.Response) -> dict[str, Any]:
    """Retain only safe categories, never upstream bodies or user content."""
    info: dict[str, Any] = {"http_status": response.status_code}
    delay = response.headers.get("retry-after", "")
    if re.fullmatch(r"(?a)\d{1,7}", delay):
        info["retry_after_seconds"] = int(delay)
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk[: 8192 - len(body)])
        if len(body) >= 8192:
            break
    text = (
        _rate_limit_message(body)
        if response.status_code == 429
        else body.decode("utf-8", "ignore").casefold()
    )
    for phrase, category in (
        ("data policy", "data_policy"),
        ("privacy", "privacy"),
        ("no endpoints", "no_endpoints"),
        ("temporarily rate-limited", "provider_rate_limit"),
        ("rate limit exceeded", "rate_limit_exceeded"),
        ("insufficient credits", "credits"),
        ("cloudflare", "gateway"),
        ("provider returned error", "provider_error"),
    ):
        if phrase in text:
            info["category"] = category
            break
    return info


def _provider_retry_delay(error: object) -> int | None:
    """Only explicit pre-stream provider throttling qualifies for recovery."""
    if not isinstance(error, dict):
        return None
    delay = error.get("retry_after_seconds")
    if (
        error.get("http_status") == 429
        and error.get("category") == "provider_rate_limit"
        and type(delay) is int
        and 0 <= delay <= 9999999
    ):
        return delay
    return None


async def _check_response(
    response: httpx.Response, state: dict[str, Any], deadline: float
) -> None:
    if response.status_code == 200:
        return
    state["http_error"] = {"http_status": response.status_code}
    # Keep header evidence even if body reading is cancelled by the caller.
    now = asyncio.get_running_loop().time()
    if deadline - now > 0.05:
        with suppress(httpx.HTTPError, TimeoutError):
            async with asyncio.timeout_at(min(now + 2.0, deadline - 0.05)):
                state["http_error"] = await _http_diagnostic(response)
    raise _http_failure(state["http_error"])


def _http_failure(info: dict[str, Any]) -> HTTPException:
    status = info["http_status"]
    if status in REJECTED_BEFORE_WORK_HTTP_STATUSES or (
        status == 429 and _provider_retry_delay(info) is not None
    ):
        return _UpstreamRejection(status)
    return HTTPException(502, f"openrouter_http_{status}")


_UPSTREAM_SECONDS = 90.0


@asynccontextmanager
async def _upstream_timeout(deadline: float, state: dict[str, Any]):
    try:
        async with asyncio.timeout_at(deadline):
            yield
    except TimeoutError as exc:
        # Cleanup can exceed the deadline after a definitive HTTP response.
        if "http_error" in state:
            raise _http_failure(state["http_error"]) from exc
        raise


async def _upstream(turn, state):
    deadline = asyncio.get_running_loop().time() + _UPSTREAM_SECONDS
    decoder = turn["core"].SSEDecoder()
    async with (
        _upstream_timeout(deadline, state),
        client_factory(
            timeout=httpx.Timeout(90.0, connect=10.0), follow_redirects=False
        ) as client,
        client.stream(
            "POST",
            runtime.ENDPOINT,
            headers={
                "Authorization": "Bearer " + turn["credential"],
                "Content-Type": "application/json",
            },
            json=turn["payload"],
        ) as response,
    ):
        await _check_response(response, state, deadline)
        async for data in response.aiter_bytes():
            for item in decoder.feed(data):
                output = _handle_packet(item, turn, state)
                if output is not None:
                    yield output
            if state["complete"]:
                break
    for item in decoder.finish():
        output = _handle_packet(item, turn, state)
        if output is not None:
            yield output
    if not state["complete"]:
        raise ValueError("upstream_stream_incomplete")


def _reserve(turn):
    runtime._STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    turn["ledger"] = turn["core"].BudgetLedger(runtime._STATE / "budget.sqlite")
    try:
        turn["execution"] = turn["core"].Execution(
            turn["ledger"],
            turn["id"],
            turn["conversation"],
            turn["estimated"],
            **runtime.limits(),
        )
        turn["execution"].reserve()
    except ValueError as exc:
        if turn.get("isolated") and str(exc) != "budget_exceeded":
            raise HTTPException(409, "openrouter_reservation_unknown") from exc
        raise HTTPException(429, "openrouter_budget_exceeded") from exc
    turn["reservation_created"] = True
    turn["reserved_usd"] = turn["estimated"]


def _done(turn, state):
    usage = _usage_counts(state["usage"], include_details=False)
    actual = state["actual"]
    charge = cost(turn, actual, "settled" if actual is not None else "pending")
    return [
        event("cost", charge),
        event(
            "done",
            {
                "usage": usage,
                "usage_source": "upstream" if usage else "unknown",
                **state["metadata"],
                "cost": charge,
            },
        ),
    ]


def _record_receipt(turn, state, settled):
    """Persist only IDs, counters and accounting so cancelled turns remain reconcilable."""
    value = {
        "request_id": turn["id"],
        "runtime_id": turn["runtime_id"],
        "config_hash": turn["config_hash"],
        "quote_hash": quote_hash(turn),
        **state["metadata"],
        "estimated_usd": turn["estimated"],
        "reserved_usd": turn["reserved_usd"],
        "reported_usd": str(state["actual"])
        if settled and state["actual"] is not None
        else None,
        "state": "settled" if settled and state["actual"] is not None else "pending",
    }
    try:
        if "http_error" in state:
            value["http_error"] = state["http_error"]
        runtime.save_request_receipt(turn["id"], value)
    except OSError:
        if turn.get("isolated"):
            raise
        # The durable reservation remains authoritative if an auxiliary receipt cannot be written.
        from venom_core.utils.logger import get_logger

        get_logger(__name__).warning("openrouter_accounting_receipt_unavailable")


def _state(turn):
    return {
        "chunks": [],
        "actual": None,
        "usage": {},
        "complete": False,
        "metadata": {
            "requested_model": turn["model"],
            "confirmed_model": None,
            "confirmed_provider": None,
            "generation_id": None,
        },
    }


async def _execute(request, turn, state):
    """Never retry a paid POST; uncertainty and cancellation retain reservations."""
    reserved = settled = False
    try:
        if _ACTIVE.locked():
            raise HTTPException(409, "openrouter_busy")
        async with (
            _ACTIVE,
            runtime_request_guard(
                request_kind="simple_chat",
                provider="openrouter",
                model=turn["model"],
                runtime_identity=turn["runtime_id"],
            ),
        ):
            if turn.get("isolated"):
                try:
                    _check_isolated(turn)
                    _reserve(turn)
                except HTTPException as exc:
                    if exc.detail == "openrouter_reservation_unknown":
                        raise
                    raise _PreflightRejection(exc.status_code, exc.detail) from exc
            else:
                runtime.assert_identity(request)
                _reserve(turn)
            reserved = True
            yield event("cost", cost(turn, None, "pending"))
            yield event(
                "start",
                {
                    "request_id": turn["id"],
                    "provider": "openrouter",
                    **state["metadata"],
                    "runtime_id": turn["runtime_id"],
                    "config_hash": turn["config_hash"],
                    "cost": cost(turn, None, "pending"),
                },
            )
            async with aclosing(_upstream(turn, state)) as upstream:
                async for output in upstream:
                    yield output
            if turn.get("isolated") and not all(
                state["metadata"][key]
                for key in ("confirmed_model", "confirmed_provider")
            ):
                raise ValueError("missing_identity")
            turn["execution"].settle(state["actual"])
            settled = True
            for output in _done(turn, state):
                yield output
    finally:
        if reserved:
            try:
                if not settled:
                    turn["execution"].pending()
            finally:
                _record_receipt(turn, state, settled)


async def stream(request, turn):
    try:
        async with aclosing(_execute(request, turn, _state(turn))) as events:
            async for output in events:
                yield output
    except (httpx.HTTPError, ValueError, HTTPException, TimeoutError) as exc:
        code = "openrouter_request_failed"
        if isinstance(exc, HTTPException):
            code = str(exc.detail)
        yield event("error", {"code": code, "cost": cost(turn, None, "pending")})


def validate_quote(request):
    turn = prepare(request)
    _validate_hash(turn, request.expected_quote_hash)
    return turn


async def response(request):
    # Honour cancellation before capturing a quote or creating a paid stream.
    await asyncio.sleep(0)
    if _ACTIVE.locked():
        raise HTTPException(409, "openrouter_busy")
    turn = validate_quote(request)
    return StreamingResponse(
        stream(request, turn),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Request-Id": turn["id"]},
    )


_routes: ContextVar[dict[str, dict[str, Any]] | None] = ContextVar(
    "isolated_routes", default=None
)


@asynccontextmanager
async def temporary_routes(models: list[str]):
    from venom_core.services.openrouter_model_catalog import isolated_routes

    token = _routes.set(await isolated_routes(models))
    try:
        yield
    finally:
        _routes.reset(token)


def _isolated_config(model):
    routes = _routes.get()
    if routes is None:
        _, rows = runtime.require_ready()
        row = next((r for r in rows if r["id"] == model), None)
        if row is None:
            raise HTTPException(409, "openrouter_model_unavailable")
        return row, runtime.config_hash(model)
    runtime.require_access()
    if model not in routes:
        raise HTTPException(409, "openrouter_model_unavailable")
    row = routes[model]
    # The time of the fresh lookup changes between preview and approval.
    return row, runtime.route_hash(
        {k: v for k, v in row.items() if k != "pricing_as_of"}
    )


def _isolated_turn(model, user, max_tokens, temperature, request_id, campaign_id):
    row, config_hash = _isolated_config(model)
    if "isolated_output_limit" in row:
        row = {**row, "max_output_tokens": row["isolated_output_limit"]}
    if type(max_tokens) is not int or not 0 < max_tokens <= row["max_output_tokens"]:
        raise HTTPException(400, "openrouter_output_limit")
    if not isinstance(user, str) or not user.strip():
        raise HTTPException(400, "openrouter_request_invalid")
    turn = _prepare_turn(
        row,
        [{"role": "user", "content": user}],
        max_tokens,
        temperature,
        "isolated:" + campaign_id,
        request_id,
        runtime.SERVER + "@" + model,
        config_hash,
    )
    # A reusable offline quote binds the complete input, tariff and policy.
    # The actual campaign ID scopes the ledger when the request is submitted.
    turn.update(
        isolated=True,
        quote_scope="isolated",
        provider_name=row.get("provider_name", ""),
    )
    return turn


def _check_isolated(turn):
    _, current = _isolated_config(turn["model"])
    if turn["config_hash"] != current:
        raise HTTPException(409, "openrouter_quote_changed")


def quote_isolated(
    *, model: str, user: str, max_tokens: int, temperature: float
) -> dict[str, Any]:
    turn = _isolated_turn(model, user, max_tokens, temperature, uuid4().hex, "preview")
    return {
        "estimated_usd": turn["estimated"],
        "provider": turn["payload"]["provider"]["order"][0],
        "quote_hash": quote_hash(turn),
    }


def verify_isolated_rate_limit(
    *, request_id: str, model: str, quote_hash: str
) -> str | None:
    """Return held USD for a confirmed, elapsed provider rejection, else None.

    Evidence only. This neither releases the original reservation nor retries
    the request. Callers must still enforce their approval and budget limits.
    """
    receipt = runtime.read_request_receipt(request_id)
    if receipt is None:
        return None
    info, recorded_at = receipt
    expected = {
        "runtime_id": runtime.SERVER + "@" + model,
        "requested_model": model,
        "quote_hash": quote_hash,
        "state": "pending",
        "generation_id": None,
        "confirmed_model": None,
        "confirmed_provider": None,
        "reported_usd": None,
    }
    if any(key not in info or info[key] != value for key, value in expected.items()):
        return None
    delay = _provider_retry_delay(info.get("http_error"))
    if delay is None or time.time() < recorded_at + delay:
        return None
    reserved = info.get("reserved_usd")
    if not isinstance(reserved, str) or reserved != info.get("estimated_usd"):
        return None
    try:
        amount = Decimal(reserved)
    except InvalidOperation:
        return None
    return reserved if amount.is_finite() and amount >= 0 else None


def _usage_counts(usage, *, include_details=True):
    def counts(values, keys):
        return {
            k: v for k, v in values.items() if k in keys and type(v) is int and v >= 0
        }

    result = counts(usage, ("prompt_tokens", "completion_tokens", "total_tokens"))
    if not include_details:
        return result
    for field, key in (
        ("prompt_tokens_details", "cached_tokens"),
        ("completion_tokens_details", "reasoning_tokens"),
    ):
        details = usage.get(field)
        if isinstance(details, dict) and (values := counts(details, (key,))):
            result[field] = values
    return result


class IsolatedNotSent(HTTPException):
    """Known preflight failure. No provider request was attempted."""

    openrouter_not_sent = True


async def execute_isolated(
    *,
    model: str,
    user: str,
    max_tokens: int,
    temperature: float,
    request_id: str,
    campaign_id: str,
    quote_hash: str,
) -> dict[str, Any]:
    await asyncio.sleep(0)
    turn: dict[str, Any] = {}
    try:
        if (
            not re.fullmatch("[0-9a-f]{32}", request_id)
            or not 0 < len(campaign_id) <= 256
        ):
            raise HTTPException(400, "openrouter_request_invalid")
        turn = _isolated_turn(
            model, user, max_tokens, temperature, request_id, campaign_id
        )
        _validate_hash(turn, quote_hash)
        state = _state(turn)
        started = time.monotonic()
        async with aclosing(_execute(None, turn, state)) as events:
            # Drain the stream to settle the reservation before returning the receipt.
            async for _ in events:
                continue
    except HTTPException as exc:
        reserved = turn.get("reservation_created")
        if not reserved and exc.detail != "openrouter_reservation_unknown":
            raise IsolatedNotSent(exc.status_code, exc.detail) from exc
        raise
    except (httpx.HTTPError, TimeoutError) as exc:
        raise HTTPException(502, "openrouter_transport_failed") from exc
    if state["actual"] is None:
        raise HTTPException(502, "openrouter_unsettled")
    return {
        "text": "".join(state["chunks"]),
        "model": model,
        "provider": turn["payload"]["provider"]["order"][0],
        "confirmed_model": state["metadata"]["confirmed_model"],
        "confirmed_provider": state["metadata"]["confirmed_provider"],
        "receipt_id": request_id,
        "cost_usd": str(state["actual"]),
        "usage": _usage_counts(state["usage"]),
        "finish_reason": state["metadata"].get("finish_reason"),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
