"""Model discovery and durable multi-model connections, using metadata fixtures."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from venom_core.api.routes import openrouter as routes
from venom_core.services import openrouter_model_catalog as catalog
from venom_core.services import openrouter_runtime as rt

_REAL_GET = catalog._get


def row(name="vendor/a", *, tools=True):
    return {
        "id": name,
        "name": name,
        "context_length": 8192,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["tools"] if tools else [],
        "pricing": {"prompt": "0.000001", "completion": "0.000002", "request": "0"},
    }


def endpoint():
    return {
        "endpoints": [
            {
                "status": 0,
                "tag": "fixed-provider",
                "context_length": 8192,
                "max_completion_tokens": 1024,
                "supported_parameters": ["temperature", "max_tokens"],
                "pricing": {
                    "prompt": "0.000001",
                    "completion": "0.000002",
                    "request": "0",
                },
            }
        ]
    }


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "_STATE", tmp_path / "state")
    monkeypatch.setattr(
        rt.SETTINGS, "OPENROUTER_MODELS_FILE", str(tmp_path / "legacy.json")
    )
    monkeypatch.setattr(rt, "is_enabled", lambda: True)
    monkeypatch.setattr(rt, "cloud_allowed", lambda: True)
    monkeypatch.setattr(rt, "credential", lambda: "fixture-only-secret")
    monkeypatch.setattr(catalog, "_CACHE", {})
    monkeypatch.setattr(catalog, "_CACHE_LOCK", asyncio.Lock())

    def prices(raw):
        for key in ["prompt", "completion", "request"]:
            if raw.get(key) is None:
                raise ValueError("pricing_unknown")
            if Decimal(raw[key]) < 0:
                raise ValueError("negative")
        a, b, c = (
            Decimal(raw["prompt"]) * 1000000,
            Decimal(raw["completion"]) * 1000000,
            Decimal(raw["request"]),
        )
        return SimpleNamespace(
            input_per_million=a,
            output_per_million=b,
            request=c,
            estimate=lambda i, o: (a * i + b * o) / 1000000 + c,
        )

    monkeypatch.setattr(
        rt,
        "library",
        lambda: SimpleNamespace(
            strict_prices=prices, decimal_amount=lambda v, *args: Decimal(str(v))
        ),
    )
    for key in [
        "OPENROUTER_MESSAGE_LIMIT_USD",
        "OPENROUTER_CONVERSATION_LIMIT_USD",
        "OPENROUTER_DAILY_LIMIT_USD",
    ]:
        monkeypatch.setattr(rt.SETTINGS, key, "1")

    async def metadata(path, params=None):
        return (
            [row("vendor/a"), row("vendor/b"), row("vendor/c", tools=False)]
            if path == "/models"
            else endpoint()
        )

    mock = AsyncMock(side_effect=metadata)
    monkeypatch.setattr(catalog, "_get", mock)
    return mock


@pytest.mark.asyncio
async def test_multiple_connections_survive_reopen_and_keep_selected_hash(state):
    await catalog.connect("vendor/a")
    rt.select_model("vendor/a")
    identity = rt.selection()
    digest = rt.config_hash("vendor/a")
    await catalog.connect("vendor/b")
    assert catalog.connected()["count"] == 2
    assert rt.config_hash("vendor/a") == digest
    assert rt.selection() == identity
    assert {x["id"] for x in rt.target_payload()["models"]} == {"vendor/a", "vendor/b"}
    assert len(json.loads(catalog._path().read_text())["models"]) == 2
    catalog.disconnect("vendor/b")
    assert rt.config_hash("vendor/a") == digest
    catalog.disconnect("vendor/a")
    assert catalog.connected()["count"] == 0
    assert rt.selection() == identity
    assert rt.configured_catalog()[1] == []
    input_under_test = SimpleNamespace(
        expected_runtime_id="openrouter@vendor/a",
        expected_config_hash=digest,
        model="vendor/a",
    )
    with pytest.raises(HTTPException):
        rt.assert_identity(input_under_test)


@pytest.mark.asyncio
async def test_migrates_legacy_once_and_last_disconnect_cannot_revive_it(state):
    legacy = {**row(), "provider_endpoint": "fixed-provider", "max_output_tokens": 256}
    path = rt.SETTINGS.OPENROUTER_MODELS_FILE
    from pathlib import Path

    Path(path).write_text(
        json.dumps(
            {
                "pricing_as_of": datetime.now(timezone.utc).isoformat(),
                "models": [legacy],
            }
        )
    )
    assert catalog.connected()["count"] == 1
    catalog.disconnect("vendor/a")
    assert catalog.connected()["models"] == []
    await catalog.connect("vendor/b")
    assert [x["id"] for x in catalog.connected()["models"]] == ["vendor/b"]


@pytest.mark.asyncio
async def test_stale_model_is_visible_but_cannot_become_fresh_by_adding_another(state):
    await catalog.connect("vendor/a")
    data = json.loads(catalog._path().read_text())
    data["models"][0]["pricing_as_of"] = (
        datetime.now(timezone.utc) - timedelta(days=2)
    ).isoformat()
    catalog._path().write_text(json.dumps(data))
    await catalog.connect("vendor/b")
    connected = {x["id"]: x for x in catalog.connected()["models"]}
    assert not connected["vendor/a"]["available"]
    assert connected["vendor/b"]["available"]
    assert [x["id"] for x in rt.configured_catalog()[1]] == ["vendor/b"]
    await catalog.connect("vendor/a")
    assert all(x["available"] for x in catalog.connected()["models"])


@pytest.mark.asyncio
async def test_search_profiles_query_pagination_and_category_only_upstream(state):
    first = await catalog.search(limit=1)
    assert first["total"] == 3
    assert first["next_offset"] == 1
    assert (await catalog.search(purpose="tasks"))["count"] == 2
    assert (await catalog.search(q="B"))["models"][0]["id"] == "vendor/b"
    assert (await catalog.search(offset=10))["models"] == []
    await catalog.search(purpose="programming")
    state.assert_called_with("/models", {"category": "programming"})


@pytest.mark.parametrize(
    "model",
    [
        "openrouter/auto",
        "openrouter/free",
        "vendor/latest",
        "vendor/a-latest",
        "vendor/a:unknown",
        "vendor/a bad",
        "",
    ],
)
@pytest.mark.asyncio
async def test_dynamic_or_invalid_identity_rejected_before_metadata(state, model):
    with pytest.raises(HTTPException):
        await catalog.connect(model)
    state.assert_not_called()


@pytest.mark.asyncio
async def test_missing_model_and_unknown_tariff_are_not_connectable(state):
    with pytest.raises(HTTPException) as failure:
        await catalog.connect("vendor/absent")
    assert failure.value.status_code == 404
    data = endpoint()
    del data["endpoints"][0]["pricing"]["completion"]
    state.side_effect = lambda path, params=None: [row()] if path == "/models" else data
    with pytest.raises(HTTPException) as failure:
        await catalog.connect("vendor/a")
    assert failure.value.detail == "openrouter_model_endpoint_unavailable"
    assert not catalog._path().exists()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"purpose": "other"},
        {"category": "other"},
        {"limit": 101},
        {"offset": -1},
        {"q": "x" * 121},
    ],
)
@pytest.mark.asyncio
async def test_invalid_search_inputs_do_not_contact_provider(state, kwargs):
    with pytest.raises(HTTPException):
        await catalog.search(**kwargs)
    state.assert_not_called()


@pytest.mark.asyncio
async def test_disabled_policy_and_key_reject_metadata(state, monkeypatch):
    monkeypatch.setattr(rt, "is_enabled", lambda: False)
    with pytest.raises(HTTPException) as failure:
        await catalog.search()
    assert failure.value.detail == "openrouter_disabled"
    monkeypatch.setattr(rt, "is_enabled", lambda: True)
    monkeypatch.setattr(rt, "cloud_allowed", lambda: False)
    with pytest.raises(HTTPException) as failure:
        await catalog.search()
    assert failure.value.status_code == 403
    monkeypatch.setattr(rt, "cloud_allowed", lambda: True)
    monkeypatch.setattr(rt, "credential", lambda: "")
    with pytest.raises(HTTPException) as failure:
        await catalog.search()
    assert failure.value.detail == "openrouter_missing_credentials"
    state.assert_not_called()


@pytest.mark.asyncio
async def test_cache_is_reused_but_failures_do_not_become_cached_success(state):
    await catalog.search()
    await catalog.search()
    assert state.await_count == 1
    catalog._CACHE.clear()
    state.side_effect = HTTPException(502, "provider unavailable")
    with pytest.raises(HTTPException):
        await catalog.search()
    assert not catalog._CACHE


@pytest.mark.asyncio
async def test_routes_and_local_admin_guard(state):
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
        base_url="http://localhost",
    ) as client:
        assert (await client.get("/api/v1/openrouter/models/search?limit=1")).json()[
            "count"
        ] == 1
        assert (
            await client.post(
                "/api/v1/openrouter/models/connect", json={"model_id": "vendor/a"}
            )
        ).json()["count"] == 1
        assert (await client.get("/api/v1/openrouter/models/connected")).json()[
            "count"
        ] == 1
        assert (
            await client.post(
                "/api/v1/openrouter/models/disconnect", json={"model_id": "vendor/a"}
            )
        ).json()["count"] == 0
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.4", 5)),
        base_url="http://localhost",
    ) as client:
        assert (
            await client.post(
                "/api/v1/openrouter/models/connect", json={"model_id": "vendor/a"}
            )
        ).status_code == 403


def test_corrupt_registry_never_falls_back_to_legacy(state):
    catalog._path().parent.mkdir(parents=True)
    catalog._path().write_text("broken")
    with pytest.raises(HTTPException):
        catalog.connected()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["success", "http", "invalid", "network"])
async def test_metadata_transport_sanitizes_errors(state, monkeypatch, kind):
    calls = []

    def handler(request):
        calls.append(request)
        if kind == "network":
            raise httpx.ConnectError("fixture-only-secret")
        if kind == "http":
            return httpx.Response(401, json={"error": "fixture-only-secret"})
        return httpx.Response(200, json={"data": []} if kind == "success" else [])

    client = httpx.AsyncClient
    monkeypatch.setattr(
        catalog.httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(handler), **kw),
    )
    if kind == "success":
        assert await _REAL_GET("/models") == []
    else:
        with pytest.raises(HTTPException) as failure:
            await _REAL_GET("/models")
        assert "fixture-only-secret" not in str(failure.value.detail)
    assert len(calls) == 1
    assert calls[0].method == "GET"
    assert calls[0].url.host == "openrouter.ai"


@pytest.mark.asyncio
@pytest.mark.parametrize("zero", ["0", "0.0", "0e0", "0.000000"])
async def test_free_endpoint_and_connection_capacity(state, monkeypatch, zero):
    model = {**row("vendor/a:free"), "pricing": {"prompt": zero, "completion": zero}}
    data = endpoint()
    data["endpoints"][0]["pricing"] = {"prompt": zero, "completion": zero}
    state.side_effect = (
        lambda path, params=None: [model, row("vendor/b")]
        if path == "/models"
        else (data if "a:free" in path else endpoint())
    )
    monkeypatch.setattr(catalog, "MAX_CONNECTED", 1)
    assert (await catalog.search(free_only=True))["models"][0]["id"] == "vendor/a:free"
    await catalog.connect("vendor/a:free")
    assert Decimal(catalog.connected()["models"][0]["input_price_per_million"]) == 0
    with pytest.raises(HTTPException) as failure:
        await catalog.connect("vendor/b")
    assert failure.value.detail == "openrouter_connected_limit"


@pytest.mark.asyncio
async def test_malformed_optional_metadata_is_safe(state):
    malformed = {
        **row(),
        "pricing": None,
        "supported_parameters": None,
        "context_length": float("inf"),
    }
    state.return_value = [malformed]
    state.side_effect = None
    result = await catalog.search()
    assert result["models"][0]["input_price_per_million"] is None
    assert result["models"][0]["context_length"] is None
    assert not result["models"][0]["supports_tools"]
    assert (await catalog.search(purpose="tasks"))["models"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", [None, [], {"input_modalities": None, "output_modalities": ["text"]}]
)
async def test_malformed_architecture_is_skipped(state, bad):
    malformed = {**row(), "architecture": bad}
    state.return_value = [malformed]
    state.side_effect = None
    assert (await catalog.search())["models"] == []
    with pytest.raises(HTTPException) as failure:
        await catalog.connect("vendor/a")
    assert failure.value.detail == "openrouter_text_chat_only"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"status": 0, "supported_parameters": None},
        {**endpoint()["endpoints"][0], "context_length": float("inf")},
    ],
)
async def test_malformed_endpoint_rejected(state, bad):
    state.side_effect = (
        lambda path, params=None: [row()] if path == "/models" else {"endpoints": [bad]}
    )
    with pytest.raises(HTTPException) as failure:
        await catalog.connect("vendor/a")
    assert failure.value.detail == "openrouter_model_endpoint_unavailable"
    assert not catalog._path().exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("zdr_required", [False, True])
async def test_refresh_preserves_explicit_zdr_policy(state, zdr_required):
    """Metadata refresh must not silently replace an operator privacy choice."""
    await catalog.connect("vendor/a")
    rows = catalog.raw_connected()
    rows[0]["zdr_required"] = zdr_required
    catalog._save(rows)
    rt.select_model("vendor/a")
    await catalog.connect("vendor/a")
    assert catalog.raw_connected()[0]["zdr_required"] is zdr_required
    assert rt.configured_catalog()[1][0].get("zdr_required", False) is zdr_required
    assert rt.selection()["config_hash"] == rt.config_hash("vendor/a")


@pytest.mark.asyncio
async def test_refresh_selected_model_rebinds_identity_and_rejects_old_quote(state):
    await catalog.connect("vendor/a")
    rt.select_model("vendor/a")
    previous = rt.selection()
    data = endpoint()
    data["endpoints"][0]["pricing"]["completion"] = "0.000003"
    state.side_effect = lambda path, params=None: [row()] if path == "/models" else data
    await catalog.connect("vendor/a")
    current = rt.selection()
    assert current["model"] == previous["model"]
    assert current["config_hash"] != previous["config_hash"]
    captured = SimpleNamespace(
        model="vendor/a",
        expected_runtime_id="openrouter@vendor/a",
        expected_config_hash=previous["config_hash"],
    )
    with pytest.raises(HTTPException) as error:
        rt.assert_identity(captured)
    assert error.value.detail == "openrouter_selection_changed"
    captured.expected_config_hash = current["config_hash"]
    assert rt.assert_identity(captured)["id"] == "vendor/a"


@pytest.mark.asyncio
async def test_connect_does_not_select_and_reports_the_small_budget_output_cap(state):
    await catalog.connect("vendor/a")
    assert rt.selection() is None
    assert catalog.connected()["models"][0]["max_output_tokens"] == 256


@pytest.mark.asyncio
async def test_free_search_filters_upstream_results_before_pagination_and_separates_cache(
    state,
):
    free_a = {**row("vendor/a:free"), "pricing": {"prompt": "0", "completion": "0"}}
    free_b = {
        **row("vendor/b"),
        "pricing": {"prompt": "0.0", "completion": "0e0", "request": "0"},
    }
    paid_request = {
        **row("vendor/request"),
        "pricing": {"prompt": "0", "completion": "0", "request": "0.01"},
    }
    state.side_effect = None
    state.return_value = [row("vendor/paid"), free_b, paid_request, free_a]
    assert (await catalog.search())["total"] == 4
    first = await catalog.search(free_only=True, limit=1)
    assert first["total"] == 2
    assert first["next_offset"] == 1
    assert first["models"][0]["id"] == "vendor/a:free"
    state.assert_called_with("/models", {"max_price": 0, "max_output_price": 0})
    second = await catalog.search(free_only=True, limit=1, offset=1)
    assert second["models"][0]["id"] == "vendor/b"
    assert second["next_offset"] is None
    assert state.await_count == 2
    assert (await catalog.search())["total"] == 4
    assert state.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pricing",
    [
        None,
        {},
        {"prompt": "0"},
        {"prompt": None, "completion": "0"},
        {"prompt": "NaN", "completion": "0"},
        {"prompt": "Infinity", "completion": "0"},
        {"prompt": "-1", "completion": "0"},
        {"prompt": "invalid", "completion": "0"},
        {"prompt": "0", "completion": "0.001"},
        {"prompt": "0", "completion": "0", "request": None},
        {"prompt": "0", "completion": "0", "request": "0.01"},
    ],
)
async def test_free_search_excludes_unknown_invalid_and_nonzero_prices(state, pricing):
    state.side_effect = None
    state.return_value = [{**row("vendor/a:free"), "pricing": pricing}]
    assert (await catalog.search(free_only=True))["total"] == 0


@pytest.mark.asyncio
async def test_free_search_missing_request_price_requires_fixed_free_variant(state):
    state.side_effect = None
    state.return_value = [
        {**row("vendor/a"), "pricing": {"prompt": "0", "completion": "0"}},
        {**row("openrouter/free"), "pricing": {"prompt": "0", "completion": "0"}},
    ]
    assert (await catalog.search(free_only=True))["models"] == []


@pytest.mark.asyncio
async def test_free_search_route_combines_category_and_profile_with_upstream_prices(
    state,
):
    state.side_effect = None
    state.return_value = [
        {**row("vendor/a:free"), "pricing": {"prompt": "0", "completion": "0"}},
        {
            **row("vendor/no-tools:free", tools=False),
            "pricing": {"prompt": "0", "completion": "0"},
        },
    ]
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
        base_url="http://localhost",
    ) as client:
        response = await client.get(
            "/api/v1/openrouter/models/search",
            params={"free_only": "true", "purpose": "programming", "q": "vendor/a"},
        )
        assert response.status_code == 200
        assert response.json()["total"] == 1
        state.assert_called_with(
            "/models",
            {"category": "programming", "max_price": 0, "max_output_price": 0},
        )
        assert (
            await client.get("/api/v1/openrouter/models/search?free_only=invalid")
        ).status_code == 422


def test_free_isolated_cap_preserves_chat_default(state):
    data = endpoint()
    option = data["endpoints"][0]
    option["pricing"] = {"prompt": "0", "completion": "0", "request": "0"}
    for size, limit in ((1024, 768), (300, 300), (128, 128)):
        option["max_completion_tokens"] = size
        item = catalog._select_endpoint(data, "vendor/a:free", row("vendor/a:free"))
        validated = catalog._validate(item)
        assert validated["max_output_tokens"] == min(size, 256)
        assert (
            validated.get("isolated_output_limit", validated["max_output_tokens"])
            == limit
        )


@pytest.mark.asyncio
async def test_fixed_paid_route_omitted_fee_and_explicit_null(state):
    data = endpoint()
    option = data["endpoints"][0]
    option.update(tag="deepinfra/fp8", max_completion_tokens=1024)
    del option["pricing"]["request"]
    state.side_effect = lambda path, params=None: [row()] if path == "/models" else data
    with pytest.raises(HTTPException):
        await catalog.connect("vendor/a", route="other")
    await catalog.connect("vendor/a", route="deepinfra/fp8")
    item = catalog.raw_connected()[0]
    assert item["pricing"]["request"] == "0"
    assert catalog._validate(item)["isolated_output_limit"] == 768
    option["pricing"]["request"] = None
    with pytest.raises(HTTPException):
        await catalog.connect("vendor/a", route="deepinfra/fp8")


@pytest.mark.parametrize("discount", [0, 0.5, "0.25", 1])
def test_discount_is_not_a_surcharge_or_a_second_price_cut(state, discount):
    data = endpoint()
    pricing = data["endpoints"][0]["pricing"]
    pricing["discount"] = discount
    selected = catalog._select_endpoint(data, "vendor/a", row())
    assert selected["pricing"] == row()["pricing"]
    assert pricing["discount"] == discount


@pytest.mark.parametrize("discount", [None, -1, 5, "NaN", "invalid"])
def test_malformed_discount_rejects_route(state, discount):
    data = endpoint()
    data["endpoints"][0]["pricing"]["discount"] = discount
    model = row()
    with pytest.raises(HTTPException) as error:
        catalog._select_endpoint(data, "vendor/a", model)
    assert error.value.detail == "openrouter_model_endpoint_unavailable"
