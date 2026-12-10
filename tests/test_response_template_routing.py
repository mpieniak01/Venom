"""Regression coverage for shared response planning without model activation."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from venom_core.core.models import TaskRequest
from venom_core.execution.maf_runtime import AgentRuntime as Kernel
from venom_core.services import conversation_providers as conversation
from venom_core.services.execution_template_planner import resolve_response_template


@pytest.fixture
def registry():
    previous = conversation.set_conversation_registry(None)
    value = conversation.ConversationProviderRegistry(None)
    conversation.set_conversation_registry(value)
    yield value
    conversation.set_conversation_registry(previous)


class StatusProvider:
    def __init__(self):
        self.handle = AsyncMock(return_value="fresh device status")

    def accepts(self, text, context):
        return text == "/device status"


@pytest.mark.asyncio
async def test_template_skips_classifier_context_and_executes_bound_handler(registry):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    provider = StatusProvider()
    await registry.register("device", provider)
    task_id = uuid4()
    turn = conversation.create_conversation_context("chat", task_id=str(task_id))
    request = TaskRequest(content="/device status")
    task = SimpleNamespace(context_history={})
    state = Mock()
    state.get_task.return_value = task
    state.update_context.side_effect = lambda _, values: task.context_history.update(
        values
    )
    orch = SimpleNamespace(
        state_manager=state,
        request_tracer=Mock(),
        intent_manager=SimpleNamespace(
            classify_intent=AsyncMock(side_effect=AssertionError("LLM classification")),
            requires_tool=Mock(),
        ),
        context_builder=SimpleNamespace(
            build_context=AsyncMock(side_effect=AssertionError("unused model context"))
        ),
        streaming_handler=SimpleNamespace(create_stream_callback=lambda _: Mock()),
    )
    await registry.prepare(request.content, turn)
    with conversation.conversation_turn(turn):
        intent, context, required, debug = await dispatch._prepare_intent_and_context(
            orch, task_id, request, request.content, False
        )
        provider.handle.assert_not_awaited()
        assert intent == "MODULE_CONVERSATION"
        assert required
        assert debug == {"source": "template", "provider_id": "device"}
        assert (
            task.context_history["response_template"]["handler"]
            == "conversation_provider"
        )
        assert (
            await dispatch._execute_with_stream_callback(
                orch, task_id, intent, context, request
            )
            == "fresh device status"
        )
    orch.intent_manager.classify_intent.assert_not_awaited()
    orch.context_builder.build_context.assert_not_awaited()
    provider.handle.assert_awaited_once()
    await registry.finish(turn)
    await registry.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [None, {}, "x" * 32769])
async def test_claimed_handler_has_no_generic_fallback(registry, result):
    provider = StatusProvider()
    provider.handle.return_value = result
    await registry.register("device", provider)
    turn = conversation.create_conversation_context("chat")
    await registry.prepare("/device status", turn)
    with pytest.raises(conversation.ConversationProviderError, match="invalid_output"):
        await registry.handle_selected("device", "/device status", turn)
    await registry.finish(turn)
    await registry.close()


@pytest.mark.asyncio
async def test_replaced_provider_cannot_execute_prepared_template(registry):
    await registry.register("device", StatusProvider())
    turn = conversation.create_conversation_context("chat")
    await registry.prepare("/device status", turn)
    replacement = StatusProvider()
    await registry.register("device", replacement)
    with pytest.raises(
        conversation.ConversationProviderError, match="provider_disabled"
    ):
        await registry.handle_selected("device", "/device status", turn)
    replacement.handle.assert_not_awaited()
    await registry.finish(turn)
    await registry.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "forced",
    [
        {"forced_tool": "git"},
        {"forced_provider": "openai"},
        {"forced_intent": "VERSION_CONTROL"},
        {"forced_intent": "COMPLEX_PLANNING"},
    ],
)
async def test_forced_routes_preserve_existing_selection(registry, forced):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    provider = StatusProvider()
    await registry.register("device", provider)
    turn = conversation.create_conversation_context("chat")
    await registry.prepare("/device status", turn)
    classifier = AsyncMock(return_value="GENERAL_CHAT")
    orch = SimpleNamespace(
        intent_manager=SimpleNamespace(
            classify_intent=classifier, last_intent_debug={}
        ),
        request_tracer=None,
    )
    request = TaskRequest(content="/device status", **forced)
    with conversation.conversation_turn(turn):
        intent, _ = await dispatch._classify_intent_and_log(
            orch, uuid4(), request, request.content
        )
    assert intent != "MODULE_CONVERSATION"
    provider.handle.assert_not_awaited()
    await registry.finish(turn)
    await registry.close()


@pytest.mark.asyncio
async def test_provider_without_explicit_matcher_is_not_an_early_template(registry):
    provider = SimpleNamespace(handle=AsyncMock(return_value=None))
    await registry.register("legacy", provider)
    turn = conversation.create_conversation_context("chat")
    await registry.prepare("ordinary chat", turn)
    assert registry.match("ordinary chat", turn) is None
    assert await registry.handle("ordinary chat", turn) is None
    await registry.finish(turn)
    await registry.close()


@pytest.mark.parametrize(
    "content,expected",
    [
        ("status projektu", False),
        ("przeanalizuj status projektu", True),
        ("explain project status", True),
        ("analysiere Projektstatus", True),
    ],
)
@pytest.mark.asyncio
async def test_project_report_analysis_is_explicit(content, expected):
    from venom_core.agents.executive import ExecutiveAgent

    request = TaskRequest(content=content)
    assert (resolve_response_template(request, "STATUS_REPORT") is None) == expected
    agent = ExecutiveAgent(
        Kernel(),
        SimpleNamespace(
            generate_roadmap_report=lambda: "current roadmap",
            get_vision=lambda: None,
            get_next_milestone=lambda: None,
        ),
    )
    agent.process = AsyncMock(return_value="analysis")
    result = await agent.generate_status_report(include_analysis=expected)
    assert "current roadmap" in result
    assert agent.process.await_count == int(expected)


@pytest.mark.parametrize(
    "method,updated",
    [
        ("_refresh_kernel", True),
        ("_refresh_kernel_if_needed", True),
        ("_refresh_kernel_if_needed", False),
    ],
)
def test_classifier_follows_executor_refresh(monkeypatch, method, updated):
    from venom_core.core.orchestrator import orchestrator_core
    from venom_core.core.orchestrator.orchestrator_core import Orchestrator

    old, new = Kernel(), Kernel()
    dispatcher = SimpleNamespace(kernel=new)
    orch = SimpleNamespace(
        intent_manager=SimpleNamespace(kernel=old),
        task_dispatcher=SimpleNamespace(kernel=old),
        kernel_manager=Mock(),
        flow_coordinator=Mock(),
    )
    function = (
        "refresh_kernel" if method == "_refresh_kernel" else "refresh_kernel_if_needed"
    )
    monkeypatch.setattr(
        orchestrator_core, function, lambda *args: dispatcher if updated else None
    )
    getattr(Orchestrator, method)(orch)
    assert orch.intent_manager.kernel is (new if updated else old)
    assert orch.intent_manager.kernel is orch.task_dispatcher.kernel


@pytest.mark.asyncio
async def test_selected_template_executes_only_after_global_policy(
    registry, monkeypatch
):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    provider = StatusProvider()
    await registry.register("device", provider)
    task = SimpleNamespace(context_history={})
    state = Mock()
    state.get_task.return_value = task
    state.update_context.side_effect = lambda _, values: task.context_history.update(
        values
    )
    orch = SimpleNamespace(
        state_manager=state,
        request_tracer=None,
        NON_LEARNING_INTENTS=set(),
        intent_manager=SimpleNamespace(
            classify_intent=AsyncMock(), requires_tool=Mock()
        ),
        context_builder=SimpleNamespace(
            preprocess_request=AsyncMock(), build_context=AsyncMock()
        ),
        result_processor=SimpleNamespace(process_error=AsyncMock()),
        _persist_session_context=Mock(),
        _is_perf_test_prompt=lambda _: False,
        validator=Mock(),
        _broadcast_event=AsyncMock(),
        _append_session_history=Mock(),
    )
    monkeypatch.setattr(
        dispatch, "_initialize_task_execution", AsyncMock(return_value=task)
    )
    policy = AsyncMock(return_value=True)
    monkeypatch.setattr(dispatch, "_handle_policy_block_global_pre_execution", policy)
    await dispatch.run_task(orch, uuid4(), TaskRequest(content="/device status"))
    policy.assert_awaited_once()
    provider.handle.assert_not_awaited()
    orch.intent_manager.classify_intent.assert_not_awaited()
    orch.result_processor.process_error.assert_not_awaited()
    assert not registry._prepared
    await registry.close()


@pytest.mark.asyncio
async def test_changed_template_is_rejected_before_execution(registry):
    provider = StatusProvider()
    await registry.register("device", provider)
    turn = conversation.create_conversation_context("chat")
    await registry.prepare("/device status", turn)
    assert registry.match("/device status", turn) == "device"
    provider.accepts = lambda *_: False
    with pytest.raises(
        conversation.ConversationProviderError, match="template_changed"
    ):
        await registry.handle_selected("device", "/device status", turn)
    provider.handle.assert_not_awaited()
    await registry.finish(turn)
    await registry.close()


@pytest.mark.parametrize("tracing", [True, False])
def test_non_llm_report_metadata_does_not_depend_on_tracing(tracing):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    orch = SimpleNamespace(request_tracer=Mock() if tracing else None)
    updates = dispatch._collect_non_llm_metadata_updates(
        orch,
        uuid4(),
        "STATUS_REPORT",
        {"source": "lexicon"},
        TaskRequest(content="status projektu"),
    )
    assert updates["llm_runtime"]["status"] == "skipped"
    if tracing:
        orch.request_tracer.set_llm_metadata.assert_called_once()


@pytest.mark.asyncio
async def test_direct_mode_same_status_prompt_reaches_llm_without_templates(
    registry, monkeypatch
):
    from venom_core.api.schemas.llm_simple import SimpleChatRequest
    from venom_core.services import execution_template_planner, llm_simple_service

    def forbidden(*args, **kwargs):
        raise AssertionError("Direct entered the template/orchestrator path")

    monkeypatch.setattr(registry, "match", forbidden)
    monkeypatch.setattr(
        execution_template_planner, "resolve_response_template", forbidden
    )
    monkeypatch.setattr(
        llm_simple_service,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(
            provider="ollama",
            service_type="local",
            model_name="fixture",
            endpoint="http://fixture/v1",
            config_hash="fixture",
            runtime_id="fixture",
            host_local=None,
        ),
    )
    monkeypatch.setattr(
        llm_simple_service, "_get_active_adapter_id", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(llm_simple_service, "_get_request_tracer", lambda: None)
    payloads = []

    async def model_stream(**kwargs):
        payloads.append(kwargs["payload"])
        yield "model answer"

    monkeypatch.setattr(llm_simple_service, "_stream_simple_chunks", model_stream)
    response = await llm_simple_service.stream_simple_chat(
        SimpleChatRequest(content="status projektu", stream=True)
    )
    assert [chunk async for chunk in response.body_iterator] == ["model answer"]
    assert payloads[0]["model"] == "fixture"
    assert payloads[0]["messages"][-1]["content"] == "status projektu"


@pytest.mark.asyncio
async def test_complex_keeps_planning_and_full_context_for_known_module_command(
    registry,
):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    provider = StatusProvider()
    await registry.register("device", provider)
    turn = conversation.create_conversation_context("chat")
    await registry.prepare("/device status", turn)
    task = SimpleNamespace(context_history={})
    state = Mock()
    state.get_task.return_value = task
    state.update_context.side_effect = lambda _, values: task.context_history.update(
        values
    )
    orch = SimpleNamespace(
        state_manager=state,
        request_tracer=Mock(),
        intent_manager=SimpleNamespace(
            classify_intent=AsyncMock(side_effect=AssertionError("forced intent lost")),
            requires_tool=Mock(return_value=False),
        ),
        context_builder=SimpleNamespace(
            build_context=AsyncMock(return_value="full planning context")
        ),
    )
    request = TaskRequest(content="/device status", forced_intent="COMPLEX_PLANNING")
    with conversation.conversation_turn(turn):
        intent, context, _, debug = await dispatch._prepare_intent_and_context(
            orch, uuid4(), request, request.content, False
        )
    assert intent == "COMPLEX_PLANNING"
    assert context == "full planning context"
    assert debug["source"] == "forced"
    assert "response_template" not in task.context_history
    orch.context_builder.build_context.assert_awaited_once()
    provider.handle.assert_not_awaited()
    await registry.finish(turn)
    await registry.close()


@pytest.mark.asyncio
async def test_missing_classifier_debug_does_not_create_a_provider_template(registry):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    manager = Mock()
    manager.classify_intent = AsyncMock(return_value="HELP_REQUEST")
    orch = SimpleNamespace(intent_manager=manager, request_tracer=Mock())
    intent, debug = await dispatch._classify_intent_and_log(
        orch, uuid4(), TaskRequest(content="pomoc"), "pomoc"
    )
    assert intent == "HELP_REQUEST"
    assert debug == {}
    assert (
        resolve_response_template(TaskRequest(content="pomoc"), intent).handler
        == "help"
    )


@pytest.mark.parametrize("tracing", [True, False])
@pytest.mark.parametrize("classification_source", ["lexicon", "llm"])
def test_unsupported_retains_skipped_metadata_only_without_llm_classification(
    tracing, classification_source
):
    from venom_core.core.orchestrator import orchestrator_dispatch as dispatch

    orch = SimpleNamespace(
        request_tracer=Mock() if tracing else None,
        NON_LLM_INTENTS={"UNSUPPORTED_TASK"},
    )
    updates = dispatch._collect_non_llm_metadata_updates(
        orch,
        uuid4(),
        "UNSUPPORTED_TASK",
        {"source": classification_source},
        TaskRequest(content="unsupported request"),
    )
    if classification_source == "llm":
        assert updates == {}
    else:
        assert updates["llm_runtime"]["status"] == "skipped"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "classified", "expected"),
    [
        ("Kto dostał przesyłkę i o której godzinie?", "TIME_REQUEST", "GENERAL_CHAT"),
        ("Jaki jest teraz kolor sukienki?", "STATUS_REPORT", "GENERAL_CHAT"),
        ("Z jakiego materiału jest stół?", "KNOWLEDGE_SEARCH", "GENERAL_CHAT"),
        ("Czy podałem cenę płaszcza?", "RESEARCH", "GENERAL_CHAT"),
        (
            "Napisz kod funkcji add(a, b). Potwierdź krótko.",
            "CODE_GENERATION",
            "CODE_GENERATION",
        ),
        (
            "Ewa ma szalik. Powtórz tylko podane fakty.",
            "KNOWLEDGE_SEARCH",
            "GENERAL_CHAT",
        ),
        (
            "Proszę, napisz funkcję add(a, b). Potwierdź krótko.",
            "CODE_GENERATION",
            "CODE_GENERATION",
        ),
        (
            "Kto otrzymał tegoroczną Nagrodę Nobla z fizyki? Podaj najnowsze informacje.",
            "RESEARCH",
            "RESEARCH",
        ),
        ("Jaki kolor ma flaga Kanady?", "KNOWLEDGE_SEARCH", "KNOWLEDGE_SEARCH"),
        ("Podaj aktualną godzinę.", "TIME_REQUEST", "TIME_REQUEST"),
        ("Jaki jest status projektu?", "STATUS_REPORT", "STATUS_REPORT"),
        ("Napisz kod funkcji add(a, b).", "CODE_GENERATION", "CODE_GENERATION"),
    ],
)
async def test_contextual_facts_do_not_invoke_operational_templates(
    text, classified, expected
):
    from venom_core.core.orchestrator.orchestrator_dispatch import _resolve_task_intent

    orch = SimpleNamespace(
        intent_manager=SimpleNamespace(
            classify_intent=AsyncMock(return_value=classified),
            last_intent_debug={"source": "llm"},
        ),
        session_handler=SimpleNamespace(
            conversation_user_statements=lambda _: [
                "Paweł dostał przesyłkę. Sukienka jest niebieska. Stół stoi przy oknie. Płaszcz jest czerwony.",
            ]
        ),
    )
    request = TaskRequest(content=text, session_id="active-chat")
    intent, debug = await _resolve_task_intent(orch, request, text)
    assert intent == expected
    if expected == "GENERAL_CHAT":
        assert debug == {"source": "conversation_facts"}
        orch.intent_manager.classify_intent.assert_not_awaited()
    else:
        orch.intent_manager.classify_intent.assert_awaited_once_with(text)


def test_fact_context_uses_user_statements_and_skips_assistant_claims():
    from venom_core.core.orchestrator.session_handler import SessionHandler

    handler = SessionHandler.__new__(SessionHandler)
    handler.state_manager = Mock()
    handler.state_manager.get_task.return_value = SimpleNamespace(context_history={})
    handler.session_store = Mock()
    handler.session_store.get_summary.return_value = None
    handler.session_store.get_history.return_value = [
        {"role": "user", "content": "Ula ma szary parasol."},
        {"role": "assistant", "content": "Parasol jest z jedwabiu."},
        {"role": "user", "content": "Jednak jest czarny."},
    ]
    content = "Z jakiego materiału jest parasol?"
    context = handler.build_conversation_facts_context(
        TaskRequest(content=content, session_id="check"), uuid4()
    )
    assert "szary parasol" in context
    assert "Jednak jest czarny." in context
    assert "jedwabiu" not in context
    assert context.endswith(content)


def test_fact_context_keeps_older_user_facts_and_explicit_notes_within_budget(
    monkeypatch,
):
    from venom_core.core.orchestrator import session_handler

    instance = session_handler.SessionHandler.__new__(session_handler.SessionHandler)
    instance.state_manager = Mock()
    instance.state_manager.get_task.return_value = SimpleNamespace(context_history={})
    instance._testing_mode = False
    instance.session_store = Mock()
    history = [
        {"role": "user", "content": "Torba Uli jest turkusowa."},
        {"role": "user", "content": "Opis spaceru: " + "las " * 2500},
        *[{"role": "user", "content": "X" * 100} for _ in range(25)],
        {"role": "assistant", "content": "Torba Uli jest czerwona."},
    ]
    instance.session_store.get_history.side_effect = lambda _, limit: history[-limit:]
    monkeypatch.setattr(session_handler.SETTINGS, "CHAT_NOTES_ENABLED", True)
    instance._retrieve_relevant_memory = Mock(
        return_value=("Ula ma też czarną walizkę. " + "Dłuższa notatka " * 100, [])
    )
    request = TaskRequest(
        content="Jaki kolor ma torba Uli?", session_id="check", use_notes=True
    )
    context = instance.build_conversation_facts_context(request, uuid4(), limit=650)
    assert "turkusowa" in context
    assert "czarną walizkę" in context
    assert "Opis spaceru" not in context
    assert "czerwona" not in context
    assert context.endswith(request.content)
    assert len(context) <= 650


def test_fact_context_respects_small_runtime_budget():
    from venom_core.core.orchestrator.session_handler import SessionHandler

    instance = SessionHandler.__new__(SessionHandler)
    instance.state_manager = Mock()
    instance.state_manager.get_task.return_value = SimpleNamespace(context_history={})
    instance.session_store = Mock()
    instance.session_store.get_history.return_value = [
        {"role": "user", "content": "Torba " * 800}
    ]
    request = TaskRequest(content="Jaki kolor ma torba?", session_id="small")
    context = instance.build_conversation_facts_context(request, uuid4(), limit=1_536)
    assert len(context) <= 1_536
    assert context.endswith(request.content)
