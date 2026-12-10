"""Global resource release uses inert model owners, daemons and device hooks."""

import asyncio
import threading
import weakref
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from venom_core.services import model_resources as resources
from venom_core.services import runtime_admission as admission_module
from venom_core.services import runtime_release_service as service
from venom_core.services.runtime_admission import (
    RuntimeAdmission,
    RuntimeAdmissionError,
)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(resources, "_OWNERS", weakref.WeakKeyDictionary())
    monkeypatch.setattr(resources, "_ACTIVE", 0)
    monkeypatch.setattr(resources, "_RELEASING", False)
    admission = RuntimeAdmission(tmp_path / "admission.sqlite3")
    monkeypatch.setattr(admission_module, "_ADMISSION", admission)
    monkeypatch.setattr(service, "memory_snapshot", lambda: {"rss_mib": 100, "gpu": []})
    return admission


def uncertain(admission):
    def exercise_operation():
        with admission.operation(
            kind="runtime_switch",
            mutation=True,
            runtime_identity="ollama@http://127.0.0.1:11434",
        ):
            raise RuntimeError("transport lost")

    with pytest.raises(RuntimeError):
        exercise_operation()


def test_cleanup_is_exclusive_and_cannot_generate_or_clear_live_work(world):
    uncertain(world)
    with world.operation(kind="cleanup", mutation=True, _cleanup=True):

        def exercise_operation():
            with world.operation(kind="generation"):
                pytest.fail("cleanup must not generate")

        with pytest.raises(RuntimeAdmissionError):
            exercise_operation()
        failures = []

        def attempt():
            try:
                with world.operation(kind="generation"):
                    failures.append("admitted")
            except RuntimeAdmissionError:
                pass

        worker = threading.Thread(target=attempt)
        worker.start()
        worker.join(2)
        assert failures == []
        assert world.recover(confirm_quiescent=lambda: False) is False
        assert world.recover(confirm_quiescent=lambda: True) is True
        assert world.snapshot()["active_operations"] == 1
    assert world.snapshot()["status"] == "available"


def test_cleanup_never_erases_an_active_lease_or_host_operation(world):
    with world.operation(kind="generation"):

        def exercise_operation():
            with world.operation(kind="cleanup", mutation=True, _cleanup=True):
                pytest.fail("live operation was erased")

        with pytest.raises(RuntimeAdmissionError):
            exercise_operation()
    lease = world.acquire(
        owner="fixture", run_id="run", engine="fixture", model="fixture"
    )

    def exercise_operation():
        with world.operation(kind="cleanup", mutation=True, _cleanup=True):
            pytest.fail("owned runtime was erased")

    with pytest.raises(RuntimeAdmissionError):
        exercise_operation()
    assert lease.release()


def test_registered_owners_are_weak_and_all_categories_are_released(world):
    class Owner:
        def __init__(self, category):
            self.model = object()
            resources.register_model_resource(self, category, "release")

        def release(self):
            self.model = None
            return True

    owners = [Owner(category) for category in ["vision", "stt", "tts", "embeddings"]]
    with resources.release_barrier():
        result = resources.release_registered_models()
    assert {r["category"] for r in result} == {"vision", "stt", "tts", "embeddings"}
    assert all(r["verified"] for r in result)
    assert all(owner.model is None for owner in owners)
    reference = weakref.ref(owners.pop())
    assert reference() is None


def test_releasing_models_rejects_new_work_and_waits_for_real_thread(world):
    started, finish = threading.Event(), threading.Event()

    @resources.model_operation
    def infer():
        started.set()
        finish.wait(2)

    worker = threading.Thread(target=infer)
    worker.start()
    assert started.wait(1)
    with resources.release_barrier():
        with pytest.raises(HTTPException, match="model_resources_releasing"):
            infer()
        with pytest.raises(HTTPException):
            resources.wait_for_model_work(timeout=0)
        finish.set()
        worker.join(2)
        resources.wait_for_model_work(timeout=1)
        assert resources.release_registered_models() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind, global_cleanup, recovers",
    [
        ("voice_audio_selection", True, True),
        ("maf_validation", True, True),
        ("maf_validation", False, False),
        ("simple_chat_non_stream", True, False),
    ],
)
async def test_legacy_recovery_requires_proof_for_generation(
    world, monkeypatch, kind, global_cleanup, recovers
):
    from unittest.mock import AsyncMock

    operation = world.operation(kind=kind)
    with pytest.raises(OSError):
        with operation:
            raise OSError("interrupted")
    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=False))
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    release = service.release_all_runtime_models(
        controller, include_registered=global_cleanup
    )
    if recovers:
        assert (await release)["released"]
        assert world.snapshot()["status"] == "available"
    else:
        with pytest.raises(HTTPException) as rejected:
            await release
        assert rejected.value.status_code == 502
        assert world.snapshot()["status"] == "quarantined"


@pytest.mark.asyncio
@pytest.mark.parametrize("alias_verified", [True, False])
@pytest.mark.parametrize("orphaned", [True, False])
async def test_ollama_recovery_probes_the_ledger_alias(
    world, monkeypatch, alias_verified, orphaned
):
    from unittest.mock import AsyncMock, call

    configured = "http://localhost:11434"
    alternate = "http://127.0.0.1:11434"
    identity = f"ollama@{alternate}/v1"
    kind = "simple_chat_non_stream"
    if orphaned:
        exited_pid = 999999
        with world._transaction() as db:
            db.execute(
                "INSERT INTO operation (token,kind,pid,runtime_identity) VALUES (?,?,?,?)",
                ("orphaned-chat", kind, exited_pid, identity),
            )
        monkeypatch.setattr(
            admission_module, "_owner_has_exited", lambda pid: pid == exited_pid
        )
    else:
        operation = world.operation(kind=kind, runtime_identity=identity)
        with pytest.raises(OSError):
            with operation:
                raise OSError("transport lost")
    assert world.snapshot()["status"] == "quarantined"
    listen = AsyncMock(return_value=True)
    responses = [[], ["omni"]] if alias_verified else [[], ValueError("busy")]
    unload = AsyncMock(side_effect=responses)
    monkeypatch.setattr(service, "_listening", listen)
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": configured}]
    )
    release = service.release_all_runtime_models(controller, include_registered=False)
    if alias_verified:
        result = await release
        assert result["runtimes"] == [
            {"runtime": "ollama", "models": ["omni"], "verified": True, "state": "idle"}
        ]
        assert world.snapshot()["status"] == "available"
    else:
        with pytest.raises(HTTPException) as rejected:
            await release
        assert rejected.value.status_code == 502
        assert world.snapshot()["status"] == "quarantined"

    assert listen.await_args_list == [call(configured), call(alternate)]
    assert unload.await_args_list == [call(configured), call(alternate)]


@pytest.mark.asyncio
async def test_global_release_verifies_daemons_voice_and_vision_before_recovery(
    world, monkeypatch
):
    uncertain(world)
    events = []

    class Owner:
        def __init__(self, category):
            self.category = category
            resources.register_model_resource(self, category, "release")

        async def prepare_model_release(self):
            events.append("prepare:" + self.category)

        def release(self):
            events.append("release:" + self.category)
            return True

    owners = [Owner(c) for c in ["vision", "stt", "tts", "embeddings"]]

    async def listening(_endpoint):
        return True

    async def unload(_endpoint):
        events.append("unload:ollama")
        return ["fixture"]

    monkeypatch.setattr(service, "_listening", listening)
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    result = await service.release_all_runtime_models(controller)
    assert result["released"]
    assert events.index("prepare:vision") < events.index("unload:ollama")
    assert len(owners) == 4
    assert len(result["runtimes"]) == 5
    assert world.snapshot()["status"] == "available"


@pytest.mark.asyncio
async def test_partial_failure_never_claims_release_or_clears_uncertainty(
    world, monkeypatch
):
    uncertain(world)

    async def listening(_endpoint):
        return True

    async def unload(_endpoint):
        raise ValueError("daemon still owns a model")

    monkeypatch.setattr(service, "_listening", listening)
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    with pytest.raises(HTTPException) as error:
        await service.release_all_runtime_models(controller)
    assert error.value.status_code == 502
    assert error.value.detail["code"] == "runtime_release_failed"
    assert error.value.detail["runtimes"][0]["error"] == "runtime_release_ValueError"
    assert world.snapshot()["status"] == "quarantined"


@pytest.mark.asyncio
async def test_release_endpoint_delegates_to_global_coordinator(world, monkeypatch):
    from venom_core.api.routes import system_llm

    controller = object()
    monkeypatch.setattr(
        system_llm.system_deps, "get_llm_controller", lambda: controller
    )

    monkeypatch.setattr(system_llm, "_installed_local_servers", lambda: {"ollama"})

    async def release(value, *, runtime_ids, training_capability):
        assert training_capability is None
        assert runtime_ids == {"ollama"}
        assert value is controller
        return {"released": True}

    monkeypatch.setattr(service, "release_all_runtime_models", release)
    assert await system_llm.release_llm_runtime(SimpleNamespace(headers={})) == {
        "released": True
    }


@pytest.mark.asyncio
async def test_ollama_unloads_every_loaded_model_and_verifies_empty_inventory(
    monkeypatch,
):
    import httpx

    requests = []
    original = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "models": [{"name": "a"}, {"name": "b"}]
                    if len(requests) == 1
                    else []
                },
            )
        return httpx.Response(200, json={"done": True})

    monkeypatch.setattr(
        service.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    assert await service._unload_ollama("http://127.0.0.1:11434/v1") == ["a", "b"]
    import json

    posted = [json.loads(r.content) for r in requests if r.method == "POST"]
    assert [x["model"] for x in posted] == ["a", "b"]
    assert all(x["keep_alive"] == 0 and x["stream"] is False for x in posted)


@pytest.mark.asyncio
async def test_ollama_retained_models_are_failure(monkeypatch):
    import httpx

    original = httpx.AsyncClient

    def handler(_request):
        return httpx.Response(200, json={"models": [{"name": "stuck"}]})

    monkeypatch.setattr(
        service.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(service, "_OLLAMA_UNLOAD_TIMEOUT", 0)
    with pytest.raises(ValueError, match="models_remaining"):
        await service._unload_ollama("http://127.0.0.1:11434")


@pytest.mark.asyncio
async def test_worker_stop_requires_command_success_and_closed_listener(monkeypatch):
    from unittest.mock import AsyncMock

    server = {
        "name": "multi_runtime",
        "endpoint": "http://127.0.0.1:8014",
        "supports": {"stop": True},
    }
    controller = SimpleNamespace(
        stop_for_cleanup=AsyncMock(return_value=SimpleNamespace(ok=True))
    )
    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=False))
    await service._stop_worker(controller, server)
    controller.stop_for_cleanup.assert_awaited_once_with("multi_runtime")
    controller.stop_for_cleanup.return_value = SimpleNamespace(ok=False)
    with pytest.raises(ValueError, match="stop_failed"):
        await service._stop_worker(controller, server)


@pytest.mark.asyncio
async def test_closed_listener_and_remote_endpoint_are_distinguished(monkeypatch):
    async def refused(*_args):
        raise ConnectionRefusedError()

    monkeypatch.setattr(asyncio, "open_connection", refused)
    assert await service._listening("http://127.0.0.1:11434") is False
    with pytest.raises(ValueError, match="local_only"):
        await service._listening("https://external.example")


def test_memory_snapshot_reports_actual_values_without_loading_torch(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout="0, 1200, 12288\n"),
    )
    result = service.memory_snapshot()
    assert result["rss_mib"] > 0
    assert result["gpu"] == [{"index": 0, "used_mib": 1200, "total_mib": 12288}]


@pytest.mark.asyncio
async def test_unconfigured_engine_is_not_mistaken_for_an_active_worker(
    world, monkeypatch
):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=False))
    controller = SimpleNamespace(
        list_servers=lambda: [
            {"name": "ollama", "endpoint": "http://127.0.0.1:11434"},
            {"name": "onnx", "endpoint": "invalid-unconfigured-endpoint"},
        ]
    )
    result = await service.release_all_runtime_models(
        controller, runtime_ids={"ollama"}
    )
    assert result["released"]
    assert [row["runtime"] for row in result["runtimes"]] == ["ollama"]
    assert world.snapshot()["status"] == "available"


@pytest.mark.asyncio
@pytest.mark.parametrize("admission_enabled", [True, False])
async def test_global_release_does_not_require_any_llm_installation(
    world, admission_enabled
):
    world.enabled = admission_enabled

    class Voice:
        def __init__(self):
            resources.register_model_resource(self, "tts", "release")

        def release(self):
            return True

    voice = Voice()
    result = await service.release_all_runtime_models(
        SimpleNamespace(list_servers=lambda: []), runtime_ids=set()
    )
    assert result["released"]
    assert voice is not None
    assert [row["runtime"] for row in result["runtimes"]] == ["tts"]


def test_whisper_release_unloads_native_weights_without_cpu_offload(world):
    from unittest.mock import Mock

    from venom_core.perception.audio_engine import WhisperSkill

    skill = WhisperSkill()
    native = SimpleNamespace(unload_model=Mock())
    skill.model = SimpleNamespace(model=native)
    with resources.release_barrier():
        rows = resources.release_registered_models()
    native.unload_model.assert_called_once_with(to_cpu=False)
    assert skill.model is None
    assert rows[0]["category"] == "stt"
    assert rows[0]["verified"]


@pytest.mark.asyncio
async def test_release_reconciles_children_queued_by_already_admitted_work(world):
    started, finish = asyncio.Event(), asyncio.Event()

    class Owner:
        pending = False

        def __init__(self):
            resources.register_model_resource(self, "vision", "release")

        async def prepare_model_release(self):
            self.pending = False
            finish.set()

        def release(self):
            return not self.pending

    owner = Owner()

    @resources.model_operation
    async def submit():
        started.set()
        await finish.wait()
        owner.pending = True

    task = asyncio.create_task(submit())
    await started.wait()
    result = await service.release_all_runtime_models(
        SimpleNamespace(list_servers=lambda: []), runtime_ids=set()
    )
    await task
    assert result["released"]
    assert not owner.pending


@pytest.mark.asyncio
async def test_late_audio_and_control_do_not_resume_a_released_channel(world):
    from unittest.mock import AsyncMock

    from venom_core.api.audio_stream import AudioStreamHandler

    handler = AudioStreamHandler()
    handler.resources_suspended = True
    handler._start_recording = AsyncMock()
    handler._handle_audio_data(123, b"late audio", None)
    await handler._handle_control_message(123, '{"command":"start_recording"}', None)
    assert handler.resources_suspended is True
    handler._start_recording.assert_not_awaited()
    assert handler.active_connections == {}


@pytest.mark.asyncio
async def test_audio_accept_is_blocked_during_release_and_explicitly_resumes_after(
    world,
):
    from unittest.mock import AsyncMock

    from venom_core.api.audio_stream import AudioStreamHandler

    handler = AudioStreamHandler()
    socket = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
    with resources.release_barrier():
        await handler.handle_websocket(socket)
    socket.accept.assert_not_awaited()
    socket.close.assert_awaited_once_with(code=1013, reason="model_resources_releasing")
    handler.resources_suspended = True
    identity = await handler._accept_connection(socket)
    assert identity in handler.active_connections
    assert handler.resources_suspended is False


@pytest.mark.asyncio
async def test_audio_handshake_started_before_release_closes_after_accept(world):
    from unittest.mock import AsyncMock

    from venom_core.api.audio_stream import AudioStreamHandler

    handler = AudioStreamHandler()
    started = asyncio.Event()
    finish = asyncio.Event()

    async def accept():
        started.set()
        await finish.wait()

    socket = SimpleNamespace(
        accept=AsyncMock(side_effect=accept), close=AsyncMock(), receive=AsyncMock()
    )
    handshake = asyncio.create_task(handler.handle_websocket(socket))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        with resources.release_barrier():
            await handler.prepare_model_release()
            finish.set()
            await asyncio.wait_for(handshake, timeout=1)
        assert not handler.active_connections
        socket.close.assert_awaited_once_with(
            code=1013, reason="model_resources_releasing"
        )
        socket.receive.assert_not_awaited()
    finally:
        finish.set()
        await handshake


@pytest.mark.asyncio
async def test_audio_prepare_uses_a_snapshot_when_closed_connections_remove_themselves(
    world,
):
    from unittest.mock import AsyncMock

    from venom_core.api.audio_stream import AudioStreamHandler

    handler = AudioStreamHandler()
    sockets = []
    for identity in (1, 2):

        async def close(*, code, reason, cid=identity):
            assert code == 1012
            assert reason == "model_resources_released"
            handler.active_connections.pop(cid)

        socket = SimpleNamespace(close=AsyncMock(side_effect=close))
        sockets.append(socket)
        handler.active_connections[identity] = {"websocket": socket}
    await handler.prepare_model_release()
    assert handler.release_model_resource() is True
    for socket in sockets:
        socket.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_model_release_times_out_without_cancelling_native_history_write(
    world, monkeypatch
):
    from unittest.mock import AsyncMock

    from venom_core.api import audio_stream
    from venom_core.services.background_priority import run_drainable_thread

    monkeypatch.setattr(audio_stream, "_MODEL_RELEASE_PREPARE_TIMEOUT_SECONDS", 0.1)
    handler = audio_stream.AudioStreamHandler()
    socket = SimpleNamespace(close=AsyncMock())
    controller = SimpleNamespace(list_servers=lambda: [])
    started = asyncio.Event()
    finish_write = threading.Event()
    completed = threading.Event()
    loop = asyncio.get_running_loop()

    def save():
        loop.call_soon_threadsafe(started.set)
        assert finish_write.wait(timeout=4)
        completed.set()

    task = asyncio.create_task(run_drainable_thread(save))
    conn = {"websocket": socket, "native_task": task, "native_saving": True}
    handler.active_connections[1] = conn
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        with pytest.raises(HTTPException) as caught:
            await asyncio.wait_for(
                service.release_all_runtime_models(controller), timeout=2
            )
        assert caught.value.status_code == 409
        assert caught.value.detail == {"code": "model_resources_work_not_drained"}
        assert not resources._RELEASING
        assert not handler.resources_suspended
        assert handler.active_connections[1]["native_task"] is task
        assert not task.done()
        socket.close.assert_not_awaited()
    finally:
        finish_write.set()
        await asyncio.wait_for(task, timeout=2)
    assert completed.is_set()
    result = await service.release_all_runtime_models(controller)
    assert result["released"]
    assert handler.release_model_resource()
    socket.close.assert_awaited_once_with(code=1012, reason="model_resources_released")


@pytest.mark.asyncio
async def test_cancelled_release_keeps_barrier_until_native_unload_finishes(world):
    started, finish = threading.Event(), threading.Event()

    class Owner:
        def __init__(self):
            resources.register_model_resource(self, "vision", "release")

        def release(self):
            started.set()
            assert finish.wait(3)
            return True

    owner = Owner()

    @resources.model_operation
    def new_work():
        return "available"

    task = asyncio.create_task(
        service.release_all_runtime_models(
            SimpleNamespace(list_servers=lambda: []), runtime_ids=set()
        )
    )
    try:
        assert await asyncio.to_thread(started.wait, 2)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            with pytest.raises(HTTPException, match="model_resources_releasing"):
                new_work()
        assert owner is not None
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert new_work() == "available"
    assert world.snapshot()["status"] == "available"


@pytest.mark.asyncio
async def test_ollama_waits_for_delayed_inventory_after_unload(monkeypatch):
    import httpx

    original = httpx.AsyncClient
    reads = 0

    def handle(request):
        nonlocal reads
        if request.method == "GET":
            reads += 1
            return httpx.Response(
                200, json={"models": [{"name": "fixture"}] if reads < 3 else []}
            )
        return httpx.Response(200, json={"done": True})

    monkeypatch.setattr(
        service.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs),
    )
    assert await service._unload_ollama("http://127.0.0.1:11434") == ["fixture"]
    assert reads == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "peer,headers,expected",
    [
        ("127.0.0.1", {}, 200),
        ("::1", {}, 200),
        ("192.0.2.10", {}, 403),
        (
            "127.0.0.1",
            {
                "x-venom-proxy": "1",
                "x-venom-client-address": "192.0.2.10",
                "x-venom-shared-entry": "1",
            },
            403,
        ),
        (
            "192.0.2.10",
            {
                "x-venom-proxy": "1",
                "x-venom-client-address": "127.0.0.1",
                "x-venom-shared-entry": "0",
            },
            403,
        ),
        ("127.0.0.1", {"x-venom-proxy": "1"}, 403),
    ],
)
@pytest.mark.parametrize("endpoint", ["release", "recover-llm"])
async def test_global_release_obeys_transport_admin_boundary(
    monkeypatch, peer, headers, expected, endpoint
):
    from unittest.mock import AsyncMock

    import httpx
    from fastapi import FastAPI

    from venom_core.api.routes import system_llm
    from venom_core.api.transport_access import TransportAccessMiddleware
    from venom_core.config import SETTINGS

    monkeypatch.setattr(SETTINGS, "VENOM_OPERATOR_ACCESS", "secure")
    release = AsyncMock(return_value={"released": True})
    monkeypatch.setattr(service, "release_all_runtime_models", release)
    monkeypatch.setattr(system_llm.system_deps, "get_llm_controller", lambda: object())
    monkeypatch.setattr(system_llm, "_installed_local_servers", lambda: set())
    app = FastAPI()
    app.add_middleware(TransportAccessMiddleware)
    app.include_router(system_llm.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(peer, 1234)),
        base_url="http://localhost",
    ) as client:
        response = await client.post(
            f"/api/v1/system/models/{endpoint}", headers=headers
        )
    assert response.status_code == expected
    assert release.await_count == (1 if expected == 200 else 0)
    if expected == 200 and endpoint == "recover-llm":
        assert release.await_args.kwargs["include_registered"] is False


def test_batch_embedding_keeps_release_barrier_until_native_encode_finishes(world):
    import numpy as np

    from venom_core.memory.embedding_service import EmbeddingService

    started, finish = threading.Event(), threading.Event()
    outputs = []

    class BatchModel:
        def encode(self, texts, **kwargs):
            started.set()
            assert finish.wait(3)
            return np.ones((len(texts), 2))

    owner = EmbeddingService(service_type="local")
    owner._model = BatchModel()
    worker = threading.Thread(
        target=lambda: outputs.append(owner.get_embeddings_batch(["a", "b"]))
    )
    worker.start()
    try:
        assert started.wait(2)
        with resources.release_barrier():
            with pytest.raises(HTTPException) as caught:
                resources.wait_for_model_work(timeout=0)
            assert caught.value.detail["code"] == "model_resources_work_not_drained"
            with pytest.raises(HTTPException) as rejected:
                owner.get_embeddings_batch(["late"])
            assert rejected.value.detail["code"] == "model_resources_releasing"
            assert owner._model is not None
            finish.set()
            worker.join(2)
            assert not worker.is_alive()
            resources.wait_for_model_work(timeout=0)
            rows = resources.release_registered_models()
            assert all(row["verified"] for row in rows)
            assert owner._model is None
        assert outputs == [[[1.0, 1.0], [1.0, 1.0]]]
    finally:
        finish.set()
        worker.join(3)


@pytest.mark.asyncio
async def test_llm_recovery_clears_uncertainty_without_touching_rider_or_voice(
    world, monkeypatch
):
    from unittest.mock import AsyncMock, Mock

    class Owner:
        async def prepare_model_release(self):
            pytest.fail("LLM-only recovery must not pause Rider or voice")

        def release(self):
            pytest.fail("LLM-only recovery must not unload Rider or voice")

    owners = [Owner(), Owner()]
    resources.register_model_resource(owners[0], "vision", "release")
    resources.register_model_resource(owners[1], "voice_sessions", "release")
    uncertain(world)
    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=True))
    unload = AsyncMock(return_value=["fixture-model"])
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=Mock(
            return_value=[{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
        )
    )
    result = await service.release_all_runtime_models(
        controller, runtime_ids={"ollama"}, include_registered=False
    )
    assert result["released"] is True
    assert world.snapshot()["status"] == "available"
    assert {row["runtime"] for row in result["runtimes"]} == {"ollama"}
    unload.assert_awaited_once()


@pytest.mark.asyncio
async def test_llm_recovery_keeps_unrelated_uncertainty(world, monkeypatch):
    from unittest.mock import Mock

    def fail_vision():
        with world.operation(kind="vision"):
            raise RuntimeError("vision failed")

    with pytest.raises(RuntimeError, match="vision failed"):
        fail_vision()
    controller = SimpleNamespace(list_servers=Mock(return_value=[]))
    with pytest.raises(HTTPException) as error:
        await service.release_all_runtime_models(
            controller, runtime_ids={"ollama"}, include_registered=False
        )
    assert error.value.detail["code"] == "runtime_release_failed"
    assert world.snapshot()["status"] == "quarantined"


@pytest.mark.asyncio
async def test_llm_recovery_requires_an_observed_daemon_even_for_a_matching_kind(world):
    from unittest.mock import Mock

    uncertain(world)
    controller = SimpleNamespace(list_servers=Mock(return_value=[]))
    with pytest.raises(HTTPException):
        await service.release_all_runtime_models(
            controller,
            runtime_ids={"ollama"},
            include_registered=False,
        )
    assert world.snapshot()["status"] == "quarantined"


@pytest.mark.asyncio
@pytest.mark.parametrize("include_registered", [False, True])
@pytest.mark.parametrize("outcome", ["success", "failure", "cancel"])
async def test_recovery_scope_keeps_only_llm_work_blocked_until_settled(
    world, monkeypatch, include_registered, outcome
):
    from unittest.mock import AsyncMock

    from venom_core.services.runtime_switch_gate import (
        get_runtime_switch_gate_snapshot,
        runtime_request_guard,
    )

    entered, finish = asyncio.Event(), asyncio.Event()

    @resources.model_operation
    def vision_frame():
        return "frame"

    @resources.model_operation
    async def voice_frame():
        return "audio"

    async def unload(_endpoint):
        entered.set()
        await finish.wait()
        if outcome == "failure":
            raise ValueError("runtime_release_models_remaining")
        return []

    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    recovery = asyncio.create_task(
        service.release_all_runtime_models(
            controller, runtime_ids={"ollama"}, include_registered=include_registered
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), 3)
        if include_registered:
            with pytest.raises(HTTPException) as blocked:
                vision_frame()
            assert blocked.value.detail["code"] == "model_resources_releasing"
            with pytest.raises(HTTPException):
                await voice_frame()
        else:
            assert vision_frame() == "frame"
            assert await voice_frame() == "audio"

        def attempt_generation():
            with world.operation(kind="maf_generation"):
                pytest.fail("generation admitted during cleanup")

        async def attempt_chat():
            async with runtime_request_guard(request_kind="simple_chat"):
                pytest.fail("chat admitted during cleanup")

        with pytest.raises(RuntimeAdmissionError):
            attempt_generation()
        with pytest.raises(HTTPException):
            await attempt_chat()

        # The runtime switch gate also serializes scoped and global cleanups.
        with pytest.raises(HTTPException):
            await service.release_all_runtime_models(
                controller,
                runtime_ids={"ollama"},
                include_registered=not include_registered,
            )
        if outcome == "cancel":
            recovery.cancel()
            await asyncio.sleep(0)
            assert not recovery.done()
            if not include_registered:
                assert vision_frame() == "frame"
                assert await voice_frame() == "audio"
        finish.set()
        if outcome == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await recovery
        elif outcome == "failure":
            with pytest.raises(HTTPException) as failed:
                await recovery
            assert failed.value.detail["code"] == "runtime_release_failed"
        else:
            assert (await recovery)["released"] is True
        assert vision_frame() == "frame"
        assert await voice_frame() == "audio"
        assert not get_runtime_switch_gate_snapshot().in_progress
    finally:
        finish.set()
        await asyncio.gather(recovery, return_exceptions=True)


@pytest.mark.asyncio
async def test_llm_recovery_can_retry_a_failed_scoped_cleanup(world, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=True))
    unload = AsyncMock(side_effect=[ValueError("runtime_release_models_remaining"), []])
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    with pytest.raises(HTTPException):
        await service.release_all_runtime_models(
            controller, runtime_ids={"ollama"}, include_registered=False
        )
    assert world.snapshot()["status"] == "quarantined"
    result = await service.release_all_runtime_models(
        controller, runtime_ids={"ollama"}, include_registered=False
    )
    assert result["released"] is True
    assert world.snapshot()["status"] == "available"


@pytest.mark.asyncio
async def test_llm_recovery_never_clears_a_failed_global_cleanup(world, monkeypatch):
    from unittest.mock import AsyncMock

    def fail_global_cleanup():
        with world.operation(kind="cleanup", mutation=True, _cleanup=True):
            raise RuntimeError("global release did not verify vision")

    with pytest.raises(RuntimeError):
        fail_global_cleanup()
    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_unload_ollama", AsyncMock(return_value=[]))
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    with pytest.raises(HTTPException):
        await service.release_all_runtime_models(
            controller, runtime_ids={"ollama"}, include_registered=False
        )
    assert world.snapshot()["status"] == "quarantined"


@pytest.mark.asyncio
@pytest.mark.parametrize("unload_ok", [True, False])
async def test_operator_release_recovers_dead_training_owner_only_after_unload(
    world, monkeypatch, unload_ok
):
    from unittest.mock import AsyncMock

    lease = world.acquire(
        owner="training", run_id="old", engine="training", model="fixture"
    )
    with world._transaction() as db:
        db.execute("UPDATE lease SET pid=999999")
        db.execute(
            "INSERT INTO operation (token,lease_token,kind,pid) VALUES (?,?,?,?)",
            ("old-work", lease._token, "lifecycle", 999999),
        )

    async def unload(endpoint):
        assert world.snapshot()["owner"] == "training"
        if not unload_ok:
            raise ValueError("runtime_release_models_remaining")
        return ["fixture"]

    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    if unload_ok:
        result = await service.release_all_runtime_models(controller)
        assert result["released"]
        assert world.snapshot()["status"] == "available"
    else:
        with pytest.raises(HTTPException):
            await service.release_all_runtime_models(controller)
        assert world.snapshot()["owner"] == "training"
        assert world.snapshot()["status"] == "quarantined"


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_operator_release_cancels_and_joins_active_chat_before_unload(
    world, monkeypatch, enabled
):
    from unittest.mock import AsyncMock

    world.enabled = enabled
    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def chat():
        with world.operation(
            kind="simple_chat", runtime_identity="ollama@http://127.0.0.1:11434"
        ):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    task = asyncio.create_task(chat())
    await entered.wait()

    async def unload(endpoint):
        assert stopped.is_set()
        assert task.cancelled()
        return ["fixture"]

    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=True))
    monkeypatch.setattr(service, "_unload_ollama", unload)
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    try:
        result = await service.release_all_runtime_models(controller)
        assert result["released"]
        assert world._operation_tasks == {}
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_operator_release_interrupts_pending_model_activation(world, monkeypatch):
    from unittest.mock import AsyncMock

    from venom_core.services.runtime_switch_gate import (
        begin_runtime_switch,
        finish_runtime_switch,
    )

    entered = asyncio.Event()
    stopped = asyncio.Event()

    async def activate():
        gate = begin_runtime_switch(
            source="model-activation", from_runtime="old", to_runtime="new"
        )
        try:
            with world.operation(
                kind="runtime_switch",
                mutation=True,
                runtime_identity="ollama@http://127.0.0.1:11434",
            ):
                entered.set()
                await asyncio.Event().wait()
        finally:
            finish_runtime_switch(switch_id=gate.switch_id)
            stopped.set()

    task = asyncio.create_task(activate())
    await entered.wait()
    monkeypatch.setattr(service, "_listening", AsyncMock(return_value=False))
    controller = SimpleNamespace(
        list_servers=lambda: [{"name": "ollama", "endpoint": "http://127.0.0.1:11434"}]
    )
    try:
        assert (await service.release_all_runtime_models(controller))["released"]
        assert stopped.is_set()
        assert task.cancelled()
        assert world.snapshot()["status"] == "available"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_training_release_does_not_reopen_inference(world):
    class Owner:
        def release(self):
            return True

        @resources.model_operation
        def load(self):
            return "loaded"

    owner = Owner()
    resources.register_model_resource(owner, "vision", "release")
    controller = SimpleNamespace(list_servers=lambda: [])
    lease = world.acquire(
        owner=admission_module.ACADEMY_TRAINING_OWNER,
        run_id="wide-run",
        engine="omni-training",
        model="omni",
    )
    with pytest.raises(RuntimeAdmissionError, match="runtime_lease_invalid"):
        await service.release_all_runtime_models(
            controller, training_capability="a" * 32
        )
    assert (
        await service.release_all_runtime_models(
            controller, training_capability=lease.training_cleanup_capability()
        )
    )["released"]
    with pytest.raises(RuntimeAdmissionError):
        owner.load()
    with pytest.raises(RuntimeAdmissionError):
        with world.operation(kind="generation"):
            pass
    assert lease.release()
    assert owner.load() == "loaded"


@pytest.mark.asyncio
async def test_timed_out_training_release_waits_for_cleanup_completion(
    world, monkeypatch
):
    started = asyncio.Event()
    proceed = asyncio.Event()
    lease = world.acquire(
        owner=admission_module.ACADEMY_TRAINING_OWNER,
        run_id="wide-run",
        engine="omni-training",
        model="omni",
    )
    controller = SimpleNamespace(list_servers=lambda: [])

    async def prepare():
        started.set()
        await proceed.wait()
        return []

    monkeypatch.setattr(service, "prepare_registered_models", prepare)
    task = asyncio.create_task(
        service.release_all_runtime_models(
            controller, training_capability=lease.training_cleanup_capability()
        )
    )
    try:
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        assert not lease.release()
        lease.defer_training_release()
        with pytest.raises(RuntimeAdmissionError):
            with world.operation(kind="generation"):
                pass
        proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert world.snapshot()["status"] == "available"
    finally:
        proceed.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_non_stream_cancellation_records_actual_runtime(world, monkeypatch):
    from contextlib import asynccontextmanager, closing
    from sqlite3 import connect
    from uuid import uuid4

    from venom_core.services import llm_simple_service as chat

    waiting = asyncio.Event()
    endpoint = "http://127.0.0.1:11434"
    runtime = SimpleNamespace(provider="ollama", runtime_id=f"ollama@{endpoint}")

    @asynccontextmanager
    async def open_stream(**_kwargs):
        waiting.set()
        await asyncio.Future()
        yield

    async def generate():
        async for _ in chat._stream_simple_chunks_non_stream(
            completions_url=f"{endpoint}/v1/chat/completions",
            payload={},
            runtime=runtime,
            request_id=uuid4(),
            model_name="fixture",
        ):
            pass

    monkeypatch.setattr(chat.llm_simple_transport, "open_stream_response", open_stream)
    task = asyncio.create_task(generate())
    try:
        await asyncio.wait_for(waiting.wait(), 2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    with closing(connect(world.database)) as db:
        stored = db.execute(
            "SELECT kind, runtime_identity, uncertain FROM operation"
        ).fetchone()
    assert stored == ("simple_chat_non_stream", runtime.runtime_id, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,identity,verified,recovers",
    [
        ("simple_chat_stream", "ollama@http://127.0.0.1:11434", True, True),
        ("simple_chat_stream", "ollama@http://127.0.0.1:11434", False, False),
        ("simple_chat_stream", "ollama@http://127.0.0.1:12345", True, False),
        ("simple_chat_stream", "openrouter@https://openrouter.ai", True, False),
        ("simple_chat_stream", None, True, False),
        ("simple_chat_non_stream", "ollama@http://127.0.0.1:11434", True, True),
        ("simple_chat_non_stream", "ollama@http://127.0.0.1:11434/v1", True, True),
        ("omni-native-peft-text", None, True, False),
    ],
)
async def test_llm_recovery_handles_real_stream_ledger_only_with_daemon_proof(
    world, monkeypatch, kind, identity, verified, recovers
):
    import sqlite3
    from contextlib import closing
    from unittest.mock import AsyncMock

    # A failed transport leaves the actual durable host ledger uncertain.
    operation = world.operation(kind=kind, runtime_identity=identity)
    with pytest.raises(RuntimeError, match="transport lost"):
        with operation:
            raise RuntimeError("transport lost")
    assert world.snapshot()["status"] == "quarantined"
    servers = [
        {"name": "ollama", "endpoint": "http://127.0.0.1:11434"},
        {"name": "vllm", "endpoint": "http://127.0.0.1:8001"},
        {"name": "onnx", "endpoint": "http://127.0.0.1:8004"},
    ]
    # Positive proof: Ollama is observed idle after unload; other daemons stopped.
    monkeypatch.setattr(
        service, "_listening", AsyncMock(side_effect=[True, False, False])
    )
    monkeypatch.setattr(
        service,
        "_unload_ollama",
        AsyncMock(return_value=[])
        if verified
        else AsyncMock(side_effect=ValueError("runtime_release_models_remaining")),
    )
    controller = SimpleNamespace(list_servers=lambda: servers)
    selected_ids = {s["name"] for s in servers}
    if recovers:
        result = await service.release_all_runtime_models(
            controller,
            runtime_ids=selected_ids,
            include_registered=False,
        )
        assert all(row["verified"] for row in result["runtimes"])
        assert {row["state"] for row in result["runtimes"]} == {"idle", "stopped"}
        assert world.snapshot()["status"] == "available"
    else:
        with pytest.raises(HTTPException) as rejected:
            await service.release_all_runtime_models(
                controller,
                runtime_ids=selected_ids,
                include_registered=False,
            )
        assert rejected.value.status_code == 502
        assert world.snapshot()["status"] == "quarantined"
    with closing(sqlite3.connect(world.database)) as database:
        kinds = database.execute("SELECT kind,uncertain FROM operation").fetchall()
    if recovers:
        assert kinds == []
    else:
        assert (kind, 1) in kinds


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preprod", "owner_alive", "daemon_verified", "recovered"),
    [
        (False, False, True, True),
        (False, True, True, False),
        (True, False, True, False),
        (False, False, False, False),
    ],
)
async def test_dev_recovers_orphaned_legacy_maf_only_after_all_daemons_verified(
    world, monkeypatch, preprod, owner_alive, daemon_verified, recovered
):
    from unittest.mock import AsyncMock, call

    dead_pid = 999999
    with world._transaction() as db:
        db.executemany(
            "INSERT INTO operation (token,kind,pid,uncertain) VALUES (?,?,?,1)",
            [(kind, kind, dead_pid) for kind in ("maf_generation", "maf_stream")],
        )
    monkeypatch.setattr(
        admission_module,
        "_owner_has_exited",
        lambda pid: pid == dead_pid and not owner_alive,
    )
    monkeypatch.setattr(
        service, "get_environment_policy", lambda: SimpleNamespace(is_preprod=preprod)
    )
    ollama = "http://127.0.0.1:11434"
    vllm = "http://127.0.0.1:8001/v1"
    probe = AsyncMock(side_effect=[False, False if daemon_verified else TimeoutError()])
    monkeypatch.setattr(service, "_listening", probe)
    controller = SimpleNamespace(
        list_servers=lambda: [
            {"name": "ollama", "endpoint": ollama},
            {"name": "vllm", "endpoint": vllm},
        ]
    )
    if recovered:
        result = await service.release_all_runtime_models(
            controller, runtime_ids={"ollama"}, include_registered=False
        )
        assert result["released"]
        assert world.snapshot()["status"] == "available"
        assert world.snapshot()["active_operations"] == 0
    else:
        with pytest.raises(HTTPException) as error:
            await service.release_all_runtime_models(
                controller, runtime_ids={"ollama"}, include_registered=False
            )
        assert error.value.status_code == 502
        assert world.snapshot()["status"] == "quarantined"
    assert probe.await_args_list == (
        [call(ollama)] if preprod or owner_alive else [call(ollama), call(vllm)]
    )


def test_chat_preflight_reports_that_quarantine_requires_recovery(world):
    uncertain(world)
    with pytest.raises(RuntimeAdmissionError, match="runtime_recovery_required"):
        world.assert_host_available()
