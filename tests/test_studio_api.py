"""Studio reuses Full contracts and owners; all transports/models here are fake."""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import APIRouter, FastAPI, HTTPException, routing
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from venom_core.api import dependencies as deps
from venom_core.api.routes import chat_materials, llm_simple, system_deps
from venom_core.api.schemas.tasks import TaskResponse
from venom_core.api.studio_routes import ROUTE_MODULES, STUDIO_ROUTES, studio_routes
from venom_core.bootstrap.studio_runtime import LazyAudioEngine, StudioRuntime
from venom_core.config import SETTINGS
from venom_core.core.models import TaskStatus
from venom_core.services import model_resources, runtime_admission
from venom_core.services.background_priority import run_drainable_thread
from venom_core.services.chat_audio import synthesize_wav
from venom_core.services.chat_materials import MaterialStore
from venom_core.services.session_store import SessionStore
from venom_core.studio_main import create_app


def test_subset_keeps_full_route_identity_openapi_schemas_and_security(monkeypatch):
    monkeypatch.delenv("NEXT_PUBLIC_FEATURE_SMART_HOME", raising=False)
    reference = FastAPI()
    for module in ROUTE_MODULES:
        reference.include_router(module.router)
    studio = create_app()
    actual = studio.openapi()
    expected = reference.openapi()
    assert set(actual["paths"]) == set(STUDIO_ROUTES)
    for path, methods in STUDIO_ROUTES.items():
        assert set(actual["paths"][path]) == {method.lower() for method in methods}
        for method in methods:
            assert (
                actual["paths"][path][method.lower()]
                == expected["paths"][path][method.lower()]
            )
    for name, schema in actual["components"]["schemas"].items():
        assert schema == expected["components"]["schemas"][name]
    contexts = getattr(routing, "iter_route_contexts", iter)
    source_routes = [
        route for module in ROUTE_MODULES for route in module.router.routes
    ]
    for route in studio_routes():
        assert any(route is original for original in source_routes)
        mounted = next(
            r
            for r in contexts(studio.routes)
            if r.path == route.path and r.methods == route.methods
        )
        assert mounted.endpoint is route.endpoint
        assert mounted.dependency_overrides_provider is studio
        original = next(
            r
            for r in contexts(reference.routes)
            if r.path == route.path and r.methods == route.methods
        )
        assert route.endpoint is original.endpoint
        assert route.dependencies == original.dependencies
    assert "/api/v1/academy/train" not in actual["paths"]
    assert not any(
        "/rider/" in path or "/knowledge/" in path for path in actual["paths"]
    )
    assert "/api/v1/vast/environments/{plan_id}/order" not in actual["paths"]


def test_studio_pilot_mounts_only_the_enabled_smart_life_module(monkeypatch, tmp_path):
    from venom_core.services import module_registry

    manifests = []
    for module_id in ("smart_home", "rider"):
        path = tmp_path / f"{module_id}.json"
        path.write_text(
            json.dumps(
                {
                    "module_id": module_id,
                    "backend": {
                        "router_import": f"fixture_{module_id}:router",
                        "data_policy": {
                            "storage_mode": "core_prefixed",
                            "mutation_guard": "core_environment_policy",
                            "state_files": [],
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        manifests.append(f"manifest:{path}")

    smart_life = APIRouter(prefix="/api/v1/smart-home")

    @smart_life.get("/peek")
    def peek():
        return {"ok": True}

    def load_router(router_import, module_root):
        assert router_import == "fixture_smart_home:router"
        assert module_root == str(tmp_path)
        return smart_life

    router_loader = Mock(side_effect=load_router)
    monkeypatch.setattr(SETTINGS, "API_OPTIONAL_MODULES", ",".join(manifests))
    monkeypatch.setattr(module_registry, "_load_router", router_loader)
    monkeypatch.setenv("NEXT_PUBLIC_FEATURE_SMART_HOME", "false")
    assert set(create_app().openapi()["paths"]) == set(STUDIO_ROUTES)
    router_loader.assert_not_called()

    monkeypatch.setenv("NEXT_PUBLIC_FEATURE_SMART_HOME", "yes")
    app = create_app()
    assert set(app.openapi()["paths"]) == set(STUDIO_ROUTES) | {
        "/api/v1/smart-home/peek",
    }
    router_loader.assert_called_once()
    assert [entry["module_id"] for entry in app.state.optional_module_diagnostics] == [
        "smart_home"
    ]

    monkeypatch.setattr(SETTINGS, "API_OPTIONAL_MODULES", manifests[1])
    assert set(create_app().openapi()["paths"]) == set(STUDIO_ROUTES)
    router_loader.assert_called_once()


def test_import_does_not_boot_full_or_training_optional_modules(tmp_path):
    code = """
import importlib.abc
import sys
class BlockFull(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in {"venom_core.main", "venom_core.api.routes.academy", "venom_core.api.routes.benchmark", "venom_core.api.routes.nodes", "venom_core.api.routes.calendar", "venom_core.api.routes.models_introspection", "venom_core.api.routes.vast_environments"}:
            raise AssertionError("Studio imported " + fullname)
sys.meta_path.insert(0, BlockFull())
from venom_core.studio_main import app
assert app.title == "Venom Studio"
"""
    environment = dict(os.environ, MEMORY_ROOT=str(tmp_path))
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=environment,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def studio(monkeypatch, tmp_path):
    from venom_core.core import (
        llm_server_controller,
        model_manager,
        model_registry,
        service_monitor,
    )

    monkeypatch.setattr(SETTINGS, "MEMORY_ROOT", str(tmp_path / "memory"))
    monkeypatch.setattr(
        SETTINGS, "STATE_FILE_PATH", str(tmp_path / "memory/state.json")
    )
    monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "dev")
    monkeypatch.setattr(SETTINGS, "ENABLE_AUDIO_INTERFACE", True)
    monkeypatch.setattr(SETTINGS, "LLM_WARMUP_ON_STARTUP", False)
    monkeypatch.setattr(SETTINGS, "STUDIO_EMBEDDING_PROCESS", False)
    monkeypatch.setattr(SETTINGS, "STUDIO_EMBEDDING_IDLE_SECONDS", 0)
    monkeypatch.setattr(
        llm_server_controller, "LlmServerController", lambda *args: object()
    )
    monkeypatch.setattr(model_manager, "ModelManager", lambda **kwargs: object())
    monkeypatch.setattr(model_registry, "ModelRegistry", lambda: object())
    monkeypatch.setattr(service_monitor, "ServiceRegistry", lambda: object())
    monitor = SimpleNamespace(
        get_summary=lambda: {"system_healthy": True},
        get_memory_metrics=lambda: dict.fromkeys(
            [
                "memory_usage_mb",
                "memory_total_mb",
                "memory_usage_percent",
                "vram_usage_mb",
                "vram_total_mb",
                "vram_usage_percent",
            ],
            0,
        ),
    )
    monkeypatch.setattr(service_monitor, "ServiceHealthMonitor", lambda *args: monitor)
    events = []
    monkeypatch.setattr(
        model_resources, "prepare_registered_models", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        model_resources,
        "release_registered_models",
        lambda: events.append("released") or [],
    )
    monkeypatch.setattr(
        StudioRuntime,
        "_create_audio",
        staticmethod(
            lambda: (
                events.append("audio-created")
                or SimpleNamespace(
                    voice=SimpleNamespace(
                        is_fallback_mode=False, output_sample_rate=16000
                    ),
                    speak=AsyncMock(return_value=b"\x00\x00"),
                    transcribe_checked=AsyncMock(return_value="dictated"),
                )
            )
        ),
    )
    runtime = StudioRuntime()
    app = create_app(lambda: runtime)
    return app, runtime, events


def test_minimal_start_shared_namespace_history_and_lazy_audio(studio):
    app, runtime, events = studio
    previous_state = deps._state_manager
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert runtime.orchestrator is None
        assert runtime.vector_store is None
        assert events == []
        assert deps.get_state_manager() is runtime.state_manager
        assert deps.get_session_store() is runtime.session_store
        assert system_deps.get_state_manager() is runtime.state_manager
        assert runtime.state_manager._state_file_path == Path(SETTINGS.STATE_FILE_PATH)
        assert (
            runtime.session_store._store_path
            == Path(SETTINGS.MEMORY_ROOT) / "session_store.json"
        )
        assert client.get("/healthz").json() == {
            "status": "ok",
            "component": "venom-core",
        }
        assert client.get("/api/v1/system/status").json()["system_healthy"] is True
        assert client.get("/api/v1/memory/session/one").json()["history"] == []
        audio = client.post(
            "/api/v1/chat/audio/transcribe?session_id=one",
            content=b"\x00\x00",
            headers={"content-type": "application/octet-stream"},
        )
        assert audio.json()["text"] == "dictated"
        speech = client.post(
            "/api/v1/chat/audio/speak", json={"session_id": "one", "text": "answer"}
        )
        assert speech.status_code == 200
        assert speech.content[:4] == b"RIFF"
        assert speech.headers["x-content-type-options"] == "nosniff"
        assert events == ["audio-created"]
        assert runtime.orchestrator is None
        assert runtime.vector_store is None
    assert events[-1] == "released"
    assert deps._state_manager is previous_state
    assert not app.dependency_overrides
    assert runtime.request_tracer._watchdog_task is None


def test_studio_releases_models_for_verified_training_lease(
    studio, monkeypatch, tmp_path
):
    from venom_core.services import runtime_release_service

    app, _, _ = studio
    admission = runtime_admission.RuntimeAdmission(tmp_path / "gpu.sqlite3")
    claim_host = Mock(wraps=admission.claim_host)
    monkeypatch.setattr(admission, "claim_host", claim_host)
    monkeypatch.setattr(runtime_admission, "_ADMISSION", admission)
    monkeypatch.setattr(
        runtime_release_service, "memory_snapshot", lambda: {"gpu": [], "rss_mib": 100}
    )
    from venom_core.core import llm_server_controller

    monkeypatch.setattr(
        llm_server_controller,
        "LlmServerController",
        lambda _settings: SimpleNamespace(list_servers=lambda: []),
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        claim_host.assert_called_once_with()
        lease = admission.acquire(
            owner=runtime_admission.ACADEMY_TRAINING_OWNER,
            run_id="studio",
            engine="omni-training",
            model="omni",
        )
        try:
            path = "/api/v1/system/models/release"
            assert (
                client.post(
                    path,
                    headers={runtime_release_service.TRAINING_CLEANUP_HEADER: "a" * 32},
                ).status_code
                == 409
            )
            headers = {
                runtime_release_service.TRAINING_CLEANUP_HEADER: lease.training_cleanup_capability()
            }
            shared_headers = {
                **headers,
                "X-Venom-Proxy": "1",
                "X-Venom-Client-Address": "192.168.0.5",
            }
            assert client.post(path, headers=shared_headers).status_code == 403
            response = client.post(path, headers=headers)
            assert response.status_code == 200
            assert response.json()["training_lease_verified"] is True
            assert (
                admission.snapshot()["owner"]
                == runtime_admission.ACADEMY_TRAINING_OWNER
            )
        finally:
            assert lease.release()


def test_direct_same_wire_durable_history_and_header_identity(studio, monkeypatch):
    app, runtime, _ = studio
    identity = str(uuid4())

    async def fake_service(
        request, *, operator_can_remember, get_operator_vector_store
    ):
        assert operator_can_remember is True
        assert callable(get_operator_vector_store)
        assert request.content == "Original prompt"

        async def chunks():
            yield (
                "event: content\ndata: "
                + json.dumps({"text": "Persisted answer"})
                + "\n\n"
            )
            yield (
                "event: done\ndata: "
                + json.dumps({"cost": {"state": "unknown"}})
                + "\n\n"
            )

        return StreamingResponse(
            chunks(), media_type="text/event-stream", headers={"x-request-id": identity}
        )

    monkeypatch.setattr(llm_simple, "stream_simple_chat_service", fake_service)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/v1/llm/simple/stream",
            json={
                "content": "Original prompt",
                "session_id": "one",
                "model": "fixture",
            },
        )
        assert response.headers["x-request-id"] == identity
        assert "unknown" in response.text
        assert "event: done" in response.text
        history = client.get("/api/v1/memory/session/one").json()["history"]
        assert [item["content"] for item in history] == [
            "Original prompt",
            "Persisted answer",
        ]
        assert {item["request_id"] for item in history} == {identity}
        assert SessionStore().get_history("one") == history
        assert runtime.orchestrator is None


def test_material_guard_preprod_origin_and_openrouter_quote_are_unchanged(
    studio, monkeypatch, tmp_path
):
    app, _, _ = studio
    monkeypatch.setattr(
        chat_materials, "MaterialStore", lambda: MaterialStore(tmp_path / "materials")
    )
    quote = {"quote_token": "fixture-only", "estimated_usd": "0.001"}
    from venom_core.services import openrouter_chat

    monkeypatch.setattr(openrouter_chat, "quote", lambda request: quote)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        upload = "/api/v1/chat/materials?session_id=one&name=note.txt"
        denied = client.post(
            upload,
            content=b"hi",
            headers={"content-type": "text/plain", "origin": "https://foreign.invalid"},
        )
        assert denied.status_code == 403
        monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "preprod")
        monkeypatch.setattr(SETTINGS, "ALLOW_DATA_MUTATION", False)
        assert (
            client.post(
                upload, content=b"hi", headers={"content-type": "text/plain"}
            ).json()["detail"]["reason_code"]
            == "material_environment_read_only"
        )
        monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "dev")
        created = client.post(
            upload, content=b"inert", headers={"content-type": "text/plain"}
        ).json()
        assert (
            client.get(created["preview_url"]).headers["x-content-type-options"]
            == "nosniff"
        )
        foreign = created["preview_url"].replace("session_id=one", "session_id=other")
        assert client.get(foreign).status_code == 404
        response = client.post(
            "/api/v1/openrouter/quote",
            json={"content": "quote", "session_id": "one", "model": "fixture/free"},
        )
        assert response.status_code == 200
        assert response.json() == quote


@pytest.mark.asyncio
async def test_external_requests_cannot_bypass_route_or_proxy_guards():
    import httpx

    app = create_app()
    transport = httpx.ASGITransport(app, client=("203.0.113.9", 1))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as client:
        headers = {
            "x-venom-proxy": "1",
            "x-venom-client-address": "127.0.0.1",
            "x-venom-shared-entry": "0",
        }
        assert (
            await client.get("/api/v1/openrouter/status", headers=headers)
        ).status_code == 403
        assert (
            await client.get("/api/v1/chat/materials?session_id=x", headers=headers)
        ).status_code == 403


@pytest.mark.asyncio
async def test_lazy_owners_construct_once_and_reuse_vector_store(studio, monkeypatch):
    app, runtime, _ = studio
    from venom_core.core import orchestrator
    from venom_core.memory import vector_store

    vectors = []

    def make_vector():
        value = object()
        vectors.append(value)
        return value

    constructed = []

    def make_orchestrator(state, **kwargs):
        constructed.append(kwargs)
        return SimpleNamespace(active_tasks={}, emergency_stop=AsyncMock())

    monkeypatch.setattr(vector_store, "VectorStore", make_vector)
    monkeypatch.setattr(orchestrator, "Orchestrator", make_orchestrator)
    async with app.router.lifespan_context(app):
        vector = await runtime.get_vector_store()
        first, second = await asyncio.gather(
            runtime.get_orchestrator(), runtime.get_orchestrator()
        )
        assert first is second
        assert len(vectors) == len(constructed) == 1
        assert constructed[0]["vector_store"] is vector
        assert constructed[0]["session_store"] is runtime.session_store
        assert constructed[0]["request_tracer"] is runtime.request_tracer


@pytest.mark.asyncio
async def test_shutdown_waits_for_audio_native_worker_and_blocks_new_capture(
    monkeypatch,
):
    started, retire = threading.Event(), threading.Event()
    released = []

    @model_resources.model_operation
    async def work(text):
        def native():
            started.set()
            assert retire.wait(5)
            return b"\x00\x00"

        return await run_drainable_thread(native)

    native = SimpleNamespace(
        speak=work,
        voice=SimpleNamespace(is_fallback_mode=False, output_sample_rate=16000),
    )
    audio = LazyAudioEngine(lambda: native)
    runtime = StudioRuntime()
    runtime.audio_engine = audio
    runtime._owned_runtime = True
    monkeypatch.setattr(
        model_resources,
        "release_registered_models",
        lambda: released.append("released") or [],
    )
    request = asyncio.create_task(synthesize_wav(audio, "text"))
    await asyncio.to_thread(started.wait, 5)
    assert started.is_set()
    request.cancel()
    closing = asyncio.create_task(runtime.close())
    await asyncio.sleep(0.03)
    assert not closing.done()
    assert not released
    with pytest.raises(HTTPException):
        await audio.speak("new")
    retire.set()
    with pytest.raises(asyncio.CancelledError):
        await request
    await closing
    assert released == ["released"]


@pytest.mark.parametrize("intent", ["GENERAL_CHAT", "COMPLEX_PLANNING"])
def test_normal_and_maf_keep_original_submit_sse_and_scoped_stop(
    studio, monkeypatch, intent
):
    app, runtime, _ = studio
    from venom_core.core import orchestrator
    from venom_core.memory import vector_store

    calls = []

    async def submit(request):
        calls.append(request)
        task = runtime.state_manager.create_task(request.content)
        task.status = TaskStatus.PROCESSING
        task.result = "partial"
        task.context_history = {"session": {"session_id": request.session_id}}
        return TaskResponse(task_id=task.id, status="PROCESSING")

    async def abort(task_id, *, session_id):
        assert session_id == "one"
        calls.append(task_id)
        await runtime.state_manager.update_status(
            task_id, TaskStatus.FAILED, result="cancelled"
        )
        return {"success": True}

    fake = SimpleNamespace(
        submit_task=submit,
        abort_task=abort,
        active_tasks={},
        emergency_stop=AsyncMock(),
    )
    monkeypatch.setattr(vector_store, "VectorStore", lambda: object())

    def make_orchestrator(state, **kwargs):
        fake.state_manager = state
        return fake

    monkeypatch.setattr(orchestrator, "Orchestrator", make_orchestrator)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/api/v1/tasks",
            json={
                "content": "normal task",
                "session_id": "one",
                "forced_intent": intent,
                "expected_runtime_id": "expected",
            },
        )
        assert response.status_code == 201
        identity = response.json()["task_id"]
        assert calls[0].forced_intent == intent
        assert calls[0].expected_runtime_id == "expected"
        endpoint = "/api/v1/chat/tasks/" + identity + "/cancel"
        assert client.post(endpoint, json={"session_id": "other"}).status_code == 404
        assert len(calls) == 1
        assert (
            client.post(endpoint, json={"session_id": "one"}).json()["status"]
            == "cancelled"
        )
        assert (
            client.post(endpoint, json={"session_id": "one"}).json()["status"]
            == "already_finished"
        )
        assert client.get("/api/v1/tasks/" + identity).json()["status"] == "FAILED"
        assert (
            "event:task_finished"
            in client.get("/api/v1/tasks/" + identity + "/stream").text
        )


@pytest.mark.asyncio
async def test_cleanup_error_still_flushes_state_and_restores_owners(
    studio, monkeypatch
):
    app, runtime, _ = studio
    previous = deps._state_manager
    state_flush = AsyncMock()
    monkeypatch.setattr(
        model_resources,
        "release_registered_models",
        lambda: [{"category": "stt", "verified": False}],
    )
    with pytest.raises(RuntimeError, match="studio_model_resources_not_released"):
        async with app.router.lifespan_context(app):
            runtime.state_manager.shutdown = state_flush
    state_flush.assert_awaited_once()
    assert deps._state_manager is previous
    assert runtime.request_tracer._watchdog_task is None


@pytest.mark.asyncio
async def test_cancelled_stop_and_concurrent_stop_both_drain_native_cleanup(
    monkeypatch,
):
    started, retire = threading.Event(), threading.Event()
    events = []
    runtime = StudioRuntime()
    runtime._owned_runtime = True
    runtime.state_manager = SimpleNamespace(shutdown=AsyncMock())

    def release():
        started.set()
        assert retire.wait(5)
        events.append("retired")
        return []

    monkeypatch.setattr(model_resources, "release_registered_models", release)
    first = asyncio.create_task(runtime.close())
    await asyncio.to_thread(started.wait, 5)
    assert started.is_set()
    first.cancel()
    second = asyncio.create_task(runtime.close())
    await asyncio.sleep(0.02)
    assert not first.done()
    assert not second.done()
    assert not events
    retire.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert events == ["retired"]
    runtime.state_manager.shutdown.assert_awaited_once()


@pytest.mark.asyncio
async def test_disabled_audio_and_failed_lazy_constructor_are_explicit(
    studio, monkeypatch
):
    app, runtime, events = studio
    monkeypatch.setattr(SETTINGS, "ENABLE_AUDIO_INTERFACE", False)
    async with app.router.lifespan_context(app):
        assert app.state.audio_engine is None
        assert events == []
    failed = LazyAudioEngine(lambda: None)
    with pytest.raises(HTTPException) as error:
        await failed.speak("hello")
    assert error.value.detail == {"reason_code": "audio_not_ready"}


@pytest.mark.asyncio
async def test_audio_factory_uses_configured_host_constructor_without_warmup(
    monkeypatch,
):
    from venom_core.perception import audio_engine

    created = []
    monkeypatch.setattr(SETTINGS, "ENABLE_AUDIO_INTERFACE", True)

    def construct(**kwargs):
        created.append(kwargs)
        return object()

    monkeypatch.setattr(audio_engine, "AudioEngine", construct)
    assert StudioRuntime._create_audio() is not None
    assert created[0]["whisper_model_size"] == SETTINGS.WHISPER_MODEL_SIZE
    assert created[0]["tts_model_path"] == SETTINGS.TTS_MODEL_PATH


def test_studio_excludes_unexposed_classic_controls_and_global_history():
    paths = create_app().openapi()["paths"]
    assert set(paths["/api/v1/tasks"]) == {"post"}
    for path in (
        "/api/v1/memory/global",
        "/api/v1/history/requests",
        "/api/v1/history/requests/{request_id}",
        "/api/v1/feedback",
        "/api/v1/models/{model_name}/config",
        "/api/v1/system/vast-chat",
        "/api/v1/system/vast-chat/attach",
        "/api/v1/system/vast-chat/detach",
    ):
        assert path not in paths
    # Reachable session history, original streaming, ingestion and model apply remain.
    assert "get" in paths["/api/v1/memory/session/{session_id}"]
    assert "get" in paths["/api/v1/tasks/{task_id}/stream"]
    assert "post" in paths["/api/v1/memory/ingest"]
    assert "post" in paths["/api/v1/system/llm-runtime/active"]


@pytest.mark.parametrize("host, expected", [("127.0.0.1", 200), ("192.0.2.1", 403)])
def test_theme_persistence_uses_shared_config_handler_and_localhost_guard(
    studio, monkeypatch, host, expected
):
    from venom_core.api.routes import system_config

    app, _, _ = studio
    writes = []

    def update(updates):
        writes.append(updates)
        return {"success": True, "changed_keys": list(updates)}

    monkeypatch.setattr(system_config.config_manager, "update_config", update)
    with TestClient(app, client=(host, 50000)) as client:
        response = client.post(
            "/api/v1/config/runtime",
            json={"updates": {"UI_THEME_DEFAULT": "venom-light"}},
        )
    assert response.status_code == expected
    assert writes == ([{"UI_THEME_DEFAULT": "venom-light"}] if expected == 200 else [])
    if expected == 200:
        assert response.json()["updated_keys"] == ["UI_THEME_DEFAULT"]


@pytest.mark.asyncio
async def test_studio_embedding_expiry_preserves_lazy_shared_store(studio, monkeypatch):
    from venom_core.memory import vector_store

    app, runtime, _ = studio
    runtime._embedding_idle_seconds = 1
    checked = asyncio.Event()
    loop = asyncio.get_running_loop()
    store = SimpleNamespace()
    constructed = Mock(return_value=store)

    def signal_checked():
        loop.call_soon_threadsafe(checked.set)

    release = Mock(side_effect=[RuntimeError("temporarily unavailable"), None])

    def release_after_idle():
        release()
        signal_checked()

    def make_vector(embedding_service):
        store.embedding_service = embedding_service
        monkeypatch.setattr(
            embedding_service,
            "release_if_idle",
            release_after_idle,
        )
        return constructed()

    monkeypatch.setattr(vector_store, "VectorStore", make_vector)
    async with app.router.lifespan_context(app):
        constructed.assert_not_called()
        assert await runtime.get_vector_store() is store
        assert store.embedding_service._idle_seconds == 1
        await asyncio.wait_for(checked.wait(), timeout=3)
        assert await runtime.get_vector_store() is store
        constructed.assert_called_once()
        assert release.call_count == 2
    assert runtime._embedding_idle_task.cancelled()


@pytest.mark.asyncio
async def test_studio_process_embedding_owner_uses_shared_memory_path(
    studio, monkeypatch
):
    from venom_core.memory.embedding_process import ProcessEmbeddingService

    monkeypatch.setattr(SETTINGS, "STUDIO_EMBEDDING_PROCESS", True)
    monkeypatch.setattr(SETTINGS, "FORCE_LOCAL_MODEL", True)
    runtime = StudioRuntime()
    assert runtime._embedding_idle_seconds == 120
    app = create_app(lambda: runtime)
    async with app.router.lifespan_context(app):
        store = await runtime.get_vector_store()
        assert store.db_path == Path(SETTINGS.MEMORY_ROOT) / "lancedb"
        assert isinstance(store.embedding_service, ProcessEmbeddingService)
        assert store.embedding_service._worker is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("active_server", "provider", "host_local", "endpoint", "keep_alive", "send"),
    [
        ("ollama", "ollama", None, "http://127.0.0.1:11434/v1", "-1", True),
        ("ollama", "ollama", False, "http://127.0.0.1:11434/v1", "-1", False),
        ("ollama", "ollama", None, "https://elsewhere.example/v1", "-1", False),
        ("none", "ollama", None, "http://localhost:11434/v1", "-1", False),
        ("openrouter", "openrouter", None, "https://example/v1", "-1", False),
        ("ollama", "ollama", None, "http://localhost:11434/v1", "0", False),
    ],
)
async def test_studio_preloads_only_the_resident_loopback_model(
    monkeypatch, active_server, provider, host_local, endpoint, keep_alive, send
):
    from venom_core.services import llm_runtime_selection
    from venom_core.utils import llm_runtime

    monkeypatch.setattr(SETTINGS, "ACTIVE_LLM_SERVER", active_server)
    monkeypatch.setattr(SETTINGS, "LLM_KEEP_ALIVE", keep_alive)
    monkeypatch.setattr(SETTINGS, "OLLAMA_CONTEXT_LENGTH", 4096)
    monkeypatch.setattr(
        llm_runtime_selection,
        "get_active_llm_runtime",
        lambda: llm_runtime.LLMRuntimeInfo(
            provider=provider,
            model_name="gemma4:e4b",
            endpoint=endpoint,
            service_type="local",
            mode="LOCAL",
            host_local=host_local,
        ),
    )
    response = Mock()
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = response
    factory = Mock(return_value=client)
    monkeypatch.setattr(httpx, "AsyncClient", factory)

    await StudioRuntime._preload_local_ollama()

    if send:
        client.post.assert_awaited_once()
        (url,), kwargs = client.post.await_args
        assert url == "http://127.0.0.1:11434/api/generate"
        payload = kwargs["json"]
        assert payload["model"] == "gemma4:e4b"
        assert payload["keep_alive"] == -1
        assert payload["options"]["num_ctx"] == 4096
        assert "prompt" not in payload
        factory.assert_called_once_with(trust_env=False, timeout=None)
    else:
        factory.assert_not_called()


@pytest.mark.asyncio
async def test_studio_waits_for_model_preload_before_serving_without_warming_audio(
    studio, monkeypatch
):
    app, runtime, _ = studio
    monkeypatch.setattr(SETTINGS, "LLM_WARMUP_ON_STARTUP", True)
    preload = AsyncMock()
    monkeypatch.setattr(runtime, "_preload_local_ollama", preload)
    async with app.router.lifespan_context(app):
        preload.assert_awaited_once()
        assert runtime.audio_engine._instance is None
        assert runtime.vector_store is None
        assert runtime.orchestrator is None


def _simulation_route():
    return f"/api/v1/studio/operation-simulations/{uuid4()}"


def _simulation_client(host="127.0.0.1"):
    return TestClient(
        create_app(), base_url="http://127.0.0.1:8812", client=(host, 35900)
    )


@pytest.fixture
def simulation_root(monkeypatch, tmp_path):
    monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "dev")
    monkeypatch.setenv("VENOM_STUDIO_OPERATION_SIMULATOR", "1")
    monkeypatch.delenv("VENOM_STUDIO_OPERATION_FILE_PILOT", raising=False)
    root = tmp_path / "simulator-state"
    monkeypatch.setenv("VENOM_RUNTIME_STATE_ROOT", str(root))
    return root


def _simulation_preview(client, route, value, *, expected=None, lose_receipt=False):
    response = client.post(
        route,
        json={
            "kind": "preview",
            "expected": expected,
            "value": value,
            "loseReceipt": lose_receipt,
        },
    )
    assert response.status_code == 200
    return response.json()


def _simulation_command(client, route, kind, expected):
    response = client.post(route, json={"kind": kind, "expected": expected})
    assert response.status_code == 200
    return response.json()


def _simulation_identity(result):
    operation = result["state"]["operation"]
    return {key: operation[key] for key in ("id", "revision")}


def test_studio_simulator_rejects_disabled_remote_and_cross_site(
    simulation_root, monkeypatch
):
    route = _simulation_route()
    client = _simulation_client()
    monkeypatch.delenv("VENOM_STUDIO_OPERATION_SIMULATOR")
    assert client.get(route).status_code == 404
    monkeypatch.setenv("VENOM_STUDIO_OPERATION_FILE_PILOT", "1")
    assert client.get(route).status_code == 404
    monkeypatch.setenv("VENOM_STUDIO_OPERATION_SIMULATOR", "1")
    for role in ("preprod", "prod"):
        monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", role)
        assert client.get(route).status_code == 404
    monkeypatch.setattr(SETTINGS, "ENVIRONMENT_ROLE", "dev")
    assert _simulation_client("192.0.2.1").get(route).status_code == 403
    for headers in [
        {"origin": "http://example.test"},
        {"origin": "http://127.0.0.1:3100"},
        {"sec-fetch-site": "same-site"},
        {
            "x-venom-proxy": "1",
            "x-venom-client-address": "127.0.0.1",
            "x-venom-shared-entry": "1",
        },
    ]:
        assert client.get(route, headers=headers).status_code == 403
    assert not simulation_root.exists()
    assert (
        client.get(
            route,
            headers={
                "origin": "http://127.0.0.1:8812",
                "sec-fetch-site": "same-origin",
            },
        ).status_code
        == 200
    )


def test_studio_simulator_rejects_modified_unreviewed_arguments(simulation_root):
    route = _simulation_route()
    client = _simulation_client()
    for data in [
        {"kind": "preview", "expected": None, "value": "27", "loseReceipt": False},
        {"kind": "preview", "expected": None, "value": 10001, "loseReceipt": False},
        {
            "kind": "confirm",
            "expected": {"id": str(uuid4()), "revision": 1},
            "value": 27,
        },
    ]:
        assert client.post(route, json=data).status_code == 422
    assert client.get(route).json()["state"] == {
        "mode": "simulation",
        "value": 20,
        "writes": 0,
        "operation": None,
    }


@pytest.mark.parametrize("lose_receipt", [False, True])
def test_studio_simulator_commits_once_and_restores_exact_receipt(
    simulation_root, lose_receipt
):
    route = _simulation_route()
    client = _simulation_client()
    started = _simulation_preview(client, route, 22)
    original = _simulation_identity(started)
    assert started["state"]["writes"] == 0
    assert started["state"]["operation"]["receipt"] is None
    editing = _simulation_command(client, route, "edit", original)
    assert editing["state"]["operation"]["status"] == "editing"
    updated = _simulation_preview(
        client,
        route,
        24,
        expected=_simulation_identity(editing),
        lose_receipt=lose_receipt,
    )
    current = _simulation_identity(updated)
    assert current == {"id": original["id"], "revision": 2}
    stale = _simulation_command(client, route, "confirm", original)
    assert stale["changed"] is False
    assert stale["state"]["writes"] == 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_simulation_command, client, route, "confirm", current)
            for _ in range(2)
        ]
        results = [future.result(timeout=10) for future in futures]
    assert sorted(result["changed"] for result in results) == [False, True]
    first_state = results[0]["state"]
    assert results[1]["state"] == first_state
    assert first_state["writes"] == 1
    assert first_state["value"] == 24
    operation = first_state["operation"]
    assert operation["status"] == ("receiptPending" if lose_receipt else "confirmed")
    assert (operation["receipt"] is None) is lose_receipt
    assert _simulation_client().get(route).json()["state"] == first_state

    db_path = simulation_root / "studio-operation-simulator.sqlite3"
    with closing(sqlite3.connect(db_path)) as db:
        records = db.execute(
            "SELECT operation_id, revision, value, receipt_id FROM simulated_writes"
        ).fetchall()
    assert records == [
        (
            current["id"].replace("-", ""),
            2,
            24,
            operation["receipt"].replace("-", "") if operation["receipt"] else None,
        )
    ]


def test_studio_simulator_cancelled_preview_and_previous_trial_remain_inert(
    simulation_root,
):
    route = _simulation_route()
    client = _simulation_client()
    previous = _simulation_identity(_simulation_preview(client, route, 22))
    assert _simulation_command(client, route, "restart", previous)["changed"] is False
    assert _simulation_command(client, route, "cancel", previous)["changed"] is True
    assert _simulation_command(client, route, "confirm", previous)["changed"] is False
    assert _simulation_command(client, route, "restart", previous)["changed"] is True
    new = _simulation_preview(client, route, 27)
    assert _simulation_identity(new)["id"] != previous["id"]
    assert _simulation_command(client, route, "confirm", previous)["changed"] is False
    assert new["state"]["writes"] == 0
    assert (
        _simulation_client().get(_simulation_route()).json()["state"]["operation"]
        is None
    )


def test_studio_file_pilot_only_publishes_the_current_review_once(
    simulation_root, monkeypatch
):
    monkeypatch.setenv("VENOM_STUDIO_OPERATION_FILE_PILOT", "1")
    route = _simulation_route()
    client = _simulation_client()
    target = simulation_root / "studio-operation-file-pilot/ST-01.json"
    assert client.get(route).json()["state"]["mode"] == "filePilot"
    assert _simulation_preview(client, route, 22, lose_receipt=True)["changed"] is False
    cancelled = _simulation_identity(_simulation_preview(client, route, 23))
    _simulation_command(client, route, "cancel", cancelled)
    assert _simulation_command(client, route, "confirm", cancelled)["changed"] is False
    _simulation_command(client, route, "restart", cancelled)

    original = _simulation_identity(_simulation_preview(client, route, 22))
    editing = _simulation_command(client, route, "edit", original)
    current = _simulation_identity(
        _simulation_preview(client, route, 24, expected=_simulation_identity(editing))
    )
    assert _simulation_command(client, route, "confirm", original)["changed"] is False
    assert not target.parent.exists()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_simulation_command, client, route, "confirm", current)
            for _ in range(2)
        ]
        results = [future.result(timeout=10) for future in futures]
    assert sorted(result["changed"] for result in results) == [False, True]
    state = results[0]["state"]
    assert results[1]["state"] == state
    assert state["value"] == 24
    assert state["writes"] == 1
    assert state["operation"]["status"] == "confirmed"
    receipt = state["operation"]["receipt"]
    assert receipt
    assert receipt != current["id"]

    before = target.stat()
    contents = target.read_bytes()
    assert json.loads(contents) == {
        "simulation_id": route.rsplit("/", 1)[-1],
        "operation_id": current["id"],
        "revision": 2,
        "before": 20,
        "value": 24,
        "receipt_id": receipt,
    }
    restarted = _simulation_client()
    assert _simulation_command(restarted, route, "confirm", current)["changed"] is False
    assert _simulation_command(restarted, route, "restart", current)["changed"] is False
    assert restarted.get(route).json()["state"] == state
    proposals = simulation_root / "studio-operation-file-pilot-proposals.sqlite3"
    with closing(sqlite3.connect(proposals)) as db, db:
        db.execute("DELETE FROM proposals")
    assert restarted.get(route).json()["state"] == state
    assert _simulation_command(restarted, route, "confirm", current)["changed"] is False
    blocked = _simulation_preview(restarted, _simulation_route(), 99)
    assert blocked["changed"] is False
    assert blocked["state"]["operation"] is None
    assert target.read_bytes() == contents
    assert (target.stat().st_ino, target.stat().st_mtime_ns) == (
        before.st_ino,
        before.st_mtime_ns,
    )
    assert [path.name for path in target.parent.iterdir()] == ["ST-01.json"]


def test_studio_file_pilot_keeps_published_entry_after_uncertain_response(
    simulation_root, monkeypatch
):
    from venom_core.services import studio_operation_file_pilot

    monkeypatch.setenv("VENOM_STUDIO_OPERATION_FILE_PILOT", "1")
    route = _simulation_route()
    client = _simulation_client()
    current = _simulation_identity(_simulation_preview(client, route, 24))
    execute = studio_operation_file_pilot.StudioOperationFilePilot.execute

    def publish_then_interrupt(self, simulation, operation):
        execute(self, simulation, operation)
        raise OSError("pilot_response_interrupted")

    with monkeypatch.context() as faults:
        faults.setattr(
            studio_operation_file_pilot.StudioOperationFilePilot,
            "execute",
            publish_then_interrupt,
        )
        interrupted = client.post(route, json={"kind": "confirm", "expected": current})
        assert interrupted.status_code == 503
        assert interrupted.json() == {"detail": "studio_operation_storage_unavailable"}

    target = simulation_root / "studio-operation-file-pilot/ST-01.json"
    saved = json.loads(target.read_text())
    recovered = _simulation_client()
    replay = _simulation_command(recovered, route, "confirm", current)
    assert replay["changed"] is False
    assert replay["state"]["writes"] == 1
    assert replay["state"]["operation"]["receipt"] == saved["receipt_id"]


def test_studio_simulator_reports_unavailable_sqlite_storage(simulation_root):
    route = _simulation_route()
    client = _simulation_client()
    simulation_root.mkdir()
    database = simulation_root / "studio-operation-simulator.sqlite3"
    invalid_sqlite = b"invalid SQLite database"
    database.write_bytes(invalid_sqlite)
    proposal = {"kind": "preview", "expected": None, "value": 24, "loseReceipt": False}

    for result in (client.get(route), client.post(route, json=proposal)):
        assert result.status_code == 503
        assert result.json() == {"detail": "studio_operation_storage_unavailable"}

    assert database.read_bytes() == invalid_sqlite


@pytest.mark.parametrize("linked", [True, False])
def test_studio_file_pilot_refuses_invalid_entries(
    simulation_root, tmp_path, monkeypatch, linked
):
    from venom_core.api.schemas.studio_operation_simulation import (
        StudioSimulationOperation,
    )
    from venom_core.services.studio_operation_file_pilot import StudioOperationFilePilot

    monkeypatch.setenv("VENOM_STUDIO_OPERATION_FILE_PILOT", "1")
    route = _simulation_route()
    client = _simulation_client()
    started = _simulation_preview(client, route, 24)
    current = _simulation_identity(started)
    directory = simulation_root / "studio-operation-file-pilot"
    directory.mkdir()
    target = directory / "ST-01.json"
    external = tmp_path / "existing.json"
    if linked:
        external.write_text('{"untouched":true}')
        target.symlink_to(external)
    else:
        target.write_text("invalid json")

    for result in (
        client.get(route),
        client.post(route, json={"kind": "confirm", "expected": current}),
    ):
        assert result.status_code == 503
        assert result.json() == {"detail": "studio_operation_storage_unavailable"}

    if linked:
        # Exercise publication independently of the snapshot's read guard.
        operation = StudioSimulationOperation.model_validate(
            started["state"]["operation"]
        )
        simulation = UUID(route.rsplit("/", 1)[-1])
        publish = StudioOperationFilePilot(directory).execute
        with pytest.raises(FileExistsError):
            publish(simulation, operation)
        assert target.is_symlink()
        assert external.read_text() == '{"untouched":true}'
    else:
        assert target.read_text() == "invalid json"
    assert list(directory.iterdir()) == [target]
