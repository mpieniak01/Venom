"""Unit tests for active LLM server selection (PR 069)."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

import venom_core.main as main_module
from tests.helpers.url_fixtures import LOCALHOST_11434_V1
from venom_core.api.routes import system_llm as system_routes
from venom_core.config import SETTINGS
from venom_core.services import runtime_switch_gate as gate
from venom_core.services import runtime_switch_service
from venom_core.services.runtime_switch_telemetry import (
    assert_runtime_switch_source_allowed,
    normalize_runtime_switch_source,
)


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeAsyncClient:
    def __init__(self, responses):
        self._responses = list(responses)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, _url):
        if self._responses:
            return self._responses.pop(0)
        return _FakeResponse(503, {"status": "error"})


class DummyController:
    def __init__(self, servers):
        self._servers = servers
        self.actions = []
        self.fail_actions = set()

    def has_server(self, name):
        return any(server["name"] == name for server in self._servers)

    def list_servers(self):
        return self._servers

    async def run_action(self, name, action):
        await asyncio.sleep(0)
        self.actions.append((name, action))
        if (name, action) in self.fail_actions:
            return SimpleNamespace(ok=False, exit_code=1)
        return SimpleNamespace(ok=True, exit_code=0)


class DummyModelManager:
    def __init__(self, models):
        self._models = models

    async def list_local_models(self):
        await asyncio.sleep(0)
        return self._models


def _snapshot_settings():
    return {
        "service_type": SETTINGS.LLM_SERVICE_TYPE,
        "endpoint": SETTINGS.LLM_LOCAL_ENDPOINT,
        "model": SETTINGS.LLM_MODEL_NAME,
        "active": SETTINGS.ACTIVE_LLM_SERVER,
        "runtime_profile": SETTINGS.VENOM_RUNTIME_PROFILE,
        "config_hash": getattr(SETTINGS, "LLM_CONFIG_HASH", None),
        "onnx_enabled": getattr(SETTINGS, "ONNX_LLM_ENABLED", False),
    }


def _restore_settings(snapshot):
    SETTINGS.LLM_SERVICE_TYPE = snapshot["service_type"]
    SETTINGS.LLM_LOCAL_ENDPOINT = snapshot["endpoint"]
    SETTINGS.LLM_MODEL_NAME = snapshot["model"]
    SETTINGS.ACTIVE_LLM_SERVER = snapshot["active"]
    SETTINGS.VENOM_RUNTIME_PROFILE = snapshot["runtime_profile"]
    SETTINGS.ONNX_LLM_ENABLED = snapshot["onnx_enabled"]
    if snapshot["config_hash"] is not None:
        SETTINGS.LLM_CONFIG_HASH = snapshot["config_hash"]


def _capture_update_config(updates: dict[str, object]):
    def _update(payload: dict[str, object]):
        updates.update(payload)
        return {
            "success": True,
            "message": "ok",
            "restart_required": [],
            "changed_keys": list(payload.keys()),
        }

    return _update


@pytest.fixture(autouse=True)
def _skip_real_shutdown_wait(monkeypatch):
    async def _fake_shutdown(_server_name: str, _health_url: str) -> bool:
        return True

    monkeypatch.setattr(system_routes, "_await_server_shutdown", _fake_shutdown)


@pytest.fixture(autouse=True)
def _stub_single_model_policy(monkeypatch):
    async def _noop_single_model_policy(*, endpoint=None, selected_model=None):
        return {
            "base_url": endpoint,
            "keep_model": selected_model,
            "before": [],
            "unloaded": [],
            "after": [selected_model] if selected_model else [],
        }

    monkeypatch.setattr(
        system_routes,
        "enforce_single_loaded_ollama_model",
        _noop_single_model_policy,
    )


@pytest.mark.asyncio
async def test_await_server_health_gemma4_audio_waits_for_ready(monkeypatch):
    responses = [
        _FakeResponse(200, {"status": "warming"}),
        _FakeResponse(200, {"status": "ok"}),
    ]

    async def _fast_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        system_routes.httpx,
        "AsyncClient",
        lambda timeout=2.0: _FakeAsyncClient(responses),
    )
    monkeypatch.setattr(system_routes.asyncio, "sleep", _fast_sleep)

    assert (
        await system_routes._await_server_health(
            "multi_runtime", "http://localhost:8014/health"
        )
        is True
    )


@pytest.mark.asyncio
async def test_await_server_health_non_gemma_accepts_http_200(monkeypatch):
    responses = [_FakeResponse(200, {"status": "error"})]
    monkeypatch.setattr(
        system_routes.httpx,
        "AsyncClient",
        lambda timeout=2.0: _FakeAsyncClient(responses),
    )

    assert (
        await system_routes._await_server_health("ollama", "http://localhost:11434")
        is True
    )


@pytest.mark.asyncio
async def test_await_server_shutdown_waits_until_unhealthy(monkeypatch):
    responses = [
        _FakeResponse(200, {"status": "ok"}),
        _FakeResponse(200, {"status": "ok"}),
        _FakeResponse(503, {"status": "down"}),
    ]

    async def _fast_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(
        system_routes.httpx,
        "AsyncClient",
        lambda timeout=2.0: _FakeAsyncClient(responses),
    )
    monkeypatch.setattr(system_routes.asyncio, "sleep", _fast_sleep)

    assert (
        await system_routes._await_server_shutdown(
            "multi_runtime", "http://localhost:8014/health"
        )
        is True
    )


def test_extract_health_status_handles_non_json_response():
    response = _FakeResponse(200, ValueError("invalid json"))
    assert system_routes._extract_health_status(response) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "drain", "start", "health", "config"])
async def test_set_active_llm_server_finalizes_after_readiness(monkeypatch, failure):
    events = []

    async def drain(*, timeout_seconds):
        assert timeout_seconds == 30.0
        assert gate.get_runtime_switch_gate_snapshot().in_progress
        events.append("drain")
        return failure != "drain"

    async def health(*_args):
        assert gate.get_runtime_switch_gate_snapshot().in_progress
        events.append("health")
        return failure != "health"

    monkeypatch.setattr(
        runtime_switch_service, "wait_for_runtime_requests_to_drain", drain
    )
    monkeypatch.setattr(runtime_switch_service, "probe_health_ready", health)
    monkeypatch.setattr(
        runtime_switch_service, "probe_until_shutdown", AsyncMock(return_value=True)
    )

    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "phi3:old",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )

    def update_config(payload):
        assert gate.get_runtime_switch_gate_snapshot().in_progress
        assert events[:2] == ["drain", "health"]
        events.append("config")
        if failure == "config":
            return None
        return _capture_update_config(updates)(payload)

    monkeypatch.setattr(system_routes.config_manager, "update_config", update_config)

    servers = [
        {
            "name": "ollama",
            "capabilities": {"supports_health_wait": True},
            "supports": {"start": True, "stop": True},
            "endpoint": "",
            "health_url": "http://localhost:11434/api/tags",
        },
        {
            "name": "vllm",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
            "health_url": "http://localhost:8001/models",
        },
    ]
    models = [{"name": "phi3:mini", "provider": "ollama"}]
    controller = DummyController(servers)
    if failure == "start":
        controller.fail_actions.add(("ollama", "start"))
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps, "_model_manager", DummyModelManager(models)
    )
    tracer = Mock()
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", tracer)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "vllm"},
    )
    single_model_enforcement_calls: list[tuple[str | None, str | None]] = []

    async def _enforce_single_model(
        *, endpoint: str | None, selected_model: str | None
    ):
        single_model_enforcement_calls.append((endpoint, selected_model))
        return {"after": [selected_model]}

    monkeypatch.setattr(
        system_routes,
        "enforce_single_loaded_ollama_model",
        _enforce_single_model,
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")

    trace_id = uuid4()
    request = system_routes.ActiveLlmServerRequest(
        server_name="ollama", trace_id=trace_id
    )
    try:
        if failure is None:
            response = await system_routes.set_active_llm_server(request)
            assert response["active_model"] == "phi3:mini"
            assert response["shutdown_results"]["vllm"]["ok"] is True
            assert updates["LLM_MODEL_NAME"] == "phi3:mini"
            assert single_model_enforcement_calls == [
                ("http://localhost:11434/v1", "phi3:mini")
            ]
            assert [entry.args[:3] for entry in tracer.add_step.call_args_list] == [
                (trace_id, "System", "llm_switch_requested"),
                (trace_id, "System", "llm_switch_applied"),
            ]
        else:
            with pytest.raises(HTTPException) as error:
                await system_routes.set_active_llm_server(request)
            assert error.value.status_code == (500 if failure == "config" else 503)
            if failure == "drain":
                assert "przed przełączeniem runtime" in error.value.detail
                assert controller.actions == []
                assert events == ["drain"]
                tracer.add_step.assert_not_called()
            elif failure == "start":
                assert error.value.detail["error"] == "runtime_start_failed"
                assert events == ["drain"]
            elif failure == "health":
                assert "nie osiągnął gotowości" in error.value.detail
                assert events == ["drain", "health"]
            else:
                assert events == ["drain", "health", "config"]
            assert not updates
            assert not single_model_enforcement_calls

        assert not gate.get_runtime_switch_gate_snapshot().in_progress
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_fallbacks_to_previous(monkeypatch):
    config = {
        "LAST_MODEL_OLLAMA": "missing",
        "PREVIOUS_MODEL_OLLAMA": "phi3:old",
        "LLM_MODEL_NAME": "missing",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    servers = [
        {"name": "ollama", "supports": {"start": True, "stop": True}, "endpoint": ""}
    ]
    models = [{"name": "phi3:old", "provider": "ollama"}]
    monkeypatch.setattr(
        system_routes.system_deps, "_llm_controller", DummyController(servers)
    )
    monkeypatch.setattr(
        system_routes.system_deps, "_model_manager", DummyModelManager(models)
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama"},
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "missing")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    try:
        request = system_routes.ActiveLlmServerRequest(server_name="ollama")
        response = await system_routes.set_active_llm_server(request)
        assert response["active_model"] == "phi3:old"
        assert updates["LAST_MODEL_OLLAMA"] == "phi3:old"
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_waits_for_previous_runtime_shutdown_before_start(
    monkeypatch,
):
    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    shutdown_calls = []
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    servers = [
        {
            "name": "ollama",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
            "health_url": "http://localhost:11434/api/tags",
        },
        {
            "name": "vllm",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
            "health_url": "http://localhost:8001/models",
        },
    ]
    models = [{"name": "phi3:mini", "provider": "ollama"}]
    controller = DummyController(servers)
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps, "_model_manager", DummyModelManager(models)
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "vllm"},
    )

    async def _fake_shutdown(server_name: str, health_url: str) -> bool:
        shutdown_calls.append((server_name, health_url))
        return True

    monkeypatch.setattr(system_routes, "_await_server_shutdown", _fake_shutdown)
    monkeypatch.setattr(runtime_switch_service, "probe_until_shutdown", _fake_shutdown)

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    try:
        request = system_routes.ActiveLlmServerRequest(server_name="ollama")
        response = await system_routes.set_active_llm_server(request)
        assert response["status"] == "success"
        assert shutdown_calls == [("vllm", "http://localhost:8001/models")]
        assert controller.actions == [("vllm", "stop"), ("ollama", "start")]
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [False, True])
async def test_runtime_switch_body_waits_for_active_runtime_requests_to_drain(
    monkeypatch, cancelled
):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def _active_request():
        async with gate.runtime_request_guard(
            request_kind="voice_chat",
            provider="ollama",
            model="qwen3.5:latest",
        ):
            entered.set()
            await release.wait()

    task = asyncio.create_task(_active_request())
    await entered.wait()

    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )
    controller = DummyController(
        [
            {
                "name": "ollama",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
                "health_url": "http://localhost:11434/api/tags",
            }
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager([{"name": "phi3:mini", "provider": "ollama"}]),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(system_routes, "_installed_local_servers", lambda: {"ollama"})

    class _DummySwitchState:
        def __init__(self):
            self.completed = []

        def mark_done(self, step):
            self.completed.append(step)

        def to_payload(self):
            return {
                "completed_steps": [step.value for step in self.completed],
                "is_complete": True,
            }

    async def execute_lifecycle_switch(self, **_kwargs):
        return (
            _DummySwitchState(),
            {},
            {},
            {"ok": True},
            {
                "name": "ollama",
                "endpoint": "",
            },
        )

    monkeypatch.setattr(
        runtime_switch_service.RuntimeSwitchOrchestrator,
        "execute_lifecycle_switch",
        execute_lifecycle_switch,
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")

    request = system_routes.ActiveLlmServerRequest(server_name="ollama")
    try:
        # Exercise the drain layer directly. Production admission rejects a
        # foreign active lease before this body; that boundary has a separate
        # regression below and is never disabled here.
        response_task = asyncio.create_task(
            system_routes._set_active_llm_server_impl.__wrapped__(
                request=request, server_name="ollama", switch_source="test"
            )
        )
        for _ in range(50):
            if gate.get_runtime_switch_gate_snapshot().in_progress:
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("runtime switch gate was not opened in time")
        assert not response_task.done()

        with pytest.raises(HTTPException) as exc_info:
            async with gate.runtime_request_guard(request_kind="simple_chat"):
                pass
        assert exc_info.value.status_code == 409

        if cancelled:
            response_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await response_task
            assert not updates
        else:
            release.set()
            response = await response_task
            assert response["status"] == "success"
        assert not gate.get_runtime_switch_gate_snapshot().in_progress
    finally:
        release.set()
        await task
        _restore_settings(original)


@pytest.mark.asyncio
async def test_audio_status_endpoint_marks_latest_session_as_stale_after_runtime_switch(
    monkeypatch,
):
    class DummyHandler:
        def get_status(self, operator_agent=None):
            return {
                "enabled": True,
                "connected_clients": 1,
                "active_recordings": 0,
                "message": "ok",
            }

        def get_latest_voice_session(self):
            return {
                "session_id": "session-1",
                "created_at": "2026-05-24T09:00:00+00:00",
                "audio_runtime_provider": "multi_runtime",
                "audio_runtime_model": "google/gemma-4-E2B-it",
            }

    monkeypatch.setattr(main_module, "audio_stream_handler", DummyHandler())
    monkeypatch.setattr(main_module, "operator_agent", object())
    monkeypatch.setattr(
        main_module,
        "_build_voice_runtime_snapshot",
        AsyncMock(
            return_value={
                "runtime_id": "ollama@localhost",
                "provider": "ollama",
                "model_name": "qwen3.5:latest",
            }
        ),
    )
    monkeypatch.setattr(
        main_module,
        "get_last_runtime_switch_event",
        lambda: {"at_utc": "2026-05-24T09:10:00+00:00"},
    )
    request = SimpleNamespace(url_for=lambda name: f"https://example.test/{name}")

    status = await main_module.audio_status_endpoint(request)

    assert status["runtime_alignment"]["latest_session_before_runtime_switch"] is True
    assert status["runtime_alignment"]["response_runtime_fresh"] is False
    assert status["runtime_alignment"]["response_runtime_matches_active"] is False


def test_main_voice_runtime_alignment_helpers_cover_parse_and_identity(monkeypatch):
    assert main_module._parse_iso_datetime(None) is None
    assert main_module._parse_iso_datetime("2026-05-24T09:10:00Z") == datetime(
        2026, 5, 24, 9, 10, tzinfo=UTC
    )
    assert (
        main_module._same_runtime_identity(
            " Ollama ",
            " Qwen3.5:Latest ",
            "ollama",
            "qwen3.5:latest",
        )
        is True
    )

    monkeypatch.setattr(
        main_module,
        "get_last_runtime_switch_event",
        lambda: {"at_utc": "2026-05-24T09:10:00+00:00"},
    )
    alignment = main_module._build_voice_runtime_alignment(
        runtime_snapshot={"provider": "ollama", "model_name": "qwen3.5:latest"},
        latest_session=None,
    )

    assert alignment["latest_session_created_at"] is None
    assert alignment["latest_session_before_runtime_switch"] is False
    assert alignment["response_runtime_fresh"] is False
    assert alignment["response_runtime_matches_active"] is None


@pytest.mark.asyncio
async def test_set_active_llm_server_raises_without_models(monkeypatch):
    config = {
        "LAST_MODEL_OLLAMA": "missing",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "missing",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    servers = [
        {"name": "ollama", "supports": {"start": True, "stop": True}, "endpoint": ""}
    ]
    models = [{"name": "phi3:mini", "provider": "vllm"}]
    monkeypatch.setattr(
        system_routes.system_deps, "_llm_controller", DummyController(servers)
    )
    monkeypatch.setattr(
        system_routes.system_deps, "_model_manager", DummyModelManager(models)
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama"},
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "missing")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    try:
        request = system_routes.ActiveLlmServerRequest(server_name="ollama")
        with pytest.raises(system_routes.HTTPException) as exc:
            await system_routes.set_active_llm_server(request)
        assert exc.value.status_code == 400
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_uses_available_ollama_model_when_requested_model_is_stale(
    monkeypatch,
):
    config = {
        "LAST_MODEL_OLLAMA": "missing",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "missing",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    servers = [
        {"name": "ollama", "supports": {"start": True, "stop": True}, "endpoint": ""},
        {"name": "vllm", "supports": {"start": True, "stop": True}, "endpoint": ""},
    ]
    models = [
        {"name": "phi3:mini", "provider": "ollama"},
        {"name": "phi3:small", "provider": "ollama"},
    ]
    controller = DummyController(servers)
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps, "_model_manager", DummyModelManager(models)
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "vllm"},
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "missing")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    try:
        request = system_routes.ActiveLlmServerRequest(
            server_name="ollama",
            model="gemma4_audio_only_model",
        )
        response = await system_routes.set_active_llm_server(request)
        assert response["status"] == "success"
        assert response["active_model"] in {"phi3:mini", "phi3:small"}
        assert updates["LLM_MODEL_NAME"] in {"phi3:mini", "phi3:small"}
        assert ("vllm", "stop") in controller.actions
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_aborts_when_stopping_other_server_fails(
    monkeypatch,
):
    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    servers = [
        {"name": "ollama", "supports": {"start": True, "stop": True}, "endpoint": ""},
        {"name": "vllm", "supports": {"start": True, "stop": True}, "endpoint": ""},
    ]
    models = [{"name": "phi3:mini", "provider": "ollama"}]
    controller = DummyController(servers)
    controller.fail_actions.add(("vllm", "stop"))
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps, "_model_manager", DummyModelManager(models)
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "vllm"},
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    try:
        request = system_routes.ActiveLlmServerRequest(server_name="ollama")
        before = _snapshot_settings()
        with pytest.raises(HTTPException) as exc_info:
            await system_routes.set_active_llm_server(request)
        assert exc_info.value.status_code == 503
        assert exc_info.value.detail["error"] == "runtime_stop_failed"
        assert updates == {}
        assert _snapshot_settings() == before
        assert ("ollama", "start") not in controller.actions
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", ["full", "light"])
async def test_get_llm_servers_preserves_provider_choices_in_full_and_light(
    monkeypatch, profile
):
    servers = [
        {
            "name": "ollama",
            "display_name": "Ollama",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
        {
            "name": "vllm",
            "display_name": "vLLM",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
    ]
    monkeypatch.setattr(
        system_routes.system_deps, "_llm_controller", DummyController(servers)
    )
    monkeypatch.setattr(system_routes.system_deps, "_service_monitor", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "vllm"},
    )

    async def _noop_probe(_servers, _active_server_name=None):
        return None

    monkeypatch.setattr(system_routes, "_probe_servers", _noop_probe)

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", profile)
    monkeypatch.setattr(SETTINGS, "OPENROUTER_ENABLED", False)
    monkeypatch.setattr(
        system_routes.vast_chat_runtime,
        "target_payload",
        AsyncMock(return_value={"status": "offline", "available": False}),
    )
    try:
        response = await system_routes.get_llm_servers()
        names = [entry["name"] for entry in response["servers"]]
        assert names == ["ollama", "vllm", system_routes.vast_chat_runtime.SERVER]
        assert response["count"] == 3
        remote = response["servers"][-1]
        assert remote["available"] is False
        assert remote["capabilities"] == {
            "can_start": False,
            "can_stop": False,
            "can_restart": False,
        }
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_get_llm_servers_includes_onnx_when_enabled(monkeypatch):
    servers = [
        {
            "name": "ollama",
            "display_name": "Ollama",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
        {
            "name": "vllm",
            "display_name": "vLLM",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
    ]
    monkeypatch.setattr(
        system_routes.system_deps, "_llm_controller", DummyController(servers)
    )
    monkeypatch.setattr(system_routes.system_deps, "_service_monitor", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "vllm", "onnx"},
    )
    monkeypatch.setattr(
        system_routes,
        "_build_onnx_server_payload",
        AsyncMock(
            return_value={
                "name": "onnx",
                "display_name": "ONNX Runtime",
                "supports": {"start": False, "stop": False, "restart": False},
                "endpoint": "http://127.0.0.1:8068/v1",
                "provider": "onnx",
                "status": "online",
            }
        ),
    )

    async def _noop_probe(_servers, _active_server_name=None):
        return None

    monkeypatch.setattr(system_routes, "_probe_servers", _noop_probe)

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENABLED", True)
    try:
        response = await system_routes.get_llm_servers()
        names = [entry["name"] for entry in response["servers"]]
        assert "onnx" in names
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_light_profile_still_rejects_an_uninstalled_vllm_server(monkeypatch):
    controller = DummyController(
        [{"name": "vllm", "supports": {"start": True, "stop": True}, "endpoint": ""}]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(system_routes, "_installed_local_servers", lambda: {"ollama"})
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "light")
    request = system_routes.ActiveLlmServerRequest(server_name="vllm")
    with pytest.raises(system_routes.HTTPException) as exc:
        await system_routes.set_active_llm_server(request)
    assert exc.value.status_code == 404
    assert controller.actions == []


@pytest.mark.asyncio
async def test_get_llm_servers_deduplicates_onnx(monkeypatch):
    servers = [
        {
            "name": "ollama",
            "display_name": "Ollama",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
        {
            "name": "onnx",
            "display_name": "ONNX (controller)",
            "supports": {"start": False, "stop": False},
            "endpoint": None,
        },
    ]
    monkeypatch.setattr(
        system_routes.system_deps, "_llm_controller", DummyController(servers)
    )
    monkeypatch.setattr(system_routes.system_deps, "_service_monitor", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "onnx"},
    )
    monkeypatch.setattr(
        system_routes,
        "_build_onnx_server_payload",
        AsyncMock(
            return_value={
                "name": "onnx",
                "display_name": "ONNX Runtime",
                "supports": {"start": False, "stop": False, "restart": False},
                "endpoint": "http://127.0.0.1:8068/v1",
                "provider": "onnx",
                "status": "online",
            }
        ),
    )

    async def _noop_probe(_servers, _active_server_name=None):
        return None

    monkeypatch.setattr(system_routes, "_probe_servers", _noop_probe)

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENABLED", True)
    try:
        response = await system_routes.get_llm_servers()
        names = [entry["name"] for entry in response["servers"]]
        assert names.count("onnx") == 1
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_onnx_external_http(monkeypatch):
    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENABLED", True)
    try:
        controller = DummyController(
            [
                {
                    "name": "ollama",
                    "supports": {"start": True, "stop": True},
                    "endpoint": "",
                },
                {
                    "name": "vllm",
                    "supports": {"start": True, "stop": True},
                    "endpoint": "",
                },
                {
                    "name": "onnx",
                    "supports": {"start": False, "stop": False},
                    "endpoint": None,
                },
            ]
        )
        monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
        monkeypatch.setattr(
            system_routes.config_manager,
            "get_config",
            lambda **_: {"LAST_MODEL_ONNX": "served-onnx"},
        )
        monkeypatch.setattr(
            system_routes,
            "_installed_local_servers",
            lambda: {"onnx"},
        )
        updates = {}
        monkeypatch.setattr(
            system_routes.config_manager,
            "update_config",
            _capture_update_config(updates),
        )
        endpoint = "http://127.0.0.1:8068/v1"
        monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENDPOINT", endpoint)
        monkeypatch.setattr(
            system_routes.system_llm_service,
            "inspect_onnx_worker",
            AsyncMock(
                return_value={
                    "ready": True,
                    "status": "online",
                    "endpoint": endpoint,
                    "health_url": "http://127.0.0.1:8068/health",
                    "models": ["served-onnx"],
                    "error": None,
                    "engine": "onnx-gpu",
                    "device": "cuda",
                }
            ),
        )

        request = system_routes.ActiveLlmServerRequest(server_name="onnx")
        response = await system_routes.set_active_llm_server(request)
        assert response["status"] == "success"
        assert response["active_server"] == "onnx"
        assert updates["LLM_SERVICE_TYPE"] == "onnx"
        assert response["start_result"]["mode"] == "external_http"
        assert response["active_endpoint"] == endpoint
        assert response["active_model"] == "served-onnx"
        assert response["lifecycle_state"]["is_complete"] is True
        assert ("ollama", "stop") in controller.actions
        assert ("vllm", "stop") in controller.actions
        assert response["stop_results"]["ollama"]["ok"] is True
        assert response["stop_results"]["vllm"]["ok"] is True
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_onnx_fails_when_other_server_stop_fails(
    monkeypatch,
):
    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENABLED", True)
    try:
        controller = DummyController(
            [
                {
                    "name": "ollama",
                    "supports": {"start": True, "stop": True},
                    "endpoint": "",
                },
                {
                    "name": "onnx",
                    "supports": {"start": False, "stop": False},
                    "endpoint": None,
                },
            ]
        )
        controller.fail_actions.add(("ollama", "stop"))
        monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
        monkeypatch.setattr(
            system_routes.config_manager,
            "get_config",
            lambda **_: {"LAST_MODEL_ONNX": "served-onnx"},
        )
        monkeypatch.setattr(
            system_routes,
            "_installed_local_servers",
            lambda: {"onnx"},
        )
        updates = {}
        monkeypatch.setattr(
            system_routes.config_manager,
            "update_config",
            _capture_update_config(updates),
        )
        endpoint = "http://127.0.0.1:8068/v1"
        monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENDPOINT", endpoint)
        monkeypatch.setattr(
            system_routes.system_llm_service,
            "inspect_onnx_worker",
            AsyncMock(
                return_value={
                    "ready": True,
                    "status": "online",
                    "endpoint": endpoint,
                    "health_url": "http://127.0.0.1:8068/health",
                    "models": ["served-onnx"],
                    "error": None,
                    "engine": "onnx-gpu",
                    "device": "cuda",
                }
            ),
        )

        request = system_routes.ActiveLlmServerRequest(server_name="onnx")
        before = _snapshot_settings()
        with pytest.raises(HTTPException) as exc_info:
            await system_routes.set_active_llm_server(request)
        assert exc_info.value.status_code == 503
        assert exc_info.value.detail["error"] == "runtime_stop_failed"
        assert updates == {}
        assert _snapshot_settings() == before
        system_routes.system_llm_service.inspect_onnx_worker.assert_not_awaited()
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
@pytest.mark.parametrize("openrouter_enabled", [False, True])
async def test_get_llm_servers_excludes_not_installed_runtime(
    monkeypatch, openrouter_enabled
):
    """Filter absent runtimes independently of the configured OpenRouter provider."""
    servers = [
        {
            "name": "ollama",
            "display_name": "Ollama",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
        {
            "name": "vllm",
            "display_name": "vLLM",
            "supports": {"start": True, "stop": True},
            "endpoint": "",
        },
    ]
    monkeypatch.setattr(
        system_routes.system_deps, "_llm_controller", DummyController(servers)
    )
    monkeypatch.setattr(system_routes.system_deps, "_service_monitor", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama"},
    )

    async def _noop_probe(_servers, _active_server_name=None):
        return None

    monkeypatch.setattr(system_routes, "_probe_servers", _noop_probe)

    monkeypatch.setattr(
        system_routes.openrouter_runtime, "is_enabled", lambda: openrouter_enabled
    )
    monkeypatch.setattr(system_routes.openrouter_runtime, "selection", lambda: None)
    monkeypatch.setattr(
        system_routes.openrouter_runtime, "status", lambda: {"available": True}
    )
    monkeypatch.setattr(
        system_routes.vast_chat_runtime,
        "target_payload",
        AsyncMock(return_value={"status": "offline", "available": False}),
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "ONNX_LLM_ENABLED", True)
    try:
        response = await system_routes.get_llm_servers()
        names = [entry["name"] for entry in response["servers"]]
        expected = ["ollama", system_routes.vast_chat_runtime.SERVER]
        if openrouter_enabled:
            expected.append("openrouter")
        assert names == expected
        assert response["count"] == len(expected)
        remote = response["servers"][1]
        assert remote["available"] is False
        assert remote["capabilities"] == {
            "can_start": False,
            "can_stop": False,
            "can_restart": False,
        }
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_releases_onnx_caches_when_switching_to_ollama(
    monkeypatch,
):
    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    controller = DummyController(
        [
            {
                "name": "ollama",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
            },
            {
                "name": "onnx",
                "supports": {"start": False, "stop": False},
                "endpoint": None,
            },
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager([{"name": "phi3:mini", "provider": "ollama"}]),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(system_routes, "_installed_local_servers", lambda: {"ollama"})

    releases: list[bool] = []
    monkeypatch.setattr(
        system_routes, "_release_onnx_runtime_caches", lambda: releases.append(True)
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "onnx")
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    try:
        request = system_routes.ActiveLlmServerRequest(server_name="ollama")
        response = await system_routes.set_active_llm_server(request)
        assert response["status"] == "success"
        assert releases == [True]
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_normalizes_gemma4_audio_alias(monkeypatch):
    config = {
        "LAST_MODEL_GEMMA4_AUDIO": "google/gemma-4-E2B-it",
        "PREVIOUS_MODEL_GEMMA4_AUDIO": "",
        "LLM_MODEL_NAME": "google/gemma-4-E2B-it",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    controller = DummyController(
        [
            {
                "name": "ollama",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
            },
            {
                "name": "multi_runtime",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
            },
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager(
            [{"name": "google/gemma-4-E2B-it", "provider": "multi_runtime"}]
        ),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"ollama", "multi_runtime"},
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", LOCALHOST_11434_V1)
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "google/gemma-4-E2B-it")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    try:
        request = system_routes.ActiveLlmServerRequest(
            server_name="gemma4_audio",
            model="google/gemma-4-E2B-it",
        )
        response = await system_routes.set_active_llm_server(request)
        assert response["status"] == "success"
        assert response["active_server"] == "multi_runtime"
        assert response["active_model"] == "google/gemma-4-E2B-it"
        assert ("ollama", "stop") in controller.actions
        assert ("multi_runtime", "start") in controller.actions
        assert updates["ACTIVE_LLM_SERVER"] == "multi_runtime"
        assert updates["GEMMA4_AUDIO_ENABLED"] == "true"
        assert updates["GEMMA4_AUDIO_MODEL_ID"] == "google/gemma-4-E2B-it"
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_fails_when_persistence_fails(monkeypatch):
    config = {
        "LAST_MODEL_GEMMA4_AUDIO": "google/gemma-4-E2B-it",
        "PREVIOUS_MODEL_GEMMA4_AUDIO": "",
        "LLM_MODEL_NAME": "google/gemma-4-E2B-it",
    }
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager,
        "update_config",
        lambda *_args, **_kwargs: {"success": False, "message": "disk full"},
    )

    controller = DummyController(
        [
            {
                "name": "multi_runtime",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
            },
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager(
            [{"name": "google/gemma-4-E2B-it", "provider": "multi_runtime"}]
        ),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(
        system_routes,
        "_installed_local_servers",
        lambda: {"multi_runtime"},
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "LLM_LOCAL_ENDPOINT", "http://localhost:8014/v1")
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "google/gemma-4-E2B-it")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "multi_runtime")
    try:
        request = system_routes.ActiveLlmServerRequest(
            server_name="gemma4_audio",
            model="google/gemma-4-E2B-it",
        )
        with pytest.raises(system_routes.HTTPException) as exc:
            await system_routes.set_active_llm_server(request)
        assert exc.value.status_code == 500
        assert "Nie udało się zapisać endpointu dla runtime 'multi_runtime'" in str(
            exc.value.detail
        )
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_resolves_feedback_loop_alias_to_primary(
    monkeypatch,
):
    from venom_core.services.feedback_loop_policy import FeedbackLoopGuardResult

    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    controller = DummyController(
        [
            {
                "name": "ollama",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
            }
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager(
            [
                {"name": "qwen2.5-coder:3b", "provider": "ollama"},
                {"name": "qwen2.5-coder:1.5b", "provider": "ollama"},
            ]
        ),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(system_routes, "_installed_local_servers", lambda: {"ollama"})

    async def _guard_ok(**_kwargs):
        return FeedbackLoopGuardResult(True, None, None)

    monkeypatch.setattr(
        system_routes,
        "_evaluate_feedback_loop_resource_guard",
        _guard_ok,
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    try:
        request = system_routes.ActiveLlmServerRequest(
            server_name="ollama",
            model_alias="OpenCodeInterpreter-Qwen2.5-7B",
        )
        response = await system_routes.set_active_llm_server(request)
        assert response["active_model"] == "qwen2.5-coder:3b"
        assert response["requested_model_alias"] == "OpenCodeInterpreter-Qwen2.5-7B"
        assert response["resolved_model_id"] == "qwen2.5-coder:3b"
        assert response["resolution_reason"] == "exact"
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
async def test_set_active_llm_server_feedback_loop_alias_fallback_on_resource_guard(
    monkeypatch,
):
    from venom_core.services.feedback_loop_policy import FeedbackLoopGuardResult

    monkeypatch.setattr(SETTINGS, "FEEDBACK_LOOP_FALLBACK_MODELS", "qwen2.5-coder:1.5b")
    config = {
        "LAST_MODEL_OLLAMA": "phi3:mini",
        "PREVIOUS_MODEL_OLLAMA": "",
        "LLM_MODEL_NAME": "phi3:mini",
    }
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "get_config", lambda **_: config.copy()
    )
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )

    controller = DummyController(
        [
            {
                "name": "ollama",
                "supports": {"start": True, "stop": True},
                "endpoint": "",
            }
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager(
            [
                {"name": "qwen2.5-coder:3b", "provider": "ollama"},
                {"name": "qwen2.5-coder:1.5b", "provider": "ollama"},
            ]
        ),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(system_routes, "_installed_local_servers", lambda: {"ollama"})

    async def _guard_block(**_kwargs):
        return FeedbackLoopGuardResult(
            False,
            "resource_guard",
            "fallback to qwen2.5-coder:1.5b",
        )

    monkeypatch.setattr(
        system_routes,
        "_evaluate_feedback_loop_resource_guard",
        _guard_block,
    )

    original = _snapshot_settings()
    monkeypatch.setattr(SETTINGS, "VENOM_RUNTIME_PROFILE", "full")
    monkeypatch.setattr(SETTINGS, "LLM_SERVICE_TYPE", "local")
    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", "ollama")
    monkeypatch.setattr(SETTINGS, "LLM_MODEL_NAME", "phi3:mini")
    try:
        request = system_routes.ActiveLlmServerRequest(
            server_name="ollama",
            model_alias="OpenCodeInterpreter-Qwen2.5-7B",
        )
        response = await system_routes.set_active_llm_server(request)
        assert response["active_model"] == "qwen2.5-coder:1.5b"
        assert response["resolution_reason"] == "resource_guard"
        assert response["requested_model_alias"] == "OpenCodeInterpreter-Qwen2.5-7B"
    finally:
        _restore_settings(original)


def test_switch_source_defaults_to_ui():
    assert normalize_runtime_switch_source(None) == "ui"
    assert normalize_runtime_switch_source("") == "ui"


def test_switch_source_rejects_unmanaged():
    with pytest.raises(system_routes.HTTPException) as exc:
        assert_runtime_switch_source_allowed("manual_shell")
    assert exc.value.status_code == 403


def test_switch_source_allows_make_start():
    assert assert_runtime_switch_source_allowed("make_start") == "make_start"


def test_select_model_for_server_prefers_runtime_active_model(monkeypatch):
    config = {
        "LAST_MODEL_OLLAMA": "stale:model",
        "PREVIOUS_MODEL_OLLAMA": "older:model",
    }
    models = [{"name": "live:model", "provider": "ollama"}]
    monkeypatch.setattr(
        system_routes.config_manager,
        "get_runtime_snapshot",
        lambda **_: {"active_model_id": "live:model"},
    )
    selected, _, _ = system_routes._select_model_for_server(  # noqa: SLF001
        server_name="ollama",
        config=config,
        models=models,
    )
    assert selected == "live:model"


def test_fallback_model_selection_prefers_runtime_model_over_config(monkeypatch):
    config = {
        "LAST_MODEL_OLLAMA": "config:model",
        "PREVIOUS_MODEL_OLLAMA": "prev:model",
    }
    models = [
        {"name": "runtime:model", "provider": "ollama"},
        {"name": "config:model", "provider": "ollama"},
    ]
    monkeypatch.setattr(
        system_routes.config_manager,
        "get_runtime_snapshot",
        lambda **_: {"active_model_id": "runtime:model"},
    )
    selected, _ = system_routes._fallback_model_selection(  # noqa: SLF001
        request=system_routes.ActiveLlmServerRequest(server_name="ollama"),
        server_name="ollama",
        config=config,
        models=models,
    )
    assert selected == "runtime:model"


def test_vllm_autofix_context_uses_runtime_provider_not_config(monkeypatch):
    monkeypatch.setattr(system_routes.config_manager, "get_runtime_snapshot", None)
    monkeypatch.setattr(
        system_routes.config_manager,
        "get_config",
        lambda **_: {"ACTIVE_LLM_SERVER": "ollama", "VLLM_MODEL_PATH": "/bad/path"},
    )
    monkeypatch.setattr(
        system_routes,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(provider="vllm", model_name="live:model"),
    )
    monkeypatch.setattr(
        system_routes,
        "_is_vllm_runtime_model_entry",
        lambda _model: True,
    )
    context = system_routes._build_vllm_runtime_autofix_context(  # noqa: SLF001
        local_models=[{"name": "live:model", "path": "/valid/path"}]
    )
    assert context is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", ["full", "light"])
async def test_external_vllm_selection_needs_no_application_sdk_and_keeps_provider(
    monkeypatch,
    profile,
):
    probe = AsyncMock(return_value=True)
    monkeypatch.setattr(runtime_switch_service, "probe_health_ready", probe)
    monkeypatch.setattr(runtime_switch_service, "probe_until_shutdown", probe)
    original = _snapshot_settings()
    for key, value in {
        "VENOM_RUNTIME_PROFILE": profile,
        "VLLM_START_COMMAND": "/owned/component start",
        "VLLM_ENDPOINT": "http://127.0.0.1:8067/v1",
    }.items():
        monkeypatch.setattr(SETTINGS, key, value)
    monkeypatch.setattr(
        system_routes.system_llm_service.shutil, "which", lambda name: None
    )
    monkeypatch.setattr(
        system_routes.system_llm_service.importlib.util, "find_spec", lambda name: None
    )
    controller = DummyController(
        [
            {
                "name": "vllm",
                "supports": {"start": True, "stop": True},
                "endpoint": SETTINGS.VLLM_ENDPOINT,
            }
        ]
    )
    monkeypatch.setattr(system_routes.system_deps, "_llm_controller", controller)
    monkeypatch.setattr(
        system_routes.system_deps,
        "_model_manager",
        DummyModelManager([{"name": "served-exact", "provider": "vllm"}]),
    )
    monkeypatch.setattr(system_routes.system_deps, "_request_tracer", None)
    monkeypatch.setattr(system_routes.config_manager, "get_config", lambda **kwargs: {})
    updates = {}
    monkeypatch.setattr(
        system_routes.config_manager, "update_config", _capture_update_config(updates)
    )
    try:
        response = await system_routes.set_active_llm_server(
            system_routes.ActiveLlmServerRequest(
                server_name="vllm", model="served-exact"
            )
        )
        assert response["active_server"] == "vllm"
        assert response["active_model"] == "served-exact"
        assert response["runtime_id"] == "vllm@http://127.0.0.1:8067/v1"
        assert SETTINGS.LLM_LOCAL_ENDPOINT == "http://127.0.0.1:8067/v1"
        assert updates["ACTIVE_LLM_SERVER"] == "vllm"
        assert ("vllm", "start") in controller.actions
    finally:
        _restore_settings(original)


@pytest.mark.asyncio
@pytest.mark.parametrize("exact", [True, False])
async def test_coding_guard_returns_readable_detail_and_machine_header(
    monkeypatch, exact
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from venom_core.services.feedback_loop_policy import FeedbackLoopGuardResult

    guard = FeedbackLoopGuardResult(
        False,
        "resource_guard",
        "Za mało pamięci RAM.",
        "feedback_loop_ram_budget_exceeded",
    )
    monkeypatch.setattr(
        system_routes,
        "_evaluate_feedback_loop_resource_guard",
        AsyncMock(return_value=guard),
    )
    request = SimpleNamespace(exact_only=exact)
    available_models = set()
    with pytest.raises(system_routes.HTTPException) as caught:
        await system_routes._resolve_feedback_guarded_selection(
            request=request,
            model_manager=None,
            selected_model="qwen2.5-coder:3b",
            available_models=available_models,
        )
    assert caught.value.detail == "Za mało pamięci RAM."
    assert caught.value.headers["X-Reason-Code"] == "feedback_loop_ram_budget_exceeded"


@pytest.mark.asyncio
@pytest.mark.parametrize("readonly", [False, True])
async def test_runtime_switch_entry_rejects_active_foreign_request_before_drain(
    monkeypatch,
    tmp_path,
    readonly,
):
    from contextlib import nullcontext

    from venom_core.services import runtime_admission

    # Only this isolated ledger is exercised; ambient deployment policy is not
    # a precondition for the writable case. The readonly case tests early refusal.
    monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "preprod" if readonly else "dev")
    monkeypatch.setattr(SETTINGS, "ALLOW_DATA_MUTATION", False)
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    monkeypatch.setenv("UVICORN_WORKERS", "1")
    ledger = runtime_admission.RuntimeAdmission(
        tmp_path / "admission.sqlite3", enabled=True
    )
    monkeypatch.setattr(runtime_admission, "_ADMISSION", ledger)
    entered, release = asyncio.Event(), asyncio.Event()

    async def active_request():
        with ledger.operation(kind="voice_chat", confirm_quiescent=lambda: True):
            entered.set()
            await release.wait()

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "runtime switch must not enter lifecycle while a foreign request is active"
        )

    monkeypatch.setattr(runtime_switch_service, "begin_runtime_switch", forbidden)
    task = asyncio.create_task(active_request())
    entered_wait = asyncio.create_task(entered.wait())
    expected = (
        pytest.raises(PermissionError, match="pre-prod") if readonly else nullcontext()
    )

    async def exercise():
        try:
            done, _ = await asyncio.wait(
                {task, entered_wait}, timeout=2.0, return_when=asyncio.FIRST_COMPLETED
            )
            if task in done:
                await task  # Surface refusal before entered.set(), not a hung event.
            if entered_wait not in done:
                raise TimeoutError("temporary admission request did not enter")
            request = system_routes.ActiveLlmServerRequest(server_name="ollama")
            with pytest.raises(runtime_admission.RuntimeAdmissionError) as error:
                await system_routes._set_active_llm_server_impl(
                    request=request,
                    server_name="ollama",
                    switch_source="test",
                )
            assert error.value.status_code == 409
            assert error.value.detail["code"] == "runtime_busy"
        finally:
            release.set()
            if not entered_wait.done():
                entered_wait.cancel()
            try:
                await asyncio.wait_for(task, timeout=1.0)
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, entered_wait, return_exceptions=True)

    with expected:
        await exercise()
    assert task.done()
    assert entered_wait.done()
    if readonly:
        assert not entered.is_set()
        assert not ledger.database.exists()
