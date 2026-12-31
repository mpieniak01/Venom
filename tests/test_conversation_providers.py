import asyncio
import json
from contextlib import asynccontextmanager, nullcontext
from dataclasses import FrozenInstanceError
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from venom_core.services import conversation_providers as conversation
from venom_core.services import module_registry


@pytest.fixture(autouse=True)
def isolate_native_ollama_audio(monkeypatch):
    from venom_core.services import ollama_audio

    monkeypatch.setattr(ollama_audio, "supports_audio", AsyncMock(return_value=False))


@pytest.fixture(autouse=True)
def isolated_registry():
    previous = conversation.set_conversation_registry(None)
    yield
    conversation.set_conversation_registry(previous)


class Provider:
    def __init__(self):
        self.calls = []
        self.closed = False

    async def handle(self, text, context):
        assert conversation.current_conversation_context() is context
        self.calls.append((text, context))
        return "handled" if text.startswith("/extension") else None

    async def close(self):
        self.closed = True


def context(actor="chat", **kwargs):
    return conversation.create_conversation_context(
        actor, task_id="task", conversation_id="conversation", **kwargs
    )


@pytest.mark.asyncio
async def test_one_entrypoint_for_both_actors_and_context_reset():
    registry = conversation.ConversationProviderRegistry(SimpleNamespace())
    provider = Provider()
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    for actor in ("chat", "voice"):
        turn = context(actor)
        assert (
            await conversation.handle_conversation_turn("/extension", turn) == "handled"
        )
        assert provider.calls[-1][1].actor == actor
        assert conversation.current_conversation_context() is None
    assert await registry.handle("ordinary chat", context()) is None
    await registry.close()
    assert provider.closed


def test_context_is_frozen_and_identifiers_are_only_correlation():
    turn = context(language="de")
    assert turn.actor == "chat"
    assert turn.language == "de"
    assert turn.target_device_id is None
    assert turn.operator_access is False
    assert turn.deadline > turn.created_at
    with pytest.raises(FrozenInstanceError):
        turn.actor = "voice"
    with conversation.conversation_turn(turn):
        assert conversation.current_conversation_context() is turn
    assert conversation.current_conversation_context() is None


@pytest.mark.parametrize("trusted_lan", [False, True])
def test_direct_and_task_routes_use_verified_operator_access(monkeypatch, trusted_lan):
    from venom_core.api.dependencies import get_orchestrator, get_session_store
    from venom_core.api.routes import llm_simple, tasks
    from venom_core.api.schemas.tasks import TaskResponse
    from venom_core.api.transport_access import TransportAccessMiddleware
    from venom_core.config import SETTINGS
    from venom_core.core.models import TaskStatus
    from venom_core.services import llm_simple_service

    class DirectProvider(Provider):
        supports_direct = True

        def accepts(self, text, turn):
            return text.startswith("/extension")

        async def handle(self, text, turn):
            self.calls.append((text, turn))
            return "allowed" if turn.operator_access else "denied"

    @asynccontextmanager
    async def lifespan(app):
        registry = conversation.ConversationProviderRegistry(app)
        await registry.register("legacy", legacy)
        await registry.register("direct", direct)
        conversation.set_conversation_registry(registry)
        try:
            yield
        finally:
            assert not registry._prepared
            await registry.close()

    direct = DirectProvider()
    legacy = Provider()
    legacy.prepare = AsyncMock()
    orch = SimpleNamespace(
        submit_task=AsyncMock(
            return_value=TaskResponse(task_id=uuid4(), status=TaskStatus.PENDING)
        )
    )
    model = Mock(side_effect=AssertionError("local response reached model"))
    monkeypatch.setattr(llm_simple_service, "assert_runtime_request_allowed", model)
    app = FastAPI(lifespan=lifespan)
    app.add_middleware(TransportAccessMiddleware)
    app.include_router(llm_simple.router)
    app.include_router(tasks.router)
    app.dependency_overrides[get_orchestrator] = lambda: orch
    app.dependency_overrides[get_session_store] = lambda: None
    base_url = "http://192.168.1.10:3300" if trusted_lan else "http://localhost:3300"
    proxy_headers = {}
    if trusted_lan:
        monkeypatch.setattr(SETTINGS, "VENOM_OPERATOR_ACCESS", "trusted_lan")
        monkeypatch.setattr(SETTINGS, "VENOM_LAN_ORIGINS", base_url)
        proxy_headers = {
            "x-venom-proxy": "1",
            "x-venom-client-address": "192.168.1.20",
            "x-venom-shared-entry": "1",
        }
    with TestClient(app, base_url=base_url, client=("127.0.0.1", 1)) as client:
        for origin, expected, accept_language, locale in (
            (base_url, "allowed", "en-US,en;q=0.9", "en"),
            ("https://elsewhere.invalid", "denied", "de", "de"),
        ):
            headers = {
                "origin": origin,
                "accept-language": accept_language,
                **proxy_headers,
            }
            body = {
                "content": "/extension operation",
                "_conversation_operator_access": True,
            }
            response = client.post(
                "/api/v1/llm/simple/stream", headers=headers, json=body
            )
            assert response.status_code == 200
            assert f'"text": "{expected}"' in response.text
            assert '"response_source": "conversation_provider"' in response.text
            assert direct.calls[-1][1].language == locale
            response = client.post("/api/v1/tasks", headers=headers, json=body)
            assert response.status_code == 201
            request = orch.submit_task.call_args.args[0]
            assert request._conversation_operator_access is (expected == "allowed")
    model.assert_not_called()
    legacy.prepare.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,origin",
    [
        ("direct", "http://localhost:3300"),
        ("standard", "http://localhost:3300"),
        ("standard", "http://foreign.invalid"),
    ],
)
async def test_audio_transcript_preserves_verified_socket_access(
    monkeypatch, tmp_path, mode, origin
):
    from fastapi import WebSocket

    from venom_core.api import audio_stream

    class VoiceCommand(Provider):
        supports_direct = True

        def accepts(self, text, turn):
            return text == "włącz lampkę"

        async def handle(self, text, turn):
            assert turn.actor == "voice"
            return "allowed" if turn.operator_access else "denied"

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", VoiceCommand())
    conversation.set_conversation_registry(registry)
    handler = audio_stream.AudioStreamHandler()
    socket = WebSocket(
        {
            "type": "websocket",
            "scheme": "ws",
            "path": "/ws/audio",
            "headers": [(b"host", b"localhost:3300"), (b"origin", origin.encode())],
            "client": ("127.0.0.1", 1),
            "server": ("localhost", 3300),
        },
        AsyncMock(return_value={"type": "websocket.connect"}),
        AsyncMock(),
    )
    connection_id = await handler._accept_connection(socket)
    handler.active_connections[connection_id]["voice_mode"] = mode
    monkeypatch.setattr(
        audio_stream,
        "get_session_store",
        lambda: SimpleNamespace(
            session_revision=lambda _: 0,
        ),
    )

    async def process(connection_id, *_args, **_kwargs):
        return await handler._reply_to_voice_transcript(
            connection_id,
            "włącz lampkę",
            operator_agent=None,
            runtime_metadata={},
            session_dir=tmp_path,
            pipeline_id="fixture",
        )

    monkeypatch.setattr(handler, "_process_audio_buffer_in_turn", process)
    monkeypatch.setattr(handler, "_process_encoded_audio_buffer_in_turn", process)
    expected = "allowed" if origin == "http://localhost:3300" else "denied"
    assert await handler._process_audio_buffer(connection_id, [], None) == expected
    assert (
        await handler._process_encoded_audio_buffer(connection_id, [], None) == expected
    )
    await registry.close()


def test_direct_authenticated_host_context_defaults_deadline_and_retains_target():
    turn = conversation.ConversationContext(
        task_id="authenticated-task",
        conversation_id="correlation-only",
        actor="voice",
        created_at=100.0,
        target_device_id="fixture-device",
    )
    assert turn.deadline == 130.0
    assert turn.target_device_id == "fixture-device"


@pytest.mark.parametrize(
    "change",
    [
        {"actor": "model"},
        {"language": "xx"},
        {"created_at": float("nan")},
        {"deadline": float("inf")},
        {"deadline": 0},
        {"task_id": ""},
    ],
)
def test_invalid_host_context_is_rejected(change):
    values = dict(task_id="t", conversation_id="c", actor="chat")
    values.update(change)
    with pytest.raises(ValueError):
        conversation.ConversationContext(**values)


@pytest.mark.asyncio
async def test_concurrent_turns_and_nested_contexts_are_isolated():
    registry = conversation.ConversationProviderRegistry(None)
    seen = []

    class Concurrent:
        async def handle(self, text, turn):
            await asyncio.sleep(0)
            seen.append(
                (turn.task_id, conversation.current_conversation_context().task_id)
            )
            return text

    await registry.register("example", Concurrent())
    outer = context()
    with conversation.conversation_turn(outer):
        turns = [
            conversation.create_conversation_context("chat", task_id=f"t{i}")
            for i in range(4)
        ]
        assert await asyncio.gather(
            *(registry.handle(str(i), turn) for i, turn in enumerate(turns))
        ) == ["0", "1", "2", "3"]
        assert conversation.current_conversation_context() is outer
    assert all(left == right for left, right in seen)
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_provider_errors_and_timeout_are_explicit_and_reset_context():
    registry = conversation.ConversationProviderRegistry(None)

    class Failed:
        async def handle(self, text, turn):
            if text == "timeout":
                await asyncio.sleep(1)
            raise RuntimeError("private failure")

    await registry.register("example", Failed())
    for text, timeout, code in [
        ("error", 30, "conversation_provider_failed"),
        ("timeout", 0.01, "conversation_deadline"),
    ]:
        prepared_context_6 = context(timeout_s=timeout)
        with pytest.raises(conversation.ConversationProviderError, match=code):
            await registry.handle(text, prepared_context_6)
        assert conversation.current_conversation_context() is None
    await registry.close()
    prepared_context_7 = context()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_registry_closed"
    ):
        await registry.handle("any", prepared_context_7)


@pytest.mark.asyncio
async def test_disabled_provider_is_removed_closed_and_inflight_cancelled():
    started = asyncio.Event()

    class Waiting(Provider):
        async def handle(self, text, turn):
            started.set()
            await asyncio.Event().wait()

    provider = Waiting()
    enabled = True

    def factory(app):
        return provider

    registry = conversation.ConversationProviderRegistry(
        None, lambda: {"example": factory} if enabled else {}
    )
    active = asyncio.create_task(registry.handle("/extension", context()))
    await started.wait()
    enabled = False
    await registry.refresh()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_provider_disabled"
    ):
        await active
    assert provider.closed
    assert not registry.providers
    assert await registry.handle("ordinary", context()) is None


@pytest.mark.asyncio
async def test_invalid_provider_and_output_fail_without_fallback():
    registry = conversation.ConversationProviderRegistry(None)
    prepared_simple_namespace = SimpleNamespace(handle=lambda *_: None)
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_provider_invalid"
    ):
        await registry.register("example", prepared_simple_namespace)

    class Invalid:
        async def handle(self, text, turn):
            return "x" * 32769

    await registry.register("example", Invalid())
    prepared_context_8 = context()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_invalid_output"
    ):
        await registry.handle("x", prepared_context_8)
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_typed_tool_catalog_is_optional_disabled_and_detached_from_kernel():
    registry = conversation.ConversationProviderRegistry(None)

    class Tools(Provider):
        enabled = True
        metadata = [
            {
                "name": "example.status",
                "inputSchema": {"type": "object", "properties": {}},
            }
        ]

        def list_tools(self):
            return self.metadata if self.enabled else []

    provider = Tools()
    await registry.register("example", provider)
    listed = await registry.list_tools()
    assert listed["example"][0]["name"] == "example.status"
    listed["example"][0]["name"] = "modified by client"
    assert provider.metadata[0]["name"] == "example.status"
    provider.enabled = False
    assert await registry.list_tools() == {"example": []}
    await registry.unregister("example")
    assert await registry.list_tools() == {}
    await registry.close()
    assert await registry.list_tools() == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tools",
    [
        None,
        {},
        ["bad"],
        [{}] * 65,
        [{"value": float("nan")}],
        [{"value": object()}],
        [{"name": "x" * (256 * 1024)}],
    ],
)
async def test_tool_catalog_rejects_unbounded_or_non_json_metadata(tools):
    registry = conversation.ConversationProviderRegistry(None)

    class InvalidTools(Provider):
        async def list_tools(self):
            return tools

    await registry.register("example", InvalidTools())
    with pytest.raises(
        conversation.ConversationProviderError,
        match="conversation_invalid_tool_catalog",
    ):
        await registry.list_tools()


@pytest.mark.asyncio
async def test_factory_replacement_and_optional_close():
    providers = []

    async def first(app):
        instance = Provider()
        providers.append(instance)
        return instance

    active_factory = first
    registry = conversation.ConversationProviderRegistry(
        None, lambda: {"example": active_factory}
    )
    await registry.refresh()
    assert await registry.handle("/extension", context()) == "handled"

    def second(app):
        return SimpleNamespace(handle=AsyncMock(return_value=None))

    active_factory = second
    await registry.refresh()
    assert providers[0].closed
    assert await registry.list_tools() == {}
    await registry.close()
    prepared_provider = Provider()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_registry_closed"
    ):
        await registry.register("example", prepared_provider)


@pytest.mark.asyncio
async def test_shutdown_closes_every_provider_even_when_one_close_fails():
    registry = conversation.ConversationProviderRegistry(None)
    good = Provider()

    class Bad(Provider):
        def close(self):
            raise RuntimeError("private close detail")

    await registry.register("first", Bad())
    await registry.register("second", good)
    with pytest.raises(
        conversation.ConversationProviderError,
        match="conversation_provider_close_failed",
    ) as raised:
        await registry.close()
    assert raised.value.module_id == "first"
    assert good.closed
    assert not registry.providers
    assert await registry.list_tools() == {}


@pytest.mark.asyncio
async def test_shutdown_during_factory_closes_unpublished_provider():
    started, release = asyncio.Event(), asyncio.Event()
    provider = Provider()

    async def factory(app):
        started.set()
        await release.wait()
        return provider

    registry = conversation.ConversationProviderRegistry(
        None, lambda: {"example": factory}
    )
    refreshing = asyncio.create_task(registry.refresh())
    await started.wait()
    shutting_down = asyncio.create_task(registry.close())
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(refreshing, shutting_down)
    assert registry.closed
    assert provider.closed
    assert not registry.providers
    await registry.refresh()


@pytest.mark.asyncio
async def test_invalid_and_expired_contexts_never_invoke_provider():
    registry = conversation.ConversationProviderRegistry(None)
    provider = Provider()
    await registry.register("example", provider)
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_context_required"
    ):
        await registry.handle("/extension", None)
    prepared_context_9 = context(timeout_s=0)
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_deadline"
    ):
        await registry.handle("/extension", prepared_context_9)
    assert not provider.calls
    await registry.unregister("missing")
    await registry.close()


@pytest.mark.asyncio
async def test_disabled_provider_cannot_return_after_suppressing_cancellation():
    started = asyncio.Event()

    class Suppressing(Provider):
        async def handle(self, text, turn):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return "stale response"

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Suppressing())
    running = asyncio.create_task(registry.handle("/extension", context()))
    await started.wait()
    await registry.unregister("example")
    with pytest.raises(
        conversation.ConversationProviderError,
        match="conversation_provider_disabled",
    ):
        await running
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_chat_provider_preserves_trace_streaming_and_bypasses_dispatcher(
    monkeypatch,
):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    registry = conversation.ConversationProviderRegistry(None)
    provider = Provider()
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    monkeypatch.setattr(
        dispatch,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(provider="multi_runtime"),
    )
    strategy = Mock()
    monkeypatch.setattr(dispatch, "ExecutionStrategy", strategy)
    callback = Mock()
    orch = SimpleNamespace(
        state_manager=Mock(),
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: callback),
        request_tracer=Mock(),
    )
    task_id = uuid4()
    request = TaskRequest(
        content="/extension", session_id="actual-conversation", preferred_language="en"
    )
    assert (
        await dispatch._execute_with_stream_callback(
            orch, task_id, "GENERAL_CHAT", "enriched unsafe old context", request
        )
        == "handled"
    )
    strategy.assert_not_called()
    callback.assert_called_once_with("handled")
    orch.state_manager.update_context.assert_called_once_with(
        task_id,
        {
            "response_source": "conversation_provider",
            "operator_response": provider.calls[0][1].operator_access,
        },
    )
    turn = provider.calls[0][1]
    assert turn.task_id == str(task_id)
    assert turn.conversation_id == "actual-conversation"
    assert turn.actor == "chat"
    assert turn.language == "en"
    assert provider.calls[0][0] == "/extension"
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_ordinary_chat_and_native_voice_keep_existing_behavior(monkeypatch):
    from venom_core.api.audio_stream import _invoke_operator_agent
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Provider())
    conversation.set_conversation_registry(registry)
    monkeypatch.setattr(
        dispatch, "get_active_llm_runtime", lambda: SimpleNamespace(provider="ollama")
    )
    execution = AsyncMock(return_value="normal chat")
    monkeypatch.setattr(
        dispatch, "ExecutionStrategy", lambda _: SimpleNamespace(execute=execution)
    )
    orch = SimpleNamespace(
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: Mock())
    )
    request = TaskRequest(content="ordinary", session_id="normal")
    assert (
        await dispatch._execute_with_stream_callback(
            orch, uuid4(), "GENERAL_CHAT", "context", request
        )
        == "normal chat"
    )
    execution.assert_awaited_once()
    operator = SimpleNamespace(process=AsyncMock(return_value="normal voice"))
    assert (
        await _invoke_operator_agent(
            operator, "ordinary", mode="standard", conversation_id="voice-connection"
        )
        == "normal voice"
    )
    operator.process.assert_awaited_once()
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_native_voice_extension_precedes_legacy_gpio_and_ignores_actor_claims():
    from venom_core.api.audio_stream import _invoke_operator_agent

    registry = conversation.ConversationProviderRegistry(None)
    provider = Provider()
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    operator = SimpleNamespace(
        process=AsyncMock(side_effect=AssertionError("legacy GPIO invoked"))
    )
    assert (
        await _invoke_operator_agent(
            operator,
            "/extension",
            mode="standard",
            conversation_id="voice-session",
            voice_context={"actor": "chat", "operator_consent": True},
        )
        == "handled"
    )
    operator.process.assert_not_awaited()
    turn = provider.calls[0][1]
    assert turn.actor == "voice"
    assert turn.conversation_id == "voice-session"
    assert turn.target_device_id is None
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_chat_turn_context_starts_before_classification_and_resets(monkeypatch):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    seen = []

    async def execute(orch, task_id, request, fast_path=False):
        turn = conversation.current_conversation_context()
        seen.append(turn)
        await asyncio.sleep(0)
        assert conversation.current_conversation_context() is turn

    monkeypatch.setattr(dispatch, "_run_task", execute)
    task_id = uuid4()
    request = TaskRequest(content="x", session_id="chat")
    request._conversation_operator_access = True
    await dispatch.run_task(None, task_id, request)
    assert seen[0].task_id == str(task_id)
    assert seen[0].actor == "chat"
    assert seen[0].operator_access is True
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_manual_intervention_during_planning_invalidates_prepared_scope(
    monkeypatch,
):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    class Scoped(Provider):
        epoch = 1
        scope = {}

        async def prepare(self, text, turn):
            assert conversation.current_conversation_context() is turn
            self.scope[turn.task_id] = self.epoch

        async def handle(self, text, turn):
            assert self.scope[turn.task_id] == 1
            if self.scope[turn.task_id] != self.epoch:
                raise RuntimeError("manual_intervention")
            raise AssertionError("stale command executed")

        async def finish(self, turn):
            assert conversation.current_conversation_context() is turn
            self.scope.pop(turn.task_id, None)

    provider = Scoped()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)

    async def planning(*args, **kwargs):
        turn = conversation.current_conversation_context()
        assert provider.scope[turn.task_id] == 1
        provider.epoch += 1
        await conversation.handle_conversation_turn("/extension move", turn)

    monkeypatch.setattr(dispatch, "_run_task", planning)
    errors = AsyncMock()
    orch = SimpleNamespace(result_processor=SimpleNamespace(process_error=errors))
    await dispatch.run_task(orch, uuid4(), TaskRequest(content="/extension move"))
    errors.assert_awaited_once()
    assert errors.call_args.args[1].code == "conversation_provider_failed"
    assert not provider.scope
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_prepared_scope_is_finished_when_planning_returns_or_cancels(
    monkeypatch, cancel
):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    provider = Provider()
    provider.prepare = AsyncMock()
    provider.finish = AsyncMock()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)

    async def planning(*args, **kwargs):
        if cancel:
            raise asyncio.CancelledError()

    monkeypatch.setattr(dispatch, "_run_task", planning)
    if cancel:
        prepared_uuid4 = uuid4()
        prepared_task_request = TaskRequest(content="/extension")
        with pytest.raises(asyncio.CancelledError):
            await dispatch.run_task(None, prepared_uuid4, prepared_task_request)
    else:
        await dispatch.run_task(None, uuid4(), TaskRequest(content="/extension"))
    provider.prepare.assert_awaited_once()
    provider.finish.assert_awaited_once()
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("tracing", [True, False])
@pytest.mark.parametrize("forced_tool", [None, "git"])
async def test_urgent_stop_completes_task_without_classifier_or_inference(
    monkeypatch, tracing, forced_tool
):
    from venom_core.core.models import TaskRequest, TaskStatus
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    class Urgent(Provider):
        async def urgent(self, text, turn):
            assert conversation.current_conversation_context() is turn
            return "stopped" if text == "/extension stop" else None

        async def handle(self, text, turn):
            raise AssertionError("ordinary provider before policy")

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Urgent())
    conversation.set_conversation_registry(registry)
    classify = AsyncMock(side_effect=AssertionError("blocked LLM classifier called"))
    monkeypatch.setattr(dispatch, "_prepare_intent_and_context", classify)
    collector = Mock() if tracing else None
    monkeypatch.setattr(dispatch.metrics_module, "metrics_collector", collector)
    callback = Mock()
    state = SimpleNamespace(
        get_task=Mock(return_value=object()),
        update_status=AsyncMock(),
        add_log=Mock(),
        update_context=Mock(),
    )
    orch = SimpleNamespace(
        state_manager=state,
        request_tracer=Mock() if tracing else None,
        _trace_step_async=AsyncMock(),
        _broadcast_event=AsyncMock(),
        _persist_session_context=Mock(),
        _append_session_history=Mock(),
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: callback),
        context_builder=SimpleNamespace(preprocess_request=AsyncMock()),
        result_processor=SimpleNamespace(
            process_success=AsyncMock(), process_error=AsyncMock()
        ),
    )
    task_id = uuid4()
    await dispatch.run_task(
        orch,
        task_id,
        TaskRequest(
            content="/extension stop", session_id="chat", forced_tool=forced_tool
        ),
    )
    classify.assert_not_awaited()
    orch.context_builder.preprocess_request.assert_not_awaited()
    orch.result_processor.process_success.assert_not_awaited()
    orch.result_processor.process_error.assert_not_awaited()
    state.update_status.assert_awaited_with(
        task_id, TaskStatus.COMPLETED, result="stopped"
    )
    assert [
        item.kwargs["role"] for item in orch._append_session_history.call_args_list
    ] == [
        "user",
        "assistant",
    ]
    callback.assert_called_once_with("stopped")
    assert orch._broadcast_event.call_args.kwargs["event_type"] == "TASK_COMPLETED"
    if collector is not None:
        collector.increment_task_completed.assert_called_once_with()
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_native_voice_urgent_bypasses_model_switch_guard():
    from venom_core.api.audio_stream import _invoke_operator_agent

    class Urgent(Provider):
        async def urgent(self, text, turn):
            assert turn.actor == "voice"
            return "stopped" if text == "/extension stop" else None

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Urgent())
    conversation.set_conversation_registry(registry)
    entered = []

    @asynccontextmanager
    async def unavailable_model():
        entered.append(True)
        raise RuntimeError("runtime_switch_in_progress")
        yield

    operator = SimpleNamespace(process=AsyncMock())
    assert (
        await _invoke_operator_agent(
            operator,
            "/extension stop",
            mode="standard",
            legacy_guard=unavailable_model(),
        )
        == "stopped"
    )
    assert not entered
    operator.process.assert_not_awaited()
    prepared_legacy_guard = unavailable_model()
    with pytest.raises(RuntimeError, match="runtime_switch_in_progress"):
        await _invoke_operator_agent(
            operator, "ordinary", mode="standard", legacy_guard=prepared_legacy_guard
        )
    assert entered == [True]
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_finish_cleans_expired_context_and_optional_hooks_are_idempotent():
    provider = Provider()
    provider.prepare = AsyncMock()
    provider.finish = AsyncMock()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    turn = context(timeout_s=0.02)
    await registry.prepare("/extension", turn)
    await registry.prepare("/extension", turn)
    provider.prepare.assert_awaited_once()
    await asyncio.sleep(0.03)
    await registry.finish(turn)
    await registry.finish(turn)
    provider.finish.assert_awaited_once_with(turn)
    assert not registry._prepared


@pytest.mark.asyncio
async def test_finish_cleans_all_scopes_even_when_one_hook_fails():
    registry = conversation.ConversationProviderRegistry(None)
    first, second = Provider(), Provider()
    first.finish = AsyncMock(side_effect=RuntimeError("private finish failure"))
    second.finish = AsyncMock()
    await registry.register("first", first)
    await registry.register("second", second)
    turn = context()
    await registry.prepare("/extension", turn)
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_provider_failed"
    ):
        await registry.finish(turn)
    second.finish.assert_awaited_once_with(turn)
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_invalid_prepare_hook_fails_closed_and_disabled_scope_is_removed():
    provider = Provider()
    provider.prepare = Mock()
    provider.finish = AsyncMock()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    turn = context()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_provider_invalid"
    ):
        await registry.prepare("/extension", turn)
    provider.prepare.assert_not_called()
    await registry.unregister("example")
    assert not registry._prepared[turn]
    await registry.finish(turn)
    provider.finish.assert_not_awaited()
    await registry.close()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_registry_closed"
    ):
        await registry.prepare("any", turn)


@pytest.mark.asyncio
@pytest.mark.parametrize("pipeline", ["pcm", "encoded", "native"])
async def test_manual_during_delayed_asr_invalidates_the_original_voice_scope(
    monkeypatch, tmp_path, pipeline
):
    import numpy as np

    from venom_core.api.audio_stream import AudioStreamHandler

    started, release = asyncio.Event(), asyncio.Event()

    class Snapshot(Provider):
        epoch = 1

        def __init__(self):
            super().__init__()
            self.prepared, self.finished, self.handled, self.scopes = [], [], [], {}

        async def prepare(self, text, turn):
            assert text == ""
            assert turn.actor == "voice"
            assert conversation.current_conversation_context() is turn
            self.prepared.append(turn)
            self.scopes[turn.task_id] = self.epoch

        async def handle(self, text, turn):
            assert text == "/extension move"
            assert turn is self.prepared[0]
            assert conversation.current_conversation_context() is turn
            self.handled.append(turn)
            if self.scopes[turn.task_id] != self.epoch:
                raise RuntimeError("manual_during_asr")
            raise AssertionError("old utterance executed after manual intervention")

        async def finish(self, turn):
            assert turn is self.prepared[0]
            self.finished.append(turn)
            self.scopes.pop(turn.task_id, None)

    provider = Snapshot()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)

    async def delayed_asr(*args, **kwargs):
        assert conversation.current_conversation_context() is provider.prepared[0]
        started.set()
        await release.wait()
        return "/extension move"

    audio = np.array([1, 2], dtype=np.int16)
    handler = AudioStreamHandler()
    handler.audio_engine = SimpleNamespace(
        transcribe_checked=AsyncMock(side_effect=delayed_asr),
        speak=AsyncMock(return_value=audio),
    )
    metadata = []
    monkeypatch.setattr(handler, "_persist_voice_session", lambda **_: tmp_path)
    monkeypatch.setattr(handler, "_persist_encoded_voice_session", lambda *_: tmp_path)
    monkeypatch.setattr(handler, "_load_wav_int16", lambda _: (audio, 16000))
    monkeypatch.setattr(handler, "_write_wav", lambda *_: None)
    monkeypatch.setattr(handler, "_normalize_recorded_audio", lambda value: (value, {}))
    monkeypatch.setattr(
        handler,
        "_voice_route_runtime_config",
        lambda: {
            "voice_route_profile": "auto",
            "audio_decoder_profile": "faster_whisper",
            "audio_decoder_chain": ["faster_whisper"],
        },
    )
    monkeypatch.setattr(
        handler,
        "_resolve_audio_decoder_plan",
        lambda: {
            "selected": "gemma_native" if pipeline == "native" else "faster_whisper",
            "effective": "gemma_native" if pipeline == "native" else "faster_whisper",
            "fallback_reason": None,
            "should_try_native": pipeline == "native",
        },
    )
    monkeypatch.setattr(
        handler, "_handle_decoder_plan_pre_stt", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler, "_multi_runtime_runtime_snapshot_live", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_health_ok", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(handler, "_invoke_multi_runtime", AsyncMock())
    monkeypatch.setattr(
        handler,
        "_update_voice_session_metadata",
        lambda _dir, payload: metadata.append(payload),
    )
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _: {})
    monkeypatch.setattr(handler, "_connection_voice_mode", lambda _: "standard")
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())
    operator = SimpleNamespace(process=AsyncMock())
    if pipeline != "encoded":
        operation = handler._process_audio_buffer(1, [audio], operator)
    elif pipeline == "encoded":
        operation = handler._process_encoded_audio_buffer(1, [b"fixture"], operator)
    pending = asyncio.create_task(operation)
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        assert len(provider.prepared) == 1
        provider.epoch += 1
        release.set()
        await pending
        assert handler._send_json.call_args.args[1]["type"] == "error"
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
    assert provider.handled == provider.prepared == provider.finished
    assert not provider.scopes
    assert not registry._prepared
    handler.audio_engine.speak.assert_not_awaited()
    operator.process.assert_not_awaited()
    assert conversation.current_conversation_context() is None
    assert metadata[0]["conversation_id"] == provider.prepared[0].conversation_id
    handler._invoke_multi_runtime.assert_not_awaited()
    handler.audio_engine.transcribe_checked.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["silence", "error", "cancel"])
async def test_voice_input_scope_is_released_when_asr_does_not_produce_a_command(
    monkeypatch, tmp_path, outcome
):
    import numpy as np

    from venom_core.api.audio_stream import AudioStreamHandler

    provider = Provider()
    provider.prepare, provider.finish = AsyncMock(), AsyncMock()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)

    async def asr(*args, **kwargs):
        provider.prepare.assert_awaited_once()
        if outcome == "error":
            raise RuntimeError("asr failed")
        if outcome == "cancel":
            raise asyncio.CancelledError()
        return ""

    handler = AudioStreamHandler()
    handler.audio_engine = SimpleNamespace(
        transcribe_checked=AsyncMock(side_effect=asr)
    )
    monkeypatch.setattr(handler, "_persist_voice_session", lambda **_: tmp_path)
    monkeypatch.setattr(
        handler, "_handle_decoder_plan_pre_stt", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(handler, "_update_voice_session_metadata", Mock())
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _: {})
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    operation = handler._process_audio_buffer(
        1, [np.array([1, 2], dtype=np.int16)], None
    )
    if outcome == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await operation
    else:
        await operation
    provider.finish.assert_awaited_once()
    handler.audio_engine.transcribe_checked.assert_awaited_once()
    assert provider.prepare.call_args.args[0] == ""
    assert provider.prepare.call_args.args[1] is provider.finish.call_args.args[0]
    assert not provider.calls
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_unmatched_expired_chat_falls_through_without_renewing_deadline(
    monkeypatch,
):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    class Matching(Provider):
        def accepts(self, text, turn):
            assert conversation.current_conversation_context() is turn
            return text.startswith("/extension")

    provider = Matching()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    stale = context(timeout_s=0)
    original_deadline = stale.deadline
    assert await registry.handle("ordinary long chat", stale) is None
    assert await registry.urgent("ordinary long chat", stale) is None
    execution = AsyncMock(return_value="normal reply")
    monkeypatch.setattr(
        dispatch, "get_active_llm_runtime", lambda: SimpleNamespace(provider="ollama")
    )
    monkeypatch.setattr(
        dispatch, "ExecutionStrategy", lambda _: SimpleNamespace(execute=execution)
    )
    orch = SimpleNamespace(
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: Mock())
    )
    with conversation.conversation_turn(stale):
        assert (
            await dispatch._execute_with_stream_callback(
                orch,
                uuid4(),
                "GENERAL_CHAT",
                "context",
                TaskRequest(content="ordinary"),
            )
            == "normal reply"
        )
    execution.assert_awaited_once()
    assert not provider.calls
    assert stale.deadline == original_deadline
    assert conversation.current_conversation_context() is None
    for route in (registry.handle, registry.urgent):
        provider.urgent = AsyncMock(return_value="stopped")
        with pytest.raises(
            conversation.ConversationProviderError, match="conversation_deadline"
        ):
            await route("/extension move", stale)
    assert not provider.calls
    assert stale.deadline == original_deadline
    provider.urgent.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["not_callable", "async", "not_bool", "throws"])
async def test_optional_accepts_requires_a_synchronous_boolean_predicate(kind):
    provider = Provider()
    if kind == "not_callable":
        provider.accepts = True
    elif kind == "async":
        provider.accepts = AsyncMock(return_value=True)
    elif kind == "not_bool":
        provider.accepts = Mock(return_value="yes")
    else:
        provider.accepts = Mock(side_effect=RuntimeError("private prefilter detail"))
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    prepared_context_4 = context()
    with pytest.raises(conversation.ConversationProviderError):
        await registry.handle("/extension", prepared_context_4)
    assert not provider.calls
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("forced_tool", [None, "git"])
async def test_explicit_forced_tool_preserves_dispatcher_and_other_tool_intents(
    monkeypatch, forced_tool
):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    provider = Provider()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    monkeypatch.setattr(
        dispatch, "get_active_llm_runtime", lambda: SimpleNamespace(provider="ollama")
    )
    execution = AsyncMock(return_value="forced tool reply")
    monkeypatch.setattr(
        dispatch, "ExecutionStrategy", lambda _: SimpleNamespace(execute=execution)
    )
    orch = SimpleNamespace(
        state_manager=Mock(),
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: Mock()),
        request_tracer=None,
    )
    result = await dispatch._execute_with_stream_callback(
        orch,
        uuid4(),
        "SYSTEM_DIAGNOSTICS",
        "context",
        TaskRequest(content="/extension", forced_tool=forced_tool),
    )
    if forced_tool is None:
        assert result == "handled"
        assert len(provider.calls) == 1
        execution.assert_not_awaited()
    else:
        assert result == "forced tool reply"
        assert not provider.calls
        execution.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("pipeline", ["pcm", "encoded", "native"])
@pytest.mark.parametrize("actor", [None, "chat"])
async def test_private_audio_pipeline_explicitly_rejects_missing_or_nonvoice_context(
    monkeypatch, tmp_path, pipeline, actor
):
    from venom_core.api.audio_stream import AudioStreamHandler

    handler = AudioStreamHandler()
    if pipeline == "pcm":
        operation = handler._process_audio_buffer_in_turn(1, [], None)
    elif pipeline == "encoded":
        operation = handler._process_encoded_audio_buffer_in_turn(1, [], None)
    else:
        handler.audio_engine = SimpleNamespace(speak=AsyncMock())
        monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
        monkeypatch.setattr(
            handler, "_multi_runtime_runtime_snapshot_live", AsyncMock(return_value={})
        )
        monkeypatch.setattr(
            handler, "_multi_runtime_health_ok", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(
            handler,
            "_invoke_multi_runtime",
            AsyncMock(
                return_value={"transcription": "/extension", "response_text": "x"}
            ),
        )
        monkeypatch.setattr(handler, "_send_json", AsyncMock())
        operation = handler._process_native_multi_runtime_in_turn(
            1, tmp_path, tmp_path / "fixture.wav", {}, 0.0, None
        )
    scope = conversation.conversation_turn(context(actor)) if actor else nullcontext()
    with scope:
        with pytest.raises(RuntimeError, match="voice_context_required"):
            await operation


@pytest.mark.asyncio
async def test_real_caller_cancellation_propagates_and_resets_context():
    started = asyncio.Event()

    class Waiting(Provider):
        async def handle(self, text, turn):
            started.set()
            await asyncio.Event().wait()

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Waiting())
    pending = asyncio.create_task(registry.handle("/extension", context()))
    await started.wait()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await registry.drain()
    assert not registry._active
    assert conversation.current_conversation_context() is None
    await registry.close()


@pytest.mark.asyncio
async def test_provider_self_cancellation_is_a_typed_error_not_caller_cancellation():
    class Cancelled(Provider):
        async def handle(self, text, turn):
            raise asyncio.CancelledError()

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Cancelled())
    prepared_context_5 = context()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_provider_cancelled"
    ):
        await registry.handle("/extension", prepared_context_5)
    assert not registry._active
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value", [RuntimeError("returned error"), asyncio.CancelledError(), TimeoutError()]
)
async def test_returned_exception_is_invalid_output_not_a_thrown_provider_error(value):
    class Invalid(Provider):
        async def handle(self, text, turn):
            return value

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Invalid())
    prepared_context = context()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_invalid_output"
    ):
        await registry.handle("/extension", prepared_context)
    assert not registry._active
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_provider_thrown_timeout_retains_deadline_classification():
    class TimedOut(Provider):
        async def handle(self, text, turn):
            raise TimeoutError("provider timeout")

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", TimedOut())
    prepared_context_2 = context()
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_deadline"
    ):
        await registry.handle("/extension", prepared_context_2)
    assert not registry._active
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_provider_timeout_cancels_child_and_releases_active_tracking():
    cleaned = asyncio.Event()

    class Waiting(Provider):
        async def handle(self, text, turn):
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Waiting())
    prepared_context_3 = context(timeout_s=0.02)
    with pytest.raises(
        conversation.ConversationProviderError, match="conversation_deadline"
    ):
        await registry.handle("/extension", prepared_context_3)
    await registry.drain()
    assert cleaned.is_set()
    assert not registry._active
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("late_error", [False, True])
async def test_deadline_returns_while_suppressed_cancellation_is_tracked(late_error):
    started, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Suppressing(Provider):
        async def handle(self, text, turn):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
            if late_error:
                raise RuntimeError("late provider error")
            return "stale response"

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Suppressing())
    pending = asyncio.create_task(
        registry.handle("/extension", context(timeout_s=0.02))
    )
    try:
        await started.wait()
        done, _ = await asyncio.wait({pending}, timeout=0.3)
        assert pending in done, (
            "provider cancellation must not extend the host deadline"
        )
        with pytest.raises(
            conversation.ConversationProviderError, match="conversation_deadline"
        ):
            await pending
        await cancelled.wait()
        assert len(registry._active) == 1
        assert not next(iter(registry._active)).done()
        assert conversation.current_conversation_context() is None
        drainer = asyncio.create_task(registry.drain())
        await asyncio.sleep(0)
        drainer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await drainer
        assert len(registry._active) == 1
    finally:
        release.set()
        await registry.drain()
        await asyncio.gather(pending, return_exceptions=True)
    assert not registry._active


@pytest.mark.asyncio
async def test_caller_cancellation_does_not_wait_for_suppressing_provider_cleanup():
    started, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Suppressing(Provider):
        async def handle(self, text, turn):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
            return "stale response"

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Suppressing())
    pending = asyncio.create_task(registry.handle("/extension", context()))
    try:
        await started.wait()
        pending.cancel()
        done, _ = await asyncio.wait({pending}, timeout=0.3)
        assert pending in done, "provider cleanup must not swallow caller cancellation"
        with pytest.raises(asyncio.CancelledError):
            await pending
        await cancelled.wait()
        assert len(registry._active) == 1
        assert conversation.current_conversation_context() is None
    finally:
        release.set()
        await registry.drain()
        await asyncio.gather(pending, return_exceptions=True)
    assert not registry._active


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["chat", "voice"])
async def test_disabling_child_provider_finishes_host_task_or_voice_error(
    monkeypatch, tmp_path, entry
):
    import numpy as np

    from venom_core.api.audio_stream import AudioStreamHandler
    from venom_core.core.models import TaskRequest, TaskStatus
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch
    from venom_core.core.orchestrator.task_pipeline.result_processor import (
        ResultProcessor,
    )

    started = asyncio.Event()

    class Waiting(Provider):
        async def handle(self, text, turn):
            started.set()
            await asyncio.Event().wait()

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Waiting())
    conversation.set_conversation_registry(registry)
    if entry == "chat":
        state = SimpleNamespace(
            get_task=Mock(return_value=SimpleNamespace(context_history={})),
            update_status=AsyncMock(),
            add_log=Mock(),
        )
        orch = SimpleNamespace(
            state_manager=state,
            request_tracer=None,
            _broadcast_event=AsyncMock(),
            _persist_session_context=Mock(),
            _append_session_history=Mock(),
            context_builder=SimpleNamespace(preprocess_request=AsyncMock()),
            _is_perf_test_prompt=Mock(return_value=False),
            validator=SimpleNamespace(validate_forced_tool=Mock()),
            NON_LEARNING_INTENTS={"GENERAL_CHAT"},
            streaming_handler=SimpleNamespace(create_stream_callback=lambda _: Mock()),
            _build_error_envelope=Mock(return_value={"error_code": "agent_error"}),
            _set_runtime_error=Mock(),
        )
        orch.result_processor = ResultProcessor(orch)
        monkeypatch.setattr(
            dispatch,
            "_prepare_intent_and_context",
            AsyncMock(return_value=("GENERAL_CHAT", "context", False, {})),
        )
        monkeypatch.setattr(dispatch, "_emit_classification_trace", Mock())
        monkeypatch.setattr(dispatch, "_broadcast_intent", AsyncMock())
        monkeypatch.setattr(dispatch, "_resolve_planned_provider", lambda *_: None)
        monkeypatch.setattr(
            dispatch,
            "_handle_policy_block_global_pre_execution",
            AsyncMock(return_value=False),
        )
        pending = asyncio.create_task(
            dispatch.run_task(orch, uuid4(), TaskRequest(content="/extension"))
        )
    else:
        handler = AudioStreamHandler()
        handler.audio_engine = SimpleNamespace(
            transcribe_checked=AsyncMock(return_value="/extension"), speak=AsyncMock()
        )
        monkeypatch.setattr(handler, "_persist_voice_session", lambda **_: tmp_path)
        monkeypatch.setattr(
            handler, "_handle_decoder_plan_pre_stt", AsyncMock(return_value=False)
        )
        monkeypatch.setattr(handler, "_update_voice_session_metadata", Mock())
        monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _: {})
        monkeypatch.setattr(handler, "_send_json", AsyncMock())
        operator = SimpleNamespace(process=AsyncMock())
        pending = asyncio.create_task(
            handler._process_audio_buffer(
                1, [np.array([1, 2], dtype=np.int16)], operator
            )
        )
    await asyncio.wait_for(started.wait(), timeout=5)
    await registry.unregister("example")
    await pending
    if entry == "chat":
        assert state.update_status.call_args.args[1] == TaskStatus.FAILED
        assert (
            "conversation_provider_disabled"
            in state.update_status.call_args.kwargs["result"]
        )
    else:
        error = handler._send_json.call_args.args[1]
        assert error == {"type": "error", "message": "conversation_provider_disabled"}
        handler.audio_engine.speak.assert_not_awaited()
        operator.process.assert_not_awaited()
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_real_kernel_refresh_keeps_the_same_provider(monkeypatch):
    from venom_core.core import dispatcher as dispatcher_module
    from venom_core.core.orchestrator import kernel_manager

    registry = conversation.ConversationProviderRegistry(None)
    provider = Provider()
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    runtime = SimpleNamespace(config_hash="new-runtime")
    monkeypatch.setattr(kernel_manager, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(
        kernel_manager,
        "KernelBuilder",
        lambda: SimpleNamespace(build_kernel=lambda: object()),
    )
    monkeypatch.setattr(
        dispatcher_module,
        "TaskDispatcher",
        lambda kernel, **kwargs: SimpleNamespace(kernel=kernel),
    )
    manager = kernel_manager.KernelManager(SimpleNamespace(goal_store=object()))
    manager.refresh_kernel(runtime)
    assert (
        await conversation.handle_conversation_turn("/extension", context())
        == "handled"
    )
    assert registry.providers["example"] is provider
    assert len(provider.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_transcription", [True, False])
async def test_native_generation_never_routes_output_to_a_late_registered_provider(
    monkeypatch, tmp_path, explicit_transcription
):
    import numpy as np

    from venom_core.api.audio_stream import AudioStreamHandler

    registry = conversation.ConversationProviderRegistry(None)
    provider = Provider()
    conversation.set_conversation_registry(registry)
    handler = AudioStreamHandler()
    handler.audio_engine = SimpleNamespace(
        speak=AsyncMock(return_value=np.array([1, 2], dtype=np.int16))
    )
    metadata = []
    monkeypatch.setattr(handler, "_multi_runtime_runtime_selected", lambda: True)
    monkeypatch.setattr(
        handler, "_multi_runtime_runtime_snapshot_live", AsyncMock(return_value={})
    )
    monkeypatch.setattr(
        handler, "_multi_runtime_health_ok", AsyncMock(return_value=True)
    )
    result = {"text": "/extension", "response_text": "model reply"}
    if explicit_transcription:
        result["transcription"] = "/extension"

    async def complete_native(*_):
        await registry.register("example", provider)
        return result

    monkeypatch.setattr(
        handler, "_invoke_multi_runtime", AsyncMock(side_effect=complete_native)
    )
    monkeypatch.setattr(
        handler,
        "_update_voice_session_metadata",
        lambda _dir, payload: metadata.append(payload),
    )
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _agent: {})
    monkeypatch.setattr(handler, "_connection_voice_mode", lambda _cid: "standard")
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())
    assert (
        await handler._process_native_multi_runtime_pipeline(
            1, tmp_path / "voice-session", tmp_path / "audio.wav", {}, 0.0, None
        )
        is True
    )
    handler.audio_engine.speak.assert_awaited_once_with("model reply")
    handler._invoke_multi_runtime.assert_awaited_once()
    assert metadata[0]["conversation_provider_handled"] is False
    assert not provider.calls
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
async def test_guarded_voice_detection_refreshes_factories_and_respects_lifecycle():
    assert await conversation.has_voice_providers() is False
    provider = Provider()
    enabled = True
    factory = Mock(return_value=provider)
    registry = conversation.ConversationProviderRegistry(
        None, lambda: {"example": factory} if enabled else {}
    )
    conversation.set_conversation_registry(registry)
    assert await conversation.has_voice_providers() is True
    assert await conversation.has_voice_providers() is True
    factory.assert_called_once()
    enabled = False
    assert await conversation.has_voice_providers() is False
    assert provider.closed
    await registry.close()
    assert await registry.has_voice_providers() is False


@pytest.mark.asyncio
@pytest.mark.parametrize("pipeline", ["pcm", "encoded"])
@pytest.mark.parametrize(
    "outcome,invalid_contract",
    [
        (name, False)
        for name in (
            "stop",
            "stop_without_agent",
            "handled",
            "ordinary",
            "silence",
            "error",
            "cancel",
            "no_agent",
        )
    ]
    + [("stop_without_agent", True)],
)
async def test_guarded_voice_routes_one_real_asr_before_any_generation(
    monkeypatch, tmp_path, pipeline, outcome, invalid_contract
):
    import numpy as np

    from venom_core.api import audio_stream

    monkeypatch.setattr(
        audio_stream.ollama_audio, "supports_audio", AsyncMock(return_value=False)
    )

    class VoiceExtension(Provider):
        enabled = False  # Emergency routing remains available while tools are off.

        def __init__(self):
            super().__init__()
            self.prepared, self.finished = [], []

        async def prepare(self, text, turn):
            assert text == ""
            assert turn.actor == "voice"
            assert conversation.current_conversation_context() is turn
            self.prepared.append(turn)

        async def urgent(self, text, turn):
            assert turn is self.prepared[0]
            return "Stopped" if text == "/extension stop" else None

        async def finish(self, turn):
            self.finished.append(turn)

    provider = VoiceExtension()
    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", provider)
    conversation.set_conversation_registry(registry)
    text = (
        "/extension stop"
        if outcome.startswith("stop")
        else "/extension status"
        if outcome == "handled"
        else ""
        if outcome == "silence"
        else "ordinary chat"
    )

    async def transcribe(*args, **kwargs):
        assert conversation.current_conversation_context() is provider.prepared[0]
        if outcome == "error":
            raise RuntimeError("fixture ASR failed")
        if outcome == "cancel":
            raise asyncio.CancelledError()
        return text

    audio = np.array([1, 2], dtype=np.int16)
    handler = audio_stream.AudioStreamHandler()
    handler.audio_engine = SimpleNamespace(
        transcribe_checked=AsyncMock(side_effect=transcribe),
        listen=AsyncMock(side_effect=AssertionError("unchecked ASR")),
        transcribe_file=Mock(side_effect=AssertionError("duplicate file ASR")),
        speak=AsyncMock(return_value=audio),
    )
    initial_plan = {
        "chain": ["gemma_native"],
        "selected": "gemma_native",
        "effective": "gemma_native",
        "should_try_native": True,
        "fallback_reason": "",
    }
    if invalid_contract:
        initial_plan.update(
            chain=[],
            selected="",
            effective="none",
            should_try_native=False,
            fallback_reason="voice route contract invalid",
        )
    monkeypatch.setattr(handler, "_resolve_audio_decoder_plan", lambda: initial_plan)
    monkeypatch.setattr(handler, "_persist_voice_session", lambda **_: tmp_path)
    monkeypatch.setattr(handler, "_persist_encoded_voice_session", lambda *_: tmp_path)
    monkeypatch.setattr(handler, "_load_wav_int16", lambda _: (audio, 16000))
    monkeypatch.setattr(handler, "_write_wav", lambda *_: None)
    monkeypatch.setattr(handler, "_normalize_recorded_audio", lambda value: (value, {}))
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _: {})
    monkeypatch.setattr(handler, "_connection_voice_mode", lambda _: "standard")
    monkeypatch.setattr(handler, "_update_voice_session_metadata", Mock())
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())
    monkeypatch.setattr(
        handler,
        "_invoke_multi_runtime",
        AsyncMock(side_effect=AssertionError("native generation")),
    )
    monkeypatch.setattr(handler, "_multi_runtime_health_ok", AsyncMock())
    monkeypatch.setattr(handler, "_multi_runtime_runtime_snapshot_live", AsyncMock())
    monkeypatch.setattr(
        audio_stream,
        "assert_runtime_request_allowed",
        Mock(side_effect=AssertionError("pre-ASR model guard")),
    )
    agent = SimpleNamespace(process=AsyncMock(return_value="ordinary reply"))
    operator = None if outcome in {"stop_without_agent", "no_agent"} else agent
    operation = (
        handler._process_audio_buffer(1, [audio], operator)
        if pipeline == "pcm"
        else handler._process_encoded_audio_buffer(1, [b"fixture"], operator)
    )
    if outcome == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await operation
    else:
        await operation
    handler.audio_engine.transcribe_checked.assert_awaited_once()
    handler.audio_engine.listen.assert_not_awaited()
    handler.audio_engine.transcribe_file.assert_not_called()
    handler._invoke_multi_runtime.assert_not_awaited()
    handler._multi_runtime_health_ok.assert_not_awaited()
    handler._multi_runtime_runtime_snapshot_live.assert_not_awaited()
    assert provider.prepared == provider.finished
    assert len(provider.prepared) == 1
    assert not registry._prepared
    assert not registry._active
    assert conversation.current_conversation_context() is None
    metadata = [
        call.args[1] for call in handler._update_voice_session_metadata.call_args_list
    ]
    assert any(
        item.get("voice_pipeline_mode") == "intermediary_local_stt" for item in metadata
    )
    assert any(item.get("guarded_voice") is True for item in metadata)
    assert any(
        item.get("decoder_selected") == initial_plan["selected"]
        and item.get("decoder_effective") == "faster_whisper"
        for item in metadata
    )
    if invalid_contract:
        assert any(
            "contract invalid" in item.get("decoder_fallback_reason", "")
            for item in metadata
        )
    messages = [call.args[1] for call in handler._send_json.call_args_list]
    if outcome in {"silence", "error", "cancel", "no_agent"}:
        agent.process.assert_not_awaited()
        handler.audio_engine.speak.assert_not_awaited()
        assert not any(item["type"] == "response_text" for item in messages)
        if outcome == "error":
            assert messages[-1] == {"type": "error", "message": "fixture ASR failed"}
        elif outcome != "cancel":
            assert messages[-1]["type"] in {"complete", "transcription"}
    else:
        expected = (
            "Stopped"
            if outcome.startswith("stop")
            else "handled"
            if outcome == "handled"
            else "ordinary reply"
        )
        handler.audio_engine.speak.assert_awaited_once_with(expected)
        assert {"type": "response_text", "text": expected} in messages
        assert messages[-1] == {"type": "complete"}
        assert agent.process.await_count == int(outcome == "ordinary")


@pytest.mark.asyncio
async def test_registered_provider_overrides_invalid_native_decoder_contract(
    monkeypatch,
):
    from venom_core.api.audio_stream import AudioStreamHandler

    registry = conversation.ConversationProviderRegistry(None)
    await registry.register("example", Provider())
    conversation.set_conversation_registry(registry)
    handler = AudioStreamHandler()
    invalid = {
        "chain": [],
        "selected": "",
        "effective": "none",
        "should_try_native": False,
        "fallback_reason": "voice route contract invalid",
    }
    monkeypatch.setattr(handler, "_resolve_audio_decoder_plan", lambda: invalid)
    plan = await handler._resolve_voice_input_decoder_plan()
    assert plan["selected"] == ""
    assert plan["chain"] == []
    assert plan["effective"] == "faster_whisper"
    assert plan["guarded_voice"] is True
    assert "guarded conversation" in plan["fallback_reason"]
    assert "contract invalid" in plan["fallback_reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("registry_state", ["absent", "empty", "closed"])
async def test_voice_without_registered_providers_preserves_native_plan(
    monkeypatch, registry_state
):
    from venom_core.api.audio_stream import AudioStreamHandler

    if registry_state != "absent":
        registry = conversation.ConversationProviderRegistry(None)
        if registry_state == "closed":
            await registry.close()
        conversation.set_conversation_registry(registry)
    handler = AudioStreamHandler()
    native = {
        "chain": ["gemma_native"],
        "selected": "gemma_native",
        "effective": "gemma_native",
        "should_try_native": True,
        "fallback_reason": "",
    }
    monkeypatch.setattr(handler, "_resolve_audio_decoder_plan", lambda: native)
    assert await handler._resolve_voice_input_decoder_plan() == native


@pytest.mark.asyncio
@pytest.mark.parametrize("pipeline", ["pcm", "encoded"])
@pytest.mark.parametrize("asr_error", [False, True])
async def test_late_voice_provider_fallback_uses_only_checked_host_asr(
    monkeypatch, tmp_path, pipeline, asr_error
):
    import numpy as np

    from venom_core.api import audio_stream

    registry = conversation.ConversationProviderRegistry(None)
    conversation.set_conversation_registry(registry)
    provider = Provider()
    decisions = []

    async def detect_provider():
        if not decisions:
            decisions.append(False)
            return False
        await registry.register("example", provider)
        decisions.append(True)
        return True

    async def transcribe(*_, **__):
        assert decisions == [False, True]
        assert conversation.current_conversation_context().actor == "voice"
        if asr_error:
            raise RuntimeError("fixture ASR failed")
        return "/extension"

    audio = np.array([1, 2], dtype=np.int16)
    handler = audio_stream.AudioStreamHandler()
    handler.audio_engine = SimpleNamespace(
        transcribe_checked=AsyncMock(side_effect=transcribe),
        listen=AsyncMock(side_effect=AssertionError("unchecked ASR")),
        transcribe_file=Mock(side_effect=AssertionError("duplicate file ASR")),
        speak=AsyncMock(return_value=audio),
    )
    monkeypatch.setattr(audio_stream, "has_voice_providers", detect_provider)
    monkeypatch.setattr(audio_stream, "assert_runtime_request_allowed", Mock())
    monkeypatch.setattr(
        handler,
        "_resolve_audio_decoder_plan",
        lambda: {
            "selected": "gemma_native",
            "effective": "gemma_native",
            "should_try_native": True,
            "fallback_reason": "",
        },
    )
    monkeypatch.setattr(handler, "_persist_voice_session", lambda **_: tmp_path)
    monkeypatch.setattr(handler, "_persist_encoded_voice_session", lambda *_: tmp_path)
    monkeypatch.setattr(handler, "_load_wav_int16", lambda _: (audio, 22050))
    monkeypatch.setattr(handler, "_normalize_recorded_audio", lambda value: (value, {}))
    monkeypatch.setattr(handler, "_write_wav", Mock())
    monkeypatch.setattr(handler, "_build_runtime_metadata", lambda _: {})
    monkeypatch.setattr(handler, "_update_voice_session_metadata", Mock())
    monkeypatch.setattr(handler, "_send_json", AsyncMock())
    monkeypatch.setattr(handler, "_send_audio", AsyncMock())
    monkeypatch.setattr(handler, "_invoke_multi_runtime", AsyncMock())
    monkeypatch.setattr(handler, "_multi_runtime_health_ok", AsyncMock())
    if pipeline == "pcm":
        await handler._process_audio_buffer(1, [audio], None, sample_rate=22050)
    else:
        await handler._process_encoded_audio_buffer(1, [b"fixture"], None)
    handler.audio_engine.transcribe_checked.assert_awaited_once()
    call = handler.audio_engine.transcribe_checked.call_args
    assert np.array_equal(call.args[0], audio)
    assert call.kwargs["sample_rate"] == 22050
    handler.audio_engine.listen.assert_not_awaited()
    handler.audio_engine.transcribe_file.assert_not_called()
    handler._invoke_multi_runtime.assert_not_awaited()
    handler._multi_runtime_health_ok.assert_not_awaited()
    metadata = [
        call.args[1] for call in handler._update_voice_session_metadata.call_args_list
    ]
    assert any(
        item.get("decoder_source") == "faster_whisper"
        and item.get("decoder_effective") == "faster_whisper"
        for item in metadata
    )
    if asr_error:
        assert not provider.calls
        handler.audio_engine.speak.assert_not_awaited()
        assert handler._send_json.call_args.args[1] == {
            "type": "error",
            "message": "fixture ASR failed",
        }
    else:
        assert len(provider.calls) == 1
        assert provider.calls[0][1].actor == "voice"
        handler.audio_engine.speak.assert_awaited_once_with("handled")
    assert not registry._active
    assert not registry._prepared
    assert conversation.current_conversation_context() is None


@pytest.mark.parametrize("previous_closed", [None, False, True])
def test_reused_app_lifespan_owns_a_fresh_registry_each_cycle(
    monkeypatch, previous_closed
):
    instances = []
    previous = None
    if previous_closed is not None:
        previous = conversation.ConversationProviderRegistry(None)
        previous.closed = previous_closed
    conversation.set_conversation_registry(previous)

    @asynccontextmanager
    async def startup(app):
        app.state.started = getattr(app.state, "started", 0) + 1
        yield

    app = FastAPI(lifespan=startup)

    def factory(host):
        assert host is app
        assert app.state.started == len(instances) + 1
        provider = Provider()
        instances.append(provider)
        return provider

    monkeypatch.setattr(
        module_registry,
        "_conversation_provider_factories",
        lambda _, diagnostics=None: {"example": factory},
    )
    module_registry._install_conversation_provider_lifespan(app, SimpleNamespace())
    module_registry._install_conversation_provider_lifespan(app, SimpleNamespace())

    @app.post("/task/{task_id}")
    async def task_turn(task_id: str):
        turn = conversation.create_conversation_context("chat", task_id=task_id)
        registry = conversation.get_conversation_registry()
        assert registry is app.state.conversation_providers
        assert not registry.closed
        await registry.prepare("/extension", turn)
        try:
            result = await conversation.handle_conversation_turn("/extension", turn)
            return {"task_id": task_id, "result": result}
        finally:
            await registry.finish(turn)

    registries = []
    for index in range(2):
        with TestClient(app) as client:
            registry = app.state.conversation_providers
            registries.append(registry)
            response = client.post(f"/task/task-{index}")
            assert response.status_code == 200
            assert response.json() == {"task_id": f"task-{index}", "result": "handled"}
            assert not instances[-1].closed
        assert registry.closed
        assert instances[-1].closed
        expected = previous if previous_closed is False else None
        assert conversation.get_conversation_registry() is expected
    assert registries[0] is not registries[1]
    assert len(instances) == 2
    assert [len(provider.calls) for provider in instances] == [1, 1]


def manifest(tmp_path, factory="example_module:create_provider"):
    path = tmp_path / "module.json"
    path.write_text(
        json.dumps(
            {
                "module_id": "example",
                "backend": {
                    "router_import": "example_module:router",
                    "conversation_provider_import": factory,
                    "feature_flag": "ENABLE_EXAMPLE",
                    "data_policy": {
                        "storage_mode": "core_prefixed",
                        "mutation_guard": "core_environment_policy",
                        "state_files": ["runtime-state.json"],
                    },
                },
            }
        )
    )
    return path


def test_manifest_validates_optional_factory_import(tmp_path):
    path = manifest(tmp_path, "bad-import")
    settings = SimpleNamespace(API_OPTIONAL_MODULES=f"manifest:{path}")
    assert any(
        "conversation_provider_import" in error
        for error in module_registry.validate_optional_modules_config(settings)
    )
    assert module_registry._parse_manifest_file(str(path)) is None


def test_optional_provider_lifecycle_reuses_app_domain_and_survives_kernel_refresh(
    tmp_path, monkeypatch
):
    provider = Provider()
    domain = object()
    created = []
    module = ModuleType("example_module")
    module.router = APIRouter()

    def factory(app):
        assert app.state.domain is domain
        created.append(app)
        return provider

    module.create_provider = factory
    monkeypatch.setitem(__import__("sys").modules, module.__name__, module)
    settings = SimpleNamespace(
        API_OPTIONAL_MODULES=f"manifest:{manifest(tmp_path)}", ENABLE_EXAMPLE=True
    )

    @asynccontextmanager
    async def core_lifespan(app):
        app.state.domain = domain
        yield
        assert provider.closed
        del app.state.domain

    app = FastAPI(lifespan=core_lifespan)
    assert module_registry.include_optional_api_routers(app, settings) == ["example"]
    with TestClient(app):
        registry = app.state.conversation_providers
        assert registry.providers["example"] is provider
        app.state.kernel = object()
        assert app.state.conversation_providers is registry
        assert len(created) == 1
    assert provider.closed
    assert not hasattr(app.state, "domain")
    assert conversation.get_conversation_registry() is None


def test_optional_provider_startup_failure_cleans_partial_registry(monkeypatch):
    provider = Provider()
    factories = {
        "first": lambda app: provider,
        "invalid": lambda app: object(),
    }
    monkeypatch.setattr(
        module_registry,
        "_conversation_provider_factories",
        lambda _, diagnostics=None: factories,
    )
    app = FastAPI()
    module_registry._install_conversation_provider_lifespan(app, object())
    with TestClient(app):
        registry = app.state.conversation_providers
        assert list(registry.providers) == ["first"]
        assert registry.failures["invalid"] == "provider_initialization_failed"
    assert provider.closed
    assert not app.state.conversation_providers.providers
    assert conversation.get_conversation_registry() is None


def test_provider_factories_skip_disabled_and_restore_import_paths(
    tmp_path, monkeypatch
):
    import sys

    path = manifest(tmp_path)
    settings = SimpleNamespace(
        API_OPTIONAL_MODULES=f"manifest:{path}", ENABLE_EXAMPLE=False
    )
    importer = Mock(side_effect=AssertionError("disabled factory imported"))
    monkeypatch.setattr(module_registry.importlib, "import_module", importer)
    assert module_registry._conversation_provider_factories(settings) == {}
    importer.assert_not_called()

    settings.ENABLE_EXAMPLE = True
    monkeypatch.setattr(
        module_registry.importlib,
        "import_module",
        Mock(return_value=SimpleNamespace(create_provider=None)),
    )
    before = list(sys.path)
    assert module_registry._conversation_provider_factories(settings) == {}
    assert sys.path == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["missing_task", "missing_registry", "selected_provider"]
)
async def test_selected_module_conversation_checks_task_and_resets_stream(
    monkeypatch, scenario
):
    from venom_core.core.models import TaskRequest
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    callback = Mock()
    reset = Mock()
    strategy = Mock()
    registry = SimpleNamespace(handle_selected=AsyncMock(return_value="module reply"))
    task = SimpleNamespace(
        context_history={"response_template": {"template_id": "example:conversation"}}
    )
    orch = SimpleNamespace(
        state_manager=SimpleNamespace(
            get_task=Mock(return_value=None if scenario == "missing_task" else task),
            update_context=Mock(),
        ),
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: callback),
        request_tracer=Mock(),
    )
    monkeypatch.setattr(
        dispatch, "get_active_llm_runtime", lambda: SimpleNamespace(provider="ollama")
    )
    monkeypatch.setattr(
        dispatch, "set_llm_stream_callback", lambda _: "module-stream-token"
    )
    monkeypatch.setattr(dispatch, "reset_llm_stream_callback", reset)
    monkeypatch.setattr(
        dispatch,
        "get_conversation_registry",
        lambda: None if scenario == "missing_registry" else registry,
    )
    monkeypatch.setattr(dispatch, "ExecutionStrategy", strategy)
    request = TaskRequest(content="/extension", session_id="module-session")
    task_id = uuid4()
    if scenario == "selected_provider":
        assert (
            await dispatch._execute_with_stream_callback(
                orch, task_id, "MODULE_CONVERSATION", "context", request
            )
            == "module reply"
        )
        registry.handle_selected.assert_awaited_once()
        assert registry.handle_selected.call_args.args[0:2] == ("example", "/extension")
        callback.assert_called_once_with("module reply")
    else:
        reason = (
            "conversation_task_missing"
            if scenario == "missing_task"
            else "conversation_provider_disabled"
        )
        with pytest.raises(RuntimeError, match=reason):
            await dispatch._execute_with_stream_callback(
                orch, task_id, "MODULE_CONVERSATION", "context", request
            )
        registry.handle_selected.assert_not_awaited()
        callback.assert_not_called()
    strategy.assert_not_called()
    reset.assert_called_once_with("module-stream-token")
    assert conversation.current_conversation_context() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("isolate", [True, False])
async def test_invalid_provider_is_closed_before_retry_or_propagation(isolate):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from venom_core.services.conversation_providers import (
        ConversationProviderError,
        ConversationProviderRegistry,
    )

    providers = []

    def factory(_app):
        provider = SimpleNamespace(handle=lambda *_args: None, close=AsyncMock())
        providers.append(provider)
        return provider

    registry = ConversationProviderRegistry(
        SimpleNamespace(), lambda: {"invalid": factory}, isolate_failures=isolate
    )
    if isolate:
        await registry.refresh()
        assert registry.failures["invalid"] == "provider_initialization_failed"
    else:
        with pytest.raises(
            ConversationProviderError, match="conversation_provider_invalid"
        ):
            await registry.refresh()
    providers[0].close.assert_awaited_once()
    assert registry.providers == {}
    registry._retry_after.clear()
    if isolate:
        await registry.refresh()
        assert len(providers) == 2
        providers[1].close.assert_awaited_once()
    await registry.close()
