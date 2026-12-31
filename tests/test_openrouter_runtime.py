"""Provider-boundary regressions run without a real provider or private package."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from venom_core.api.schemas.llm_simple import SimpleChatRequest
from venom_core.config import SETTINGS
from venom_core.services import openrouter_chat as chat
from venom_core.services import openrouter_runtime as rt


@pytest.fixture
def configured(tmp_path, monkeypatch):
    from venom_core.services import remote_provider_control

    monkeypatch.setattr(
        remote_provider_control, "_STATE", tmp_path / "provider-control.json"
    )
    prices = SimpleNamespace(
        input_per_million=Decimal("0.3"),
        output_per_million=Decimal("1.5"),
        request=Decimal("0"),
        estimate=Mock(return_value=Decimal("0.001")),
    )
    ledger = Mock()

    class ExecutionBoundary:
        # Boundary stub only: lifecycle semantics are tested with the real wheel.
        def __init__(self, ledger, request_id, conversation_id, amount, **limits):
            self.reserve = lambda: ledger.reserve(
                request_id, conversation_id, amount, **limits
            )
            self.settle = lambda actual: ledger.settle(request_id, actual)
            self.pending = lambda: ledger.settle(request_id, None)

    core = SimpleNamespace(
        Execution=ExecutionBoundary,
        strict_prices=Mock(return_value=prices),
        decimal_amount=lambda v, *_: Decimal(v),
        BudgetLedger=Mock(return_value=ledger),
        ModelSpec=lambda model_id, *args: SimpleNamespace(model_id=model_id),
        ChatRequest=lambda **v: SimpleNamespace(**v),
        build_chat_payload=lambda r: {
            "model": r.model.model_id,
            "messages": r.messages,
            "max_tokens": r.max_tokens,
            "temperature": r.temperature,
            "stream": True,
        },
        SSEDecoder=Mock(),
        usage_cost=lambda u: Decimal(u["cost"]) if "cost" in u else None,
    )
    monkeypatch.setattr(rt, "library", lambda: core)
    monkeypatch.setattr(rt, "_STATE", tmp_path / "state")
    catalog = tmp_path / "catalog.json"
    row = {
        "id": "vendor/test",
        "provider_endpoint": "test-provider",
        "context_length": 8192,
        "max_output_tokens": 1024,
        "pricing": {"prompt": "0.0000003", "completion": "0.0000015", "request": "0"},
    }
    catalog.write_text(
        json.dumps(
            {"pricing_as_of": datetime.now(timezone.utc).isoformat(), "models": [row]}
        )
    )
    for k, v in {
        "OPENROUTER_ENABLED": True,
        "AI_MODE": "CLOUD",
        "SENSITIVE_DATA_LOCAL_ONLY": False,
        "OPENROUTER_API_KEY": "test-secret",
        "OPENROUTER_MODELS_FILE": str(catalog),
        "OPENROUTER_MESSAGE_LIMIT_USD": "0.01",
        "OPENROUTER_CONVERSATION_LIMIT_USD": "0.1",
        "OPENROUTER_DAILY_LIMIT_USD": "1",
    }.items():
        monkeypatch.setattr(SETTINGS, k, v)

    @asynccontextmanager
    async def admitted(**kwargs):
        yield None

    monkeypatch.setattr(chat, "runtime_request_guard", admitted)
    monkeypatch.setattr(chat, "_ACTIVE", asyncio.Lock())
    rt.select_model("vendor/test")
    return core, ledger, catalog


def request():
    runtime = rt.runtime_override()
    return SimpleChatRequest(
        content="Hello",
        model=runtime.model_name,
        session_id="session",
        expected_runtime_id=runtime.runtime_id,
        expected_config_hash=runtime.config_hash,
    )


def authorized_request():
    value = request()
    value.expected_quote_hash = chat.quote(value)["quote_hash"]
    return value


def test_quote_is_offline_unreserved_and_bound_to_content(configured):
    core, ledger, _ = configured
    value = authorized_request()
    quote = chat.quote(value)
    assert quote["estimated_usd"] == "0.001"
    assert quote["reserved_usd"] == "0"
    ledger.reserve.assert_not_called()
    value.content = "changed"
    operation_under_test = chat.response(value)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(operation_under_test)
    assert exc.value.status_code == 409


@pytest.mark.parametrize(
    "field,value",
    [
        ("OPENROUTER_ENABLED", False),
        ("AI_MODE", "LOCAL"),
        ("SENSITIVE_DATA_LOCAL_ONLY", True),
        ("OPENROUTER_API_KEY", ""),
        ("OPENROUTER_DAILY_LIMIT_USD", "0"),
    ],
)
def test_policy_denies_before_reservation(configured, monkeypatch, field, value):
    _, ledger, _ = configured
    item = request()
    monkeypatch.setattr(SETTINGS, field, value)
    with pytest.raises(HTTPException):
        chat.prepare(item)
    ledger.reserve.assert_not_called()


def test_status_never_claims_authentication_or_returns_key(configured):
    value = rt.status()
    assert value["authenticated"] is None
    assert value["available"] is True
    assert "test-secret" not in json.dumps(value)


def test_config_change_invalidates_captured_identity(configured, monkeypatch):
    item = request()
    monkeypatch.setattr(SETTINGS, "OPENROUTER_MESSAGE_LIMIT_USD", "0.02")
    with pytest.raises(HTTPException) as exc:
        chat.prepare(item)
    assert exc.value.status_code == 409


@pytest.mark.parametrize(
    "change",
    [
        {"model": "not-approved"},
        {"expected_runtime_id": None},
        {"expected_config_hash": None},
        {"session_id": None},
        {"tools": []},
        {"max_tokens": 2000},
        {"content": "x" * 9000},
    ],
)
def test_invalid_request_fails_before_reservation(configured, change):
    _, ledger, _ = configured
    item = request().model_copy(update=change)
    with pytest.raises(HTTPException):
        chat.prepare(item)
    ledger.reserve.assert_not_called()


def test_zdr_is_optional_by_default(configured):
    """Keep omitted or disabled ZDR compatible with an existing main model selection."""
    provider = chat.prepare(request())["payload"]["provider"]
    assert "zdr" not in provider
    assert provider["data_collection"] == "deny"


@pytest.mark.parametrize("explicit_false", [False, True])
def test_default_zdr_keeps_existing_main_selection_usable(
    configured, monkeypatch, explicit_false
):
    """Adding an unused policy must not invalidate a working main selection."""
    _, ledger, path = configured
    if explicit_false:
        data = json.loads(path.read_text())
        data["models"][0]["zdr_required"] = False
        path.write_text(json.dumps(data))
    stamp, rows = rt.configured_catalog()
    old_row = {k: v for k, v in rows[0].items() if k != "zdr_required"}
    with monkeypatch.context() as legacy:
        legacy.setattr(rt, "configured_catalog", lambda: (stamp, [old_row]))
        previous_hash = rt.config_hash("vendor/test")
    rt.save_selection({"model": "vendor/test", "config_hash": previous_hash})
    assert rt.assert_identity(request())["id"] == "vendor/test"
    assert "zdr" not in chat.prepare(request())["payload"]["provider"]
    ledger.reserve.assert_not_called()


@pytest.mark.parametrize("zdr_required", [False, True])
def test_catalog_controls_optional_zdr(configured, zdr_required):
    """Preserve the selected ZDR policy and price cap in provider routing parameters."""
    _, ledger, path = configured
    old_request = request()
    data = json.loads(path.read_text())
    data["models"][0]["zdr_required"] = zdr_required
    path.write_text(json.dumps(data))
    if zdr_required:
        with pytest.raises(HTTPException) as changed:
            chat.prepare(old_request)
        assert changed.value.status_code == 409
    rt.select_model("vendor/test")
    provider = chat.prepare(request())["payload"]["provider"]
    assert provider.get("zdr", False) is zdr_required
    assert ("zdr" in provider) is zdr_required
    assert provider["data_collection"] == "deny"
    assert provider["max_price"] == {"prompt": 0.3, "completion": 1.5, "request": 0.0}
    ledger.reserve.assert_not_called()


@pytest.mark.parametrize("zdr_required", ["false", 1, None])
def test_invalid_zdr_policy_rejected_before_reservation(configured, zdr_required):
    """Reject non-boolean ZDR values before reserving any request budget."""
    _, ledger, path = configured
    data = json.loads(path.read_text())
    data["models"][0]["zdr_required"] = zdr_required
    path.write_text(json.dumps(data))
    with pytest.raises(HTTPException) as invalid:
        rt.configured_catalog()
    assert invalid.value.status_code == 503
    ledger.reserve.assert_not_called()


def test_stale_and_duplicate_catalog_rejected(configured):
    _, _, path = configured
    data = json.loads(path.read_text())
    data["pricing_as_of"] = "2000-01-01T00:00:00+00:00"
    path.write_text(json.dumps(data))
    with pytest.raises(HTTPException):
        rt.configured_catalog()
    data["pricing_as_of"] = datetime.now(timezone.utc).isoformat()
    data["models"] *= 2
    path.write_text(json.dumps(data))
    with pytest.raises(HTTPException):
        rt.configured_catalog()


class Decoder:
    def __init__(self, kind):
        self.kind = kind

    def feed(self, data):
        if self.kind == "error":
            return [{"type": "error", "code": "hidden"}]
        values = [
            {
                "type": "metadata",
                "model": "vendor/test",
                "generation_id": "gen-1",
                "provider": "test-provider",
            },
            {"type": "text", "text": "Hello"},
        ]
        if self.kind == "settled":
            values.append(
                {
                    "type": "usage",
                    "usage": {
                        "prompt_tokens": 2,
                        "completion_tokens": 1,
                        "cost": "0.0001",
                    },
                }
            )
        if self.kind != "incomplete":
            values.append({"type": "done"})
        return values

    def finish(self):
        return []


def consume(value):
    async def run():
        response = await chat.response(value)
        return "".join([chunk async for chunk in response.body_iterator])

    return asyncio.run(run())


@pytest.mark.parametrize(
    "kind", ["settled", "pending", "error", "incomplete", "http_error"]
)
def test_single_post_and_settlement_semantics(configured, monkeypatch, kind):
    core, ledger, _ = configured
    core.SSEDecoder = lambda: Decoder(kind)
    calls = []

    def endpoint(req):
        calls.append(req)
        return httpx.Response(429 if kind == "http_error" else 200, content=b"fixture")

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    value = authorized_request()
    body = consume(value)
    assert len(calls) == 1
    assert calls[0].url == rt.ENDPOINT
    assert calls[0].headers["Authorization"] == "Bearer test-secret"
    payload = json.loads(calls[0].content)
    assert payload["provider"]["allow_fallbacks"] is False
    assert payload["provider"]["max_price"] == {
        "prompt": 0.3,
        "completion": 1.5,
        "request": 0.0,
    }
    ledger.reserve.assert_called_once()
    if kind == "settled":
        ledger.settle.assert_called_once_with(
            ledger.reserve.call_args.args[0], Decimal("0.0001")
        )
        assert "event: done" in body
        assert '"reported_usd": "0.0001"' in body
    else:
        ledger.settle.assert_called_once_with(ledger.reserve.call_args.args[0], None)
        assert '"state": "pending"' in body
    if kind in {"error", "incomplete", "http_error"}:
        assert "event: done" not in body
    assert "test-secret" not in body


def test_busy_request_has_no_reservation(configured):
    _, ledger, _ = configured

    async def run():
        async with chat._ACTIVE:
            input_under_test = request()
            with pytest.raises(HTTPException):
                await chat.response(input_under_test)

    asyncio.run(run())
    ledger.reserve.assert_not_called()


def test_never_started_generator_does_not_reserve(configured):
    _, ledger, _ = configured
    asyncio.run(chat.response(authorized_request()))
    ledger.reserve.assert_not_called()


def test_ledger_rejection_prevents_post(configured, monkeypatch):
    _, ledger, _ = configured
    ledger.reserve.side_effect = ValueError("budget_exceeded")
    client = Mock()
    monkeypatch.setattr(chat, "client_factory", client)
    body = consume(authorized_request())
    assert "openrouter_budget_exceeded" in body
    client.assert_not_called()
    ledger.settle.assert_not_called()


def test_selection_corruption_cannot_fall_back_local(configured):
    (rt._STATE / "selection.json").write_text("invalid")
    assert rt.runtime_override().provider == "openrouter"
    input_under_test = request()
    with pytest.raises(HTTPException):
        chat.prepare(input_under_test)


def test_missing_library_is_actionable(monkeypatch):
    def missing(name):
        raise ImportError("hidden")

    monkeypatch.setattr(rt.importlib, "import_module", missing)
    # Use original implementation captured before fixture patching.
    with pytest.raises(HTTPException) as exc:
        rt.library()
    assert exc.value.detail == "openrouter_library_unavailable"


def test_direct_only_guard(configured):
    from venom_core.services.runtime_switch_gate import assert_runtime_request_allowed

    with pytest.raises(HTTPException) as exc:
        assert_runtime_request_allowed(request_kind="normal")
    assert exc.value.detail == "openrouter_direct_only"


def test_quote_route(configured):
    from venom_core.api.routes.openrouter import router
    from venom_core.api.routes.system_config import require_localhost_request

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[require_localhost_request] = lambda: None
    with TestClient(app) as client:
        assert client.get("/api/v1/openrouter/status").status_code == 200
        assert (
            client.post(
                "/api/v1/openrouter/quote", json=request().model_dump()
            ).status_code
            == 200
        )


def test_zero_price_is_not_proof_of_reported_zero_cost(configured, monkeypatch):
    core, ledger, _ = configured
    core.strict_prices.return_value.estimate.return_value = Decimal("0")
    core.SSEDecoder = lambda: Decoder("pending")
    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=b"fixture")
            ),
            **kw,
        ),
    )
    body = consume(authorized_request())
    assert '"reported_usd": null' in body
    assert '"state": "pending"' in body
    ledger.settle.assert_called_once_with(ledger.reserve.call_args.args[0], None)


def test_credential_bridge_private_atomic_and_no_escape(tmp_path):
    from scripts.openrouter_credential_bridge import store_credential

    root = tmp_path / "repo"
    destination = root / ".venom_runtime/openrouter/credential"
    secret = "sk-or-v1-" + ("a" * 32)
    store_credential(root, destination, secret)
    assert destination.read_text() == secret
    assert destination.stat().st_mode & 0o777 == 0o600
    assert destination.parent.stat().st_mode & 0o777 == 0o700
    with pytest.raises(ValueError):
        store_credential(root, tmp_path / "outside", secret)
    with pytest.raises(ValueError):
        store_credential(root, destination, "bad\nsecret")
    assert destination.read_text() == secret


def test_credential_file_permissions_and_missing_key(tmp_path, monkeypatch):
    monkeypatch.setattr(SETTINGS, "OPENROUTER_API_KEY", "")
    file = tmp_path / "credential"
    monkeypatch.setattr(SETTINGS, "OPENROUTER_CREDENTIAL_FILE", str(file))
    assert rt.credential() == ""
    file.write_text("test")
    file.chmod(0o644)
    assert rt.credential() == ""
    file.chmod(0o600)
    assert rt.credential() == "test"


def test_release_gate_rejects_different_artifact_and_peer(tmp_path):
    import hashlib

    from scripts.qualify_openrouter_local import verify_artifact

    wheel = tmp_path / "agent_execution_core-0.2.1-py3-none-any.whl"
    wheel.write_bytes(b"fixture")
    receipt = {
        "package": "agent-execution-core",
        "version": "0.2.1",
        "wheel": wheel.name,
        "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "source_commit": "a" * 40,
    }
    peer = {
        "receipt": receipt,
        "environment": "windows-host",
        "consumer_head": "b" * 40,
        "groups": [
            {"group": "library", "returncode": 0},
            {"group": "orchestration", "returncode": 0},
        ],
    }
    verify_artifact(wheel, receipt, peer)
    with pytest.raises(ValueError, match="unexpected_package"):
        verify_artifact(wheel, {**receipt, "version": "9"}, peer)
    input_under_test = dict(peer, receipt={**receipt, "source_commit": "bad"})
    with pytest.raises(ValueError, match="source_commit_invalid"):
        verify_artifact(wheel, {**receipt, "source_commit": "bad"}, input_under_test)
    input_under_test = dict(peer, groups=[])
    with pytest.raises(ValueError, match="peer_receipt_missing_or_mismatched"):
        verify_artifact(wheel, receipt, input_under_test)
    input_under_test = dict(
        peer,
        groups=[
            {"group": "library", "returncode": 1},
            {"group": "orchestration", "returncode": 0},
        ],
    )
    with pytest.raises(ValueError, match="peer_checks_failed"):
        verify_artifact(wheel, receipt, input_under_test)
    wheel.write_bytes(b"changed")
    with pytest.raises(ValueError, match="wheel_identity_mismatch"):
        verify_artifact(wheel, receipt, peer)


def test_cancelled_turn_retains_provider_identity_without_text(configured, monkeypatch):
    core, _, _ = configured
    core.SSEDecoder = lambda: Decoder("pending")
    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=b"fixture")
            ),
            **kw,
        ),
    )

    async def run():
        response = await chat.response(authorized_request())
        iterator = response.body_iterator
        await anext(iterator)
        await anext(iterator)
        await anext(iterator)
        await iterator.aclose()

    asyncio.run(run())
    receipt = json.loads(next((rt._STATE / "requests").glob("*.json")).read_text())
    assert receipt["generation_id"] == "gen-1"
    assert receipt["requested_model"] == "vendor/test"
    assert receipt["state"] == "pending"
    assert "test-secret" not in json.dumps(receipt)
    assert "Hello" not in json.dumps(receipt)


def test_explicit_free_variant_retains_requested_identity(configured, monkeypatch):
    core, _, path = configured
    raw = json.loads(path.read_text())
    raw["models"][0]["id"] = "vendor/test:free"
    path.write_text(json.dumps(raw))
    rt.select_model("vendor/test:free")
    core.SSEDecoder = lambda: Decoder("pending")
    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, content=b"fixture")
            ),
            **kw,
        ),
    )
    body = consume(authorized_request())
    assert "event: done" in body
    assert '"requested_model": "vendor/test:free"' in body
    assert '"confirmed_model": "vendor/test"' in body


def test_free_variant_conversation_namespace_cannot_collide(configured):
    _, _, path = configured
    first = request()
    first.session_id = "free:session"
    one = chat.prepare(first)["conversation"]
    raw = json.loads(path.read_text())
    raw["models"][0]["id"] = "vendor/test:free"
    path.write_text(json.dumps(raw))
    rt.select_model("vendor/test:free")
    second = request()
    second.session_id = "session"
    turn = chat.prepare(second)
    assert one != turn["conversation"]
    assert turn["payload"]["provider"]["max_price"] == {
        "prompt": 0,
        "completion": 0,
        "request": 0,
    }


def test_wheel_qualification_excludes_live_credential_sources(tmp_path, monkeypatch):
    from scripts.qualify_openrouter_local import qualification_environment

    monkeypatch.setenv("OPENROUTER_API_KEY", "live-secret")
    monkeypatch.setenv("OPENROUTER_CREDENTIAL_FILE", str(tmp_path / "private-key"))
    monkeypatch.setenv("VAST_API_KEY", "live-vast-secret")
    monkeypatch.setenv("ENV_FILE", str(tmp_path / ".env.dev"))
    monkeypatch.setenv("QUALIFICATION_MARKER", "retained")
    env = qualification_environment(tmp_path / "installed", tmp_path)
    assert env["OPENROUTER_API_KEY"] == ""
    assert "OPENROUTER_CREDENTIAL_FILE" not in env
    assert "VAST_API_KEY" not in env
    assert env["ENV_FILE"] == os.devnull
    assert env["QUALIFICATION_MARKER"] == "retained"


@pytest.mark.asyncio
async def test_cancel_before_quote_capture_does_not_prepare_or_reserve(monkeypatch):
    from unittest.mock import Mock

    from venom_core.services import openrouter_chat

    prepare = Mock(side_effect=AssertionError("cancelled operation must not prepare"))
    monkeypatch.setattr(openrouter_chat, "prepare", prepare)
    operation = asyncio.create_task(openrouter_chat.response(SimpleNamespace()))
    asyncio.get_running_loop().call_soon(operation.cancel)
    with pytest.raises(asyncio.CancelledError):
        await operation
    prepare.assert_not_called()


def test_document_reference_is_included_in_quote_payload_and_conservative_cost(
    configured, tmp_path, monkeypatch
):
    from venom_core.services import chat_material_payload as materials
    from venom_core.services.chat_materials import MaterialStore

    core, ledger, _ = configured
    store = MaterialStore(tmp_path / "materials")
    monkeypatch.setattr(materials, "MaterialStore", lambda: store)
    item = store.save(
        "session", "context.txt", "text/plain", b"context expands the billable input"
    )
    value = request()
    before = chat.prepare(value)
    value.material_ids = [item.id]
    after = chat.prepare(value)
    assert (
        "context expands the billable input"
        in after["payload"]["messages"][-1]["content"]
    )
    assert after["input_bound"] > before["input_bound"]
    assert chat.quote_hash(after) != chat.quote_hash(before)
    assert "material_ids" not in after["payload"]["messages"][-1]
    ledger.reserve.assert_not_called()
    prices = core.strict_prices.return_value
    assert prices.estimate.call_args.args == (
        after["input_bound"],
        after["payload"]["max_tokens"],
    )


def _isolated_args():
    return dict(model="vendor/test", user="  raw W1\n", max_tokens=192, temperature=0.0)


def _dispatch(args, quote):
    return asyncio.run(
        chat.execute_isolated(
            **args,
            request_id="f" * 32,
            campaign_id="campaign",
            quote_hash=quote["quote_hash"],
        )
    )


@pytest.mark.parametrize("change", ["user", "policy", "budget", "limit", "model"])
def test_isolated_rejects_before_dispatch(configured, monkeypatch, change, tmp_path):
    from venom_core.services.runtime_admission import RuntimeAdmission

    _, ledger, _ = configured
    admission = RuntimeAdmission(tmp_path / "admission.sqlite3", enabled=True)

    @asynccontextmanager
    async def guard(**kwargs):
        with admission.operation(kind=kwargs["request_kind"]):
            yield

    monkeypatch.setattr(chat, "runtime_request_guard", guard)
    _, ledger, _ = configured
    args = _isolated_args()
    quote = chat.quote_isolated(**args)
    if change == "policy":
        monkeypatch.setattr(SETTINGS, "AI_MODE", "LOCAL")
    elif change == "budget":
        ledger.reserve.side_effect = ValueError("budget_exceeded")
    elif change == "limit":
        args["max_tokens"] = 1025
    else:
        args[change] = "changed"
    monkeypatch.setattr(chat, "client_factory", Mock(side_effect=AssertionError))
    with pytest.raises(chat.IsolatedNotSent):
        _dispatch(args, quote)
    chat.client_factory.assert_not_called()
    assert admission.snapshot()["status"] == "available"


@pytest.mark.parametrize(
    "failure", ["provider", "model", "missing", "cancel", "cost", "network", None]
)
def test_isolated_preserves_payload_and_receipts(configured, monkeypatch, failure):
    core, ledger, _ = configured
    from venom_core.services import remote_provider_control, vast_chat_runtime

    rt.clear_selection()
    monkeypatch.setattr(vast_chat_runtime, "selection", lambda: {"model": "offline"})
    enabled = remote_provider_control.enabled
    monkeypatch.setattr(
        remote_provider_control,
        "enabled",
        lambda server, *args, **kwargs: (
            server != vast_chat_runtime.SERVER and enabled(server, *args, **kwargs)
        ),
    )
    monkeypatch.setattr(SETTINGS, "SIMPLE_MODE_SYSTEM_PROMPT", "never in isolated call")
    args = _isolated_args()
    quote = chat.quote_isolated(**args)
    calls = []

    def endpoint(request):
        calls.append(json.loads(request.content))
        if failure == "network":
            raise httpx.ReadTimeout("mock")
        if failure == "cancel":
            raise asyncio.CancelledError
        return httpx.Response(200, content=b"test")

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    metadata = {"type": "metadata", "model": "vendor/test", "provider": "Test-Provider"}
    if failure in ("model", "provider"):
        metadata[failure] = "other"
    if failure == "missing":
        metadata.pop("provider")
    usage = {
        "completion_tokens": 3,
        "completion_tokens_details": {"reasoning_tokens": 2, "ignore": "private"},
    }
    if failure != "cost":
        usage["cost"] = "0.0001"
    decoder = core.SSEDecoder.return_value
    decoder.feed.return_value = [
        metadata,
        {"type": "text", "text": "ok"},
        {"type": "usage", "usage": usage},
        {"type": "done"},
    ]
    decoder.finish.return_value = []
    if failure:
        error = {
            "cancel": asyncio.CancelledError,
            "cost": HTTPException,
            "network": HTTPException,
        }.get(failure, ValueError)
        with pytest.raises(error) as exc:
            _dispatch(args, quote)
        assert not getattr(exc.value, "openrouter_not_sent", False)
    else:
        result = _dispatch(args, quote)
        assert result["text"] == "ok"
        assert result["provider"] == quote["provider"]
        assert result["usage"]["completion_tokens_details"] == {"reasoning_tokens": 2}
        assert result["cost_usd"] == "0.0001"
    ledger.reserve.assert_called_once()
    ledger.settle.assert_called_once_with(
        "f" * 32, None if failure else Decimal("0.0001")
    )
    assert rt.selection() is None
    assert len(calls) == 1
    assert calls[0]["messages"] == [{"role": "user", "content": args["user"]}]
    assert not calls[0]["provider"]["allow_fallbacks"]
    receipt = (rt._STATE / "requests" / ("f" * 32 + ".json")).read_text()
    assert "raw W1" not in receipt
    assert json.loads(receipt)["state"] == ("pending" if failure else "settled")


def test_isolated_google_route_alias():
    turn = {
        "isolated": True,
        "model": "google/gemma-4-31b-it:free",
        "payload": {"provider": {"order": ["google-ai-studio"]}},
    }
    state = chat._state(turn)
    chat._apply_metadata({"provider": "Google AI Studio"}, turn, state)
    assert state["metadata"]["confirmed_provider"] == "Google AI Studio"
    with pytest.raises(ValueError, match="provider_mismatch"):
        chat._apply_metadata({"provider": "Google Vertex"}, turn, state)
    turn["payload"]["provider"]["order"] = ["amazon-bedrock/us-east-2"]
    chat._apply_metadata({"provider": "Amazon Bedrock"}, turn, state)
    with pytest.raises(ValueError, match="provider_mismatch"):
        chat._apply_metadata({"provider": "DeepInfra"}, turn, state)
    turn["payload"]["provider"]["order"] = ["deepinfra/fp8/flex"]
    chat._apply_metadata({"provider": "DeepInfra"}, turn, state)
    turn["payload"]["provider"]["order"] = ["deepinfra/fp8"]
    chat._apply_metadata({"provider": "DeepInfra"}, turn, state)
    with pytest.raises(ValueError, match="provider_mismatch"):
        chat._apply_metadata({"provider": "DeepInfraOther"}, turn, state)


@pytest.mark.parametrize("status, rejected", [(404, True), (429, False), (503, False)])
def test_upstream_rejection_evidence(configured, monkeypatch, status, rejected):
    core, _, _ = configured
    core.SSEDecoder = lambda: Decoder("error")
    transport = httpx.MockTransport(lambda req: httpx.Response(status))
    monkeypatch.setattr(
        chat, "client_factory", lambda **kw: httpx.AsyncClient(transport=transport)
    )

    async def timeout(response):
        raise TimeoutError

    monkeypatch.setattr(chat, "_http_diagnostic", timeout)

    async def check():
        turn = {"core": core, "credential": "test", "payload": {}}
        with pytest.raises(HTTPException) as exc:
            await anext(chat._upstream(turn, {}))
        assert exc.value.detail == f"openrouter_http_{status}"
        assert isinstance(exc.value, chat.RuntimeOperationRejection) is rejected

    asyncio.run(check())


def test_lower_isolated_limit_keeps_direct_budget(configured):
    core, _, catalog = configured
    data = json.loads(catalog.read_text())
    row = dict(data["models"][0], isolated_output_limit=128)
    validated = rt._catalog_row(row, data["pricing_as_of"], core)
    assert validated["isolated_output_limit"] == 128
    assert validated["max_output_tokens"] == 1024


@pytest.mark.asyncio
async def test_http_headers_survive_caller_cancellation_and_short_deadline(monkeypatch):
    async def cancel(response):
        raise asyncio.CancelledError

    monkeypatch.setattr(chat, "_http_diagnostic", cancel)
    response = httpx.Response(404)
    state = {}
    deadline = asyncio.get_running_loop().time() + 90
    with pytest.raises(asyncio.CancelledError):
        await chat._check_response(response, state, deadline)
    assert state["http_error"] == {"http_status": 404}
    now = asyncio.get_running_loop().time()
    with pytest.raises(chat._UpstreamRejection):
        await chat._check_response(response, {}, now)


@pytest.mark.asyncio
async def test_rate_limit_survives_deadline_during_client_close(
    configured, monkeypatch
):
    core, _, _ = configured
    state = {}
    turn = {"core": core, "credential": "test", "payload": {}}

    class SlowClose(httpx.AsyncClient):
        async def __aexit__(self, *args):
            await super().__aexit__(*args)
            await asyncio.sleep(5)

    def rejected(request):
        return httpx.Response(
            429,
            headers={"Retry-After": "9"},
            json={"error": {"message": "temporarily rate-limited"}},
        )

    monkeypatch.setattr(
        chat,
        "client_factory",
        lambda **kw: SlowClose(transport=httpx.MockTransport(rejected)),
    )
    monkeypatch.setattr(chat, "_UPSTREAM_SECONDS", 0.3)
    upstream = chat._upstream(turn, state)
    with pytest.raises(chat._UpstreamRejection) as exc:
        await anext(upstream)
    assert exc.value.detail == "openrouter_http_429"
    assert state["http_error"]["category"] == "provider_rate_limit"


def test_http_diagnostic_excludes_raw_provider_data():
    response = httpx.Response(
        429,
        headers={"Retry-After": "45"},
        json={"error": {"message": "secret temporarily rate-limited"}},
    )
    assert asyncio.run(chat._http_diagnostic(response)) == {
        "http_status": 429,
        "category": "provider_rate_limit",
        "retry_after_seconds": 45,
    }


@pytest.mark.parametrize(
    "failure",
    [
        "no_delay",
        "unknown",
        "generation",
        "proxy",
        "html",
        "code",
        "different_status",
        None,
    ],
)
def test_provider_rate_limit_preserves_accounting_and_admission(
    configured, monkeypatch, tmp_path, failure
):
    from venom_core.services.runtime_admission import RuntimeAdmission

    _, ledger, _ = configured
    admission = RuntimeAdmission(tmp_path / "admission.sqlite3", enabled=True)

    @asynccontextmanager
    async def guard(**kwargs):
        with admission.operation(kind=kwargs["request_kind"]):
            yield

    monkeypatch.setattr(chat, "runtime_request_guard", guard)
    args = _isolated_args()
    quote = chat.quote_isolated(**args)
    message = "temporarily rate-limited"
    packet = {"error": {"message": "unknown" if failure == "unknown" else message}}
    if failure == "generation":
        packet["id"] = "gen-1"
    if failure == "proxy":
        packet = {"body": message}
    if failure == "code":
        packet["error"]["code"] = 503
    if not failure:
        packet = {
            "error": {
                "code": 429,
                "message": "Provider returned error",
                "metadata": {"raw": message},
            }
        }
    body = message if failure == "html" else json.dumps(packet)
    headers = {} if failure == "no_delay" else {"Retry-After": "9"}
    status = 503 if failure == "different_status" else 429
    transport = httpx.MockTransport(
        lambda req: httpx.Response(status, content=body, headers=headers)
    )
    monkeypatch.setattr(
        chat, "client_factory", lambda **kw: httpx.AsyncClient(transport=transport)
    )
    with pytest.raises(HTTPException) as exc:
        _dispatch(args, quote)
    assert exc.value.detail == f"openrouter_http_{status}"
    assert not getattr(exc.value, "openrouter_not_sent", False)
    assert admission.snapshot()["status"] == ("quarantined" if failure else "available")
    rid = "f" * 32
    ledger.reserve.assert_called_once()
    ledger.settle.assert_called_once_with(rid, None)
    verify = dict(request_id=rid, model=args["model"], quote_hash=quote["quote_hash"])
    assert chat.verify_isolated_rate_limit(**verify) is None
    path = rt._STATE / "requests" / (rid + ".json")
    os.utime(path, (1, 1))
    value = chat.verify_isolated_rate_limit(**verify)
    assert value == (None if failure else quote["estimated_usd"])
    assert json.loads(path.read_text())["state"] == "pending"
    if failure:
        return
    for field in verify:
        assert chat.verify_isolated_rate_limit(**{**verify, field: "other"}) is None
    original = json.loads(path.read_text())
    for change in (
        {"generation_id": "id"},
        {"confirmed_provider": "vendor"},
        {"reported_usd": "0"},
        {"state": "settled"},
        {"reserved_usd": "0"},
        {"reserved_usd": "nan", "estimated_usd": "nan"},
        {"reserved_usd": "oops", "estimated_usd": "oops"},
    ):
        rt.save_request_receipt(rid, {**original, **change})
        os.utime(path, (1, 1))
        assert chat.verify_isolated_rate_limit(**verify) is None


def test_receipt_lookup_rejects_bad_data(configured):
    rid = "e" * 32
    path = rt._STATE / "requests" / (rid + ".json")
    assert rt.read_request_receipt(rid) is None
    path.parent.mkdir(exist_ok=True)
    for payload in ("not json", "[]", "{}", "x" * 65537):
        path.write_text(payload)
        assert rt.read_request_receipt(rid) is None
    link = path.with_name("b" * 32 + ".json")
    link.symlink_to(path)
    assert rt.read_request_receipt("b" * 32) is None
