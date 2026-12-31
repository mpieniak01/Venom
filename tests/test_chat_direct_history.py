"""Direct uses the host history: no provider calls, extra store, or billing bypass."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import asynccontextmanager
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from tests import test_openrouter_runtime as openrouter_fixtures
from venom_core.api.dependencies import (
    get_session_store,
    get_state_manager,
    get_vector_store,
)
from venom_core.api.routes import llm_simple, memory, tasks
from venom_core.api.schemas.llm_simple import SimpleChatRequest
from venom_core.core.tracer import RequestTrace, TraceStatus, TraceStep
from venom_core.services import (
    chat_material_payload,
    llm_simple_service,
    openrouter_chat,
    openrouter_runtime,
)
from venom_core.services.chat_history import persist_direct_response
from venom_core.services.chat_materials import MaterialStore
from venom_core.services.chat_policy import direct_text, voice_facts
from venom_core.services.session_store import SessionStore

configured = openrouter_fixtures.configured


def application(store):
    app = FastAPI()
    app.include_router(llm_simple.router)
    app.include_router(memory.router)
    app.dependency_overrides[get_session_store] = lambda: store
    return app


def event(kind, value):
    return "event: " + kind + "\ndata: " + json.dumps(value) + "\n\n"


async def consume(response):
    return "".join([chunk async for chunk in response.body_iterator])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "receipt", "blocked"),
    [
        ("Potwierdziłem, że hasło nie istnieje.", None, True),
        ("Odczytano stronę w Wikipedii.", {"scope": "unavailable"}, True),
        ("Nie udało się odczytać polskiej Wikipedii.", {"scope": "unavailable"}, False),
        (
            "Według Wikipedii jest to przyrząd pomiarowy [1].",
            {
                "scope": "wiki",
                "excerpt": "[1] Mikrometr | https://pl.wikipedia.org/wiki/Mikrometr | Przyrząd.",
            },
            False,
        ),
        ("Kosz ma uchwyt, a pokrywa jest ruchoma.", None, False),
    ],
)
async def test_studio_source_claims_checked_before_stream_and_history(
    tmp_path, answer, receipt, blocked
):
    store = SessionStore(str(tmp_path / "session.json"))
    request = SimpleChatRequest(
        content="Podaj wynik.", session_id="studio", studio_normal=True
    )
    split = len(answer) // 3
    wire = (
        event("start", {})
        + event("content", {"text": answer[:split]})
        + event("content", {"text": answer[split:]})
        + event("done", {"usage": {"completion_tokens": 23}})
    ).encode()

    async def upstream():
        for offset in range(0, len(wire), 7):
            yield wire[offset : offset + 7]

    response = persist_direct_response(
        StreamingResponse(upstream()), request, store, public_source_evidence=receipt
    )
    visible = await consume(response)
    persisted = store.get_history("studio")[-1]
    chunks = [
        json.loads(packet.split("data: ", 1)[1])["text"]
        for packet in visible.split("\n\n")
        if packet.startswith("event: content")
    ]
    text = "".join(chunks)
    assert ("Nie mogę potwierdzić odczytu" in text) == blocked
    if blocked:
        assert answer not in text
    else:
        assert text == answer
    assert text == persisted["content"]
    assert persisted.get("public_source_evidence") == receipt
    assert persisted["status"] == "COMPLETED"
    assert '"completion_tokens": 23' in visible


@pytest.mark.asyncio
async def test_studio_source_guard_keeps_ordinary_text_streaming_without_session():
    async def upstream():
        yield event("content", {"text": "Odłóż klucze "})
        yield event("content", {"text": "na "})
        yield event("content", {"text": "stole "})
        yield event("done", {})

    request = SimpleChatRequest(content="Gdzie?", studio_normal=True)
    response = persist_direct_response(StreamingResponse(upstream()), request, None)
    packets = [packet async for packet in response.body_iterator]
    assert packets[:2] == [
        event("content", {"text": "Odłóż klucze "}),
        event("content", {"text": "na stole "}),
    ]
    assert packets[2] == event("done", {})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "answer", "fallback"),
    [
        (
            "Co mówi przekazany tekst?",
            "Na **podstawie** źródła.",
            "Nie mogę potwierdzić odczytu tego źródła.",
        ),
        (
            "Could you summarize the article?",
            "**I have checked** the article.",
            "I can't verify that this source was read.",
        ),
    ],
)
async def test_studio_source_guard_localizes_split_markdown_claim(
    tmp_path, question, answer, fallback
):
    async def upstream():
        yield event("start", {})
        for character in answer:
            yield event("content", {"text": character})
        yield event("done", {})

    store = SessionStore(str(tmp_path / "session.json"))
    request = SimpleChatRequest(
        content=question, session_id="studio", studio_normal=True
    )
    response = persist_direct_response(StreamingResponse(upstream()), request, store)
    wire = await consume(response)
    assert wire == event("start", {}) + event("content", {"text": fallback}) + event(
        "done", {}
    )
    assert store.get_history("studio")[-1]["content"] == fallback


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected_chunks"),
    [
        ("Wynik to 42", ["Wynik to ", "42"]),
        ("Odczytałem artykuł", ["Nie mogę potwierdzić odczytu tego źródła."]),
    ],
)
async def test_studio_source_guard_flushes_checked_text_before_error(
    tmp_path, answer, expected_chunks
):
    failure = event("error", {"code": "llm_connection_error"})

    async def upstream():
        yield event("start", {})
        yield event("content", {"text": answer})
        yield failure

    store = SessionStore(str(tmp_path / "session.json"))
    request = SimpleChatRequest(
        content="Podaj wynik.", session_id="studio", studio_normal=True
    )
    response = persist_direct_response(StreamingResponse(upstream()), request, store)
    packets = [packet async for packet in response.body_iterator]
    assert packets == [
        event("start", {}),
        *(event("content", {"text": text}) for text in expected_chunks),
        failure,
    ]
    persisted = store.get_history("studio")[-1]
    assert persisted["content"] == "".join(expected_chunks)
    assert persisted["status"] == "FAILED"


def test_clear_waits_for_direct_index_and_rejects_late_replay(
    fake_vector_store, monkeypatch, tmp_path
):
    """Exercise both orders through HTTP with a delayed vector upsert."""
    session_id = "direct-clear"
    request_id = "direct-turn"
    store = SessionStore(str(tmp_path / "session.json"))
    store.append_turn_once(
        session_id,
        request_id,
        [
            {
                "role": "assistant",
                "mode": "direct",
                "status": "COMPLETED",
                "request_id": request_id,
                "content": "Direct index sentinel",
            }
        ],
    )
    app = application(store)
    app.dependency_overrides[get_vector_store] = lambda: fake_vector_store
    app.dependency_overrides[get_state_manager] = lambda: None
    monkeypatch.setattr(memory, "ensure_data_mutation_allowed", lambda _: None)
    client = TestClient(app)
    original_upsert = fake_vector_store.upsert
    started = Event()
    finish = Event()

    def delayed_upsert(*args, **kwargs):
        started.set()
        assert finish.wait(timeout=5)
        return original_upsert(*args, **kwargs)

    monkeypatch.setattr(fake_vector_store, "upsert", delayed_upsert)
    payload = {
        "text": "Direct index sentinel",
        "session_id": session_id,
        "scope": "session",
        "direct_request_id": request_id,
    }
    ingest_path = "/api/v1/memory/ingest"
    clear_path = f"/api/v1/memory/session/{session_id}"
    for invalid in (
        {"scope": "global"},
        {"collection": "other"},
        {"session_id": None},
    ):
        assert client.post(ingest_path, json={**payload, **invalid}).status_code == 400
    assert (
        client.post(
            ingest_path, json={**payload, "session_id": "another-session"}
        ).status_code
        == 409
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        indexing = executor.submit(client.post, ingest_path, json=payload)
        try:
            assert started.wait(timeout=3)
            clearing = executor.submit(client.delete, clear_path)
            with pytest.raises(TimeoutError):
                clearing.result(timeout=0.2)
        finally:
            finish.set()
        assert indexing.result(timeout=3).status_code == 201
        cleared = clearing.result(timeout=3)
        assert cleared.status_code == 200
        assert cleared.json()["deleted_vectors"] >= 1
    assert client.get(clear_path).json()["history"] == []
    assert client.post(ingest_path, json=payload).status_code == 409
    search = client.post("/api/v1/memory/search", json={"query": payload["text"]})
    assert all(result["text"] != payload["text"] for result in search.json()["results"])


def test_native_direct_full_wire_reloads_from_same_host_session_store(
    monkeypatch, tmp_path
):
    store = SessionStore(str(tmp_path / "history.json"))
    materials = MaterialStore(tmp_path / "materials")
    material = materials.save(
        "one", "context.txt", "text/plain", b"PRIVATE DOCUMENT ONLY IN PROMPT"
    )
    monkeypatch.setattr(chat_material_payload, "MaterialStore", lambda: materials)
    runtime = SimpleNamespace(
        provider="ollama",
        model_name="selected",
        endpoint="http://127.0.0.1:11434/v1",
        service_type="local",
        config_hash="cfg",
        runtime_id="runtime",
        host_local=True,
    )
    monkeypatch.setattr(llm_simple_service, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(
        llm_simple_service, "_get_active_adapter_id", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    monkeypatch.setattr(
        llm_simple_service,
        "get_metrics_collector",
        lambda: SimpleNamespace(
            record_provider_request=lambda **kw: None,
            record_runtime_sample=lambda **kw: None,
        ),
    )
    captured = []

    class Response:
        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            yield "data: " + json.dumps(
                {"choices": [{"delta": {"content": "Durable answer"}}]}
            )
            yield "data: [DONE]"

    @asynccontextmanager
    async def transport(**kwargs):
        captured.append(kwargs)
        yield Response()

    monkeypatch.setattr(
        llm_simple_service.llm_simple_transport, "open_stream_response", transport
    )
    with TestClient(application(store)) as client:
        response = client.post(
            "/api/v1/llm/simple/stream",
            json={
                "content": "Original question",
                "session_id": "one",
                "model": "selected",
                "material_ids": [material.id],
            },
        )
        assert response.status_code == 200
        assert "event: done" in response.text
        identity = response.headers["x-request-id"]
        UUID(identity)
        loaded = client.get("/api/v1/memory/session/one").json()
        assert [entry["content"] for entry in loaded["history"]] == [
            "Original question",
            "Durable answer",
        ]
        assert all(entry["request_id"] == identity for entry in loaded["history"])
        assert all(entry["timestamp"] for entry in loaded["history"])
        assert loaded["history"][0]["material_ids"] == [material.id]
        assert all(entry["status"] == "COMPLETED" for entry in loaded["history"])
        assert client.get("/api/v1/memory/session/other").json()["history"] == []
    assert (
        "PRIVATE DOCUMENT ONLY IN PROMPT"
        in captured[0]["payload"]["messages"][-1]["content"]
    )
    raw = (tmp_path / "history.json").read_text()
    assert "PRIVATE DOCUMENT ONLY IN PROMPT" not in raw
    assert "data:image" not in raw
    assert (
        SessionStore(str(tmp_path / "history.json")).get_history("one")
        == loaded["history"]
    )


@pytest.mark.asyncio
async def test_turn_is_durable_before_done_and_replayed_identity_is_idempotent(
    tmp_path,
):
    store = SessionStore(str(tmp_path / "history.json"))
    identity = str(uuid4())

    async def source():
        yield event("start", {})
        yield event("content", {"text": "answer"})
        yield event("done", {})

    value = SimpleChatRequest(
        content="question", session_id="one", material_ids=[str(uuid4())]
    )
    response = persist_direct_response(
        StreamingResponse(source(), headers={"X-Request-Id": identity}), value, store
    )
    assert response.headers["x-request-id"] == identity
    await anext(response.body_iterator)
    await anext(response.body_iterator)
    assert store.get_history("one") == []
    done = await anext(response.body_iterator)
    assert "event: done" in done
    assert len(SessionStore(str(tmp_path / "history.json")).get_history("one")) == 2
    await response.body_iterator.aclose()
    replay = persist_direct_response(
        StreamingResponse(source(), headers={"X-Request-Id": identity}), value, store
    )
    await consume(replay)
    assert len(store.get_history("one")) == 2


@pytest.mark.asyncio
async def test_partial_close_persists_cancelled_and_keeps_unknown_cost_pending(
    tmp_path,
):
    store = SessionStore(str(tmp_path / "history.json"))
    closed = []

    async def source():
        try:
            yield event(
                "cost",
                {"state": "pending", "reported_usd": None, "reserved_usd": "0.01"},
            )
            yield event("start", {})
            yield event("content", {"text": "partial answer"})
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    response = persist_direct_response(
        StreamingResponse(source()),
        SimpleChatRequest(content="question", session_id="one"),
        store,
    )
    UUID(response.headers["x-request-id"])
    for _ in range(3):
        await anext(response.body_iterator)
    await response.body_iterator.aclose()
    history = SessionStore(str(tmp_path / "history.json")).get_history("one")
    assert history[-1]["content"] == "partial answer"
    assert history[-1]["status"] == "CANCELLED"
    assert history[-1]["cost"] == {
        "state": "pending",
        "reported_usd": None,
        "reserved_usd": "0.01",
    }
    assert closed == [True]


@pytest.mark.asyncio
async def test_persistence_failure_preserves_old_file_memory_and_never_emits_done(
    monkeypatch, tmp_path
):
    import venom_core.services.session_store as session_module

    store = SessionStore(str(tmp_path / "history.json"))
    store.append_message("one", {"role": "user", "content": "existing"})
    before = (tmp_path / "history.json").read_bytes()
    closed = []

    async def source():
        try:
            yield event("start", {"cost": {"state": "pending", "reported_usd": None}})
            yield event("content", {"text": "new answer"})
            yield event("done", {"cost": {"state": "pending", "reported_usd": None}})
        finally:
            closed.append(True)

    def full_disk(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(session_module.os, "replace", full_disk)
    response = persist_direct_response(
        StreamingResponse(source()),
        SimpleChatRequest(content="new question", session_id="one"),
        store,
    )
    wire = await consume(response)
    assert "chat_history_persistence_failed" in wire
    assert "event: done" not in wire
    assert '"reported_usd": null' in wire
    assert store.get_history("one") == [{"role": "user", "content": "existing"}]
    assert (tmp_path / "history.json").read_bytes() == before
    assert list(tmp_path.glob(".session-turn-*")) == []
    assert closed == [True]


@pytest.mark.asyncio
async def test_denial_before_start_is_not_a_completed_or_failed_generation(tmp_path):
    store = SessionStore(str(tmp_path / "history.json"))

    async def source():
        yield event(
            "error",
            {
                "code": "openrouter_budget_exceeded",
                "cost": {"state": "settled", "reported_usd": "0"},
            },
        )

    response = persist_direct_response(
        StreamingResponse(source()),
        SimpleChatRequest(content="question", session_id="one"),
        store,
    )
    assert "openrouter_budget_exceeded" in await consume(response)
    assert store.get_history("one") == []


@pytest.mark.parametrize("settled", [False, True])
def test_openrouter_history_retains_original_reservation_and_actual_cost(
    configured, monkeypatch, tmp_path, settled
):
    core, ledger, _ = configured
    core.SSEDecoder = lambda: openrouter_fixtures.Decoder(
        "settled" if settled else "pending"
    )
    calls = []

    def endpoint(request):
        calls.append(request)
        return httpx.Response(200, content=b"fixture")

    monkeypatch.setattr(
        openrouter_chat,
        "client_factory",
        lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(endpoint), **kw),
    )
    store = SessionStore(str(tmp_path / "history.json"))
    value = openrouter_fixtures.authorized_request()
    with TestClient(application(store)) as client:
        response = client.post("/api/v1/llm/simple/stream", json=value.model_dump())
        assert response.status_code == 200
        assert "event: done" in response.text
        history = client.get("/api/v1/memory/session/session").json()["history"]
    assert len(calls) == 1
    ledger.reserve.assert_called_once()
    identity = response.headers["x-request-id"]
    UUID(identity)
    assert len(history) == 2
    assert history[-1]["request_id"] == identity
    assert history[-1]["status"] == "COMPLETED"
    assert history[-1]["cost"]["reported_usd"] == ("0.0001" if settled else None)
    assert history[-1]["cost"]["state"] == ("settled" if settled else "pending")
    ledger.settle.assert_called_once_with(
        ledger.reserve.call_args.args[0], Decimal("0.0001") if settled else None
    )
    assert "test-secret" not in (tmp_path / "history.json").read_text()


@pytest.mark.asyncio
async def test_legacy_direct_function_without_dependency_keeps_existing_contract(
    monkeypatch,
):
    response = StreamingResponse(iter([event("done", {})]))
    monkeypatch.setattr(
        llm_simple, "stream_simple_chat_service", AsyncMock(return_value=response)
    )
    result = await llm_simple.stream_simple_chat(
        SimpleChatRequest(content="legacy", session_id="one")
    )
    assert result is response


@pytest.mark.asyncio
async def test_stop_drains_existing_disk_worker_and_keeps_authoritative_completion(
    monkeypatch, tmp_path
):
    import threading

    store = SessionStore(str(tmp_path / "history.json"))
    entered, release = threading.Event(), threading.Event()
    original = store._save_atomic

    def blocked_save():
        entered.set()
        assert release.wait(2)
        original()

    monkeypatch.setattr(store, "_save_atomic", blocked_save)

    async def source():
        yield event("start", {})
        yield event("content", {"text": "finished output"})
        yield event("done", {})

    response = persist_direct_response(
        StreamingResponse(source()),
        SimpleChatRequest(content="question", session_id="one"),
        store,
    )
    await anext(response.body_iterator)
    await anext(response.body_iterator)
    completing = asyncio.create_task(anext(response.body_iterator))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        completing.cancel()
        await asyncio.sleep(0)
        # The event loop still runs while fsync is blocked, but Stop cannot
        # abandon that worker or rewrite confirmed completion as cancellation.
        assert not completing.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await completing
    finally:
        release.set()
    history = SessionStore(str(tmp_path / "history.json")).get_history("one")
    assert history[-1]["status"] == "COMPLETED"
    assert history[-1]["content"] == "finished output"


@pytest.mark.asyncio
async def test_native_history_counts_system_and_current_prompt_in_runtime_limit(
    monkeypatch,
):
    from fastapi import HTTPException

    monkeypatch.setattr(
        llm_simple_service, "_get_simple_context_char_limit", lambda _runtime: 100
    )
    request = SimpleChatRequest(
        content="q" * 20, history=[{"role": "assistant", "content": "h" * 50}]
    )
    messages = [
        {"role": "system", "content": "s" * 10},
        {"role": "user", "content": request.content},
    ]
    runtime = SimpleNamespace(provider="vllm")
    with pytest.raises(HTTPException) as error:
        await llm_simple_service._include_simple_request_context(
            request, runtime, "model", "s" * 10, messages
        )
    assert error.value.status_code == 413
    assert error.value.detail == {"reason_code": "material_context_limit"}
    schema = application(None).openapi()
    assert "413" in schema["paths"]["/api/v1/llm/simple/stream"]["post"]["responses"]


@pytest.mark.asyncio
async def test_native_history_fits_exact_runtime_limit_and_keeps_global_history_ceiling(
    monkeypatch,
):
    from fastapi import HTTPException

    monkeypatch.setattr(
        llm_simple_service, "_get_simple_context_char_limit", lambda _runtime: 112
    )
    request = SimpleChatRequest(
        content="q" * 20, history=[{"role": "assistant", "content": "h" * 50}]
    )
    messages = [
        {"role": "system", "content": "s" * 10},
        {"role": "user", "content": request.content},
    ]
    actual = await llm_simple_service._include_simple_request_context(
        request, SimpleNamespace(provider="vllm"), "model", "s" * 10, messages
    )
    assert actual == [
        messages[0],
        {"role": "assistant", "content": "h" * 50},
        messages[1],
    ]
    monkeypatch.setattr(
        llm_simple_service, "_get_simple_context_char_limit", lambda _runtime: None
    )
    oversized = SimpleChatRequest(
        content="q",
        history=[
            {"role": "user", "content": "h" * 26000},
            {"role": "assistant", "content": "h" * 26000},
        ],
    )
    runtime = SimpleNamespace(provider="ollama")
    with pytest.raises(HTTPException) as error:
        await llm_simple_service._include_simple_request_context(
            oversized,
            runtime,
            "model",
            "",
            [{"role": "user", "content": "q"}],
        )
    assert error.value.status_code == 400
    assert error.value.detail == "vast_chat_history_limit"


def test_history_identifies_old_processing_direct_traces_for_full():
    direct = RequestTrace(
        request_id=uuid4(),
        status=TraceStatus.PROCESSING,
        prompt="stopped Direct",
        steps=[TraceStep(component="SimpleMode", action="request")],
    )
    normal = RequestTrace(
        request_id=uuid4(), status=TraceStatus.PROCESSING, prompt="queued task"
    )
    tracer = SimpleNamespace(get_all_traces=lambda **kwargs: [direct, normal])
    summary = tasks.get_request_history(tracer)
    assert [(row.request_id, row.mode) for row in summary] == [
        (direct.request_id, "direct"),
        (normal.request_id, None),
    ]


def test_studio_history_ignores_a_persisted_reply_over_the_message_limit(tmp_path):
    from venom_core.api.schemas.llm_simple import MAX_CHAT_MESSAGE_CHARS
    from venom_core.services.chat_policy.history import recent_turns

    store = SessionStore(str(tmp_path / "session.json"))
    for request_id, question, reply in (
        ("older", "Earlier question", "Earlier reply"),
        ("oversize", "Latest question", "x" * (MAX_CHAT_MESSAGE_CHARS + 1)),
    ):
        for role, content in (("user", question), ("assistant", reply)):
            store.append_message(
                "own",
                {
                    "request_id": request_id,
                    "role": role,
                    "content": content,
                },
            )

    turns = recent_turns(store, "own", budget=MAX_CHAT_MESSAGE_CHARS * 2)

    assert [turn.content for turn in turns] == ["Earlier question", "Earlier reply"]


@pytest.mark.asyncio
async def test_studio_normal_respects_the_total_history_limit_with_large_context(
    tmp_path, monkeypatch
):
    from venom_core.services import studio_normal_chat

    monkeypatch.setattr(studio_normal_chat.SETTINGS, "OLLAMA_CONTEXT_LENGTH", 32768)
    store = SessionStore(str(tmp_path / "session.json"))
    for request_id in ("older", "latest"):
        store.append_message(
            "own", {"request_id": request_id, "role": "user", "content": request_id}
        )
        store.append_message(
            "own",
            {"request_id": request_id, "role": "assistant", "content": "x" * 26000},
        )
    get_vectors = AsyncMock()

    prepared, _ = await studio_normal_chat.prepare_studio_normal(
        SimpleChatRequest(content="Continue", session_id="own", studio_normal=True),
        store,
        get_vectors,
    )

    assert [item.role for item in prepared.history] == ["user", "assistant"]
    assert prepared.history[0].content == "latest"
    get_vectors.assert_not_awaited()


def test_studio_normal_stream_uses_host_history_and_loads_rag_only_for_notes(
    tmp_path, monkeypatch
):
    from venom_core.config import DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT

    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT,
    )
    store = SessionStore(str(tmp_path / "studio-normal.json"))
    store.append_turn_once(
        "own",
        "previous",
        [
            {"request_id": "previous", "role": "user", "content": "stable user fact"},
            {"request_id": "previous", "role": "assistant", "content": "confirmed"},
        ],
    )
    store.append_turn_once(
        "own",
        "stopped",
        [
            {"request_id": "stopped", "role": "user", "content": "discarded prompt"},
            {
                "request_id": "stopped",
                "role": "assistant",
                "content": "partial",
                "status": "CANCELLED",
            },
        ],
    )
    app = application(store)
    captured = []

    async def simple_stream(request, *, system_context=""):
        captured.append((request, system_context))
        return StreamingResponse(
            consume_events(), headers={"X-Request-Id": str(uuid4())}
        )

    async def consume_events():
        yield event("content", {"text": "reply"})
        yield event("done", {})

    monkeypatch.setattr(llm_simple, "stream_simple_chat_service", simple_stream)
    client = TestClient(app)
    payload = {
        "studio_normal": True,
        "session_id": "own",
        "history": [{"role": "user", "content": "forged client history"}],
    }
    url = "/api/v1/llm/simple/stream"
    assert client.post(url, json={**payload, "content": "hello"}).status_code == 400

    vector_store = SimpleNamespace(
        search=lambda *args, **kwargs: [
            {"text": "Jasny Brzeg: 07:41", "metadata": {"session_id": "own"}},
            {"text": "Jasny Brzeg: 08:50", "metadata": {"session_id": "foreign"}},
            {"text": "Ciemny Brzeg: 09:10", "metadata": {"session_id": "own"}},
        ]
    )
    get_vectors = AsyncMock(return_value=vector_store)
    app.state.studio_runtime = SimpleNamespace(get_vector_store=get_vectors)
    assert (
        client.post(
            url, json={**payload, "content": "Napisz krótką notatkę."}
        ).status_code
        == 200
    )
    get_vectors.assert_not_awaited()
    plain, context = captured[-1]
    assert [x.content for x in plain.history] == ["stable user fact", "confirmed"]
    assert "Prefer the latest user correction" in context
    assert "language of the current question" in context
    assert "[NOTES]" not in context
    assert plain.think is False

    prompt = "Według notatki projektu Jasny Brzeg, o której godzinie jest odbiór?"
    assert client.post(url, json={**payload, "content": prompt}).status_code == 200
    get_vectors.assert_not_awaited()
    assert "[NOTES]" not in captured[-1][1]

    response = client.post(url, json={**payload, "content": prompt, "use_notes": True})
    assert response.status_code == 200
    get_vectors.assert_awaited_once()
    context = captured[-1][1]
    assert "07:41" in context
    assert "08:50" not in context
    assert "09:10" not in context
    user, assistant = store.get_history("own")[-2:]
    assert user["content"] == prompt
    assert user["mode"] == "studio_normal"
    assert assistant["content"] == "reply"
    assert assistant["status"] == "COMPLETED"

    miss = "Z notatki projektu Srebrny Las podaj termin."
    assert (
        client.post(
            url, json={**payload, "content": miss, "use_notes": True}
        ).status_code
        == 200
    )
    assert "no matching source" in captured[-1][1]
    assert "07:41" not in captured[-1][1]
    english = "According to the notes for Jasny Brzeg, what is the pickup time?"
    assert (
        client.post(
            url, json={**payload, "content": english, "use_notes": True}
        ).status_code
        == 200
    )
    context = captured[-1][1]
    assert "07:41" in context
    assert "08:50" not in context
    assert "[/NOTES]\nWrite the answer in English" in context
    assert (
        client.post(
            url, json={**payload, "content": "hello", "material_ids": ["x"]}
        ).status_code
        == 400
    )
    assert client.post(url, json={**payload, "content": "x" * 50000}).status_code == 413


def test_studio_normal_keeps_older_complete_turns_within_the_context_budget(tmp_path):
    from venom_core.services.chat_policy.history import recent_turns

    store = SessionStore(str(tmp_path / "studio-long-history.json"))
    for index in range(15):
        rid = str(index)
        prompt = "x" * 6000 if index == 0 else f"question {index}"
        store.append_turn_once(
            "own",
            rid,
            [
                {"request_id": rid, "role": "user", "content": prompt},
                {"request_id": rid, "role": "assistant", "content": f"answer {index}"},
            ],
        )

    history = recent_turns(store, "own", 4096)
    assert [(message.role, message.content) for message in history] == [
        turn
        for index in range(1, 15)
        for turn in (("user", f"question {index}"), ("assistant", f"answer {index}"))
    ]
    assert recent_turns(store, "foreign", 4096) == []

    evidence = recent_turns(store, "own", 110, user_facts_only=True)
    assert [(turn.role, turn.content) for turn in evidence] == [
        ("user", "question 13"),
        ("user", "question 14"),
    ]
    assert recent_turns(store, "foreign", 110, user_facts_only=True) == []


def test_note_lookup_embeds_only_when_exact_matches_need_ranking(tmp_path):
    from venom_core.memory.vector_store import VectorStore

    embedding = Mock()
    embedding.get_embedding.return_value = [1.0, 0.0, 0.0]
    store = VectorStore(db_path=str(tmp_path), embedding_service=embedding)
    store._db = Mock()
    store._db.table_names.return_value = ["default"]
    table = store._db.open_table.return_value
    exact = Mock()
    ranked = Mock()
    row = {"id": "note-id", "text": "Jasny Brzeg", "metadata": '{"session_id": "own"}'}
    exact.where.return_value.select.return_value.limit.return_value.to_list.side_effect = [
        [],
        [row],
        [row, row],
    ]
    ranked.where.return_value.limit.return_value.to_list.return_value = [row]
    table.search.side_effect = [exact, exact, exact, ranked]
    options = {
        "session_scope": True,
        "session_id": "own",
        "text_pattern": "Jasny Brzeg",
    }

    assert store.search("Jasny Brzeg", **options) == []
    assert store.search("Jasny Brzeg", **options)[0]["id"] == "note-id"
    embedding.get_embedding.assert_not_called()

    assert store.search("Jasny Brzeg", **options)[0]["id"] == "note-id"
    embedding.get_embedding.assert_called_once_with("Jasny Brzeg")
    exact_where = exact.where.call_args.args[0]
    assert r"\"session_id\": \"own\"" in exact_where
    assert "regexp_like(text, 'Jasny Brzeg')" in exact_where
    ranked.where.assert_called_once_with(exact_where, prefilter=True)


def test_explicit_note_uses_scoped_exact_lookup_before_embedding(tmp_path):
    pytest.importorskip("lancedb")

    from venom_core.memory.chat_retrieval import retrieve_chat_memory
    from venom_core.memory.vector_store import VectorStore

    embedding = Mock(embedding_dimension=3)
    embedding.get_embeddings_batch.side_effect = lambda texts: [
        [1.0, 0.0, 0.0] for _ in texts
    ]
    embedding.get_embedding.return_value = [1.0, 0.0, 0.0]
    store = VectorStore(db_path=str(tmp_path), embedding_service=embedding)
    store.upsert("Jasny Brzeg: własny kod", {"session_id": "own"})
    store.upsert("Jasny Brzeg: cudzy kod", {"session_id": "foreign"})
    query = "Według notatki projektu Jasny Brzeg, jaki jest kod?"
    notes, _ = retrieve_chat_memory(store, query, "own")
    assert "własny kod" in notes
    assert "cudzy" not in notes
    assert retrieve_chat_memory(store, query, "new-session") == ("", [])
    embedding.get_embedding.assert_not_called()

    store.upsert("Jasny Brzeg: drugi kod", {})
    notes, _ = retrieve_chat_memory(store, query, "own")
    assert "własny kod" in notes
    assert "drugi kod" in notes
    assert "cudzy" not in notes
    embedding.get_embedding.assert_called_once_with("Jasny Brzeg")


def test_chat_note_indexes_completed_answer_once_and_respects_session(
    tmp_path, monkeypatch
):
    from venom_core.api.transport_access import require_operator_request

    store = SessionStore(str(tmp_path / "notes.json"))
    answer_id, stopped_id, missing_id, private_id = (str(uuid4()) for _ in range(4))
    for request_id, role, content, status in (
        (answer_id, "user", "Do not save the prompt", "COMPLETED"),
        (answer_id, "assistant", "only the selected answer", "COMPLETED"),
        (stopped_id, "assistant", "partial", "CANCELLED"),
    ):
        store.append_message(
            "own",
            {
                "request_id": request_id,
                "role": role,
                "content": content,
                "status": status,
            },
        )
    store.append_message(
        "own",
        {
            "request_id": private_id,
            "role": "assistant",
            "content": "private",
            "status": "COMPLETED",
            "mode": "direct",
            "response_source": "conversation_provider",
        },
    )
    app = application(store)
    vectors = Mock()
    vectors.list_entries.side_effect = [[], [{"id": "saved"}]]
    vectors.upsert.return_value = {"message": "saved", "chunks_count": 1}
    vector_dependency = Mock(return_value=vectors)
    app.dependency_overrides[get_vector_store] = lambda: vector_dependency()
    app.dependency_overrides[require_operator_request] = lambda: None
    client = TestClient(app)
    path = "/api/v1/memory/notes"
    payload = {"request_id": answer_id, "session_id": "own"}

    monkeypatch.setattr(memory.SETTINGS, "CHAT_NOTES_ENABLED", False)
    assert client.post(path, json=payload).status_code == 403
    vector_dependency.assert_not_called()
    monkeypatch.setattr(memory.SETTINGS, "CHAT_NOTES_ENABLED", True)

    for denied in (
        {**payload, "session_id": "other"},
        {**payload, "request_id": stopped_id},
        {**payload, "request_id": missing_id},
        {**payload, "request_id": private_id},
    ):
        assert client.post(path, json=denied).status_code == 409
    assert (
        client.post(
            "/api/v1/memory/ingest",
            json={
                "text": "private",
                "category": "assistant",
                "session_id": "own",
                "scope": "session",
                "direct_request_id": private_id,
            },
        ).status_code
        == 409
    )
    vectors.upsert.assert_not_called()
    assert client.post(path, json=payload).status_code == 201
    assert client.post(path, json=payload).json()["message"] == "already_saved"
    vectors.upsert.assert_called_once()
    assert vectors.upsert.call_args.kwargs["text"] == "only the selected answer"
    metadata = vectors.upsert.call_args.kwargs["metadata"]
    assert metadata["session_id"] == "own"
    assert metadata["provenance_request_id"] == answer_id
    assert metadata["provenance_source"] == "chat_note"


@pytest.mark.parametrize(
    "transcript, expected",
    [
        (
            "Czy odbiór był potwierdzony? Tak, Lena go potwierdziła, tylko data potwierdzenia gdzieś przepadła.",
            "Lena potwierdziła odbiór. Data potwierdzenia jest nieznana.",
        ),
        (
            "Datę wysłania znam, to 23 maja. Daty odebrania nie zapisano. Jaką datę mam podać jako odbiór?",
            "Data odbioru nie została podana. Wskazana data (23 maja) dotyczy wysłania. Jaka jest data odbioru?",
        ),
        (
            "W notatce mam 42, ale nie wiem, czy milimetr, czy centymetry, podasz wymiar?",
            "W jakiej jednostce mam podać tę wartość?",
        ),
        (
            "Odbiorcą jest chyba Era Konarska albo Ewa Komarska, nie pamiętam kogo mam wpisać.",
            "Jak brzmi poprawne imię i nazwisko tej osoby?",
        ),
        (
            "Potwierdzenia odbioru nie odnotowano. Czy potwierdzono odbiór?",
            "Brak potwierdzenia odbioru.",
        ),
        (
            "Kamil jeszcze nie odebrał przesyłki. Czy ją odebrał?",
            "Nie odebrano.",
        ),
        (
            "Wysłała notatkę, ale Kamil jej nie odebrał. Czy ją odebrał?",
            "Wysłanie nastąpiło, ale nie odebrano.",
        ),
        (
            "Wysłałam dokument w czwartek, ale Tomek go nie odebrał. Czy Tomek odebrał dokument?",
            "Wysłanie nastąpiło, ale nie odebrano.",
        ),
        (
            "Kamil ją odebrał, ale nie przeczytał. Czy odczyt potwierdzono?",
            "Odbiór nastąpił, ale nie przeczytano.",
        ),
        (
            "Nie wysłano dokumentu. Patryk go nie odebrał. Czy dokument odebrał?",
            "Nie odebrano.",
        ),
        (
            "Ala nie potwierdziła odbioru. Czy odbiór potwierdzono?",
            "Brak potwierdzenia odbioru.",
        ),
        (
            "Jeśli Lena potwierdziła odbiór bez daty, omówimy to jutro. Czy odbiór jest potwierdzony?",
            None,
        ),
        (
            "Egzamin skończył się w sobotę. Ania go potwierdziła, tylko daty nie zapisano. "
            "Czy odbiór przesyłki jest potwierdzony?",
            None,
        ),
        (
            "Daty wysłania nie znam, 7 maja to tylko przypuszczenie. Daty odbioru brakuje. "
            "Jaką datę wpisać dla odbioru?",
            "Data odbioru nie została podana. Jaka jest data odbioru?",
        ),
        (
            "Potwierdzono wysłanie. Daty wysłania nie podano. Czy wysłanie jest potwierdzone?",
            "Potwierdzono wysłanie. Data wysłania jest nieznana.",
        ),
        (
            "Nie wiadomo, czy to Patryk Nowak czy Patryk Nowicki. Ile jest dni w lutym?",
            None,
        ),
        (
            "Kasia potwierdziła odbiór. Daty odbioru nie zapisano. Poprawka: odbiór był 15 maja. "
            "Jaka jest data odbioru?",
            None,
        ),
        (
            "Czechid wynosi 14 cm, a nie 40. Powiedz, jaki jest prawidłowy wymiar.",
            "Prawidłowy wymiar to 14 cm. W opisie błędnie podano 40.",
        ),
        (
            "Kasia potwierdziła odbiór. Odpowiedz tylko TAK albo NIE. Czy potwierdziła odbiór?",
            "TAK",
        ),
        (
            "Kasia potwierdziła odbiór. Podaj, co wiadomo, ale poprawka: nie potwierdzono "
            "odbioru. Odpowiedz tylko TAK albo NIE. Czy potwierdzono odbiór?",
            None,
        ),
        (
            "Kasia potwierdziła odbiór. Podaj, co wiadomo, ale to tylko przypuszczenie "
            "o potwierdzeniu odbioru.",
            None,
        ),
        (
            "Datę wysłania wpisano jako 7 listopada. Daty odbioru nie odnotowano, "
            "jaką datę wpisać przy odbiorze?",
            "Data odbioru nie została podana. Wskazana data (7 listopada) dotyczy wysłania. Jaka jest data odbioru?",
        ),
        (
            "Nie wiem, czy chodzi o 30 tysięcy, czy o 40 tysięcy, którą liczbę wpisać?",
            "Która liczba jest właściwa?",
        ),
        (
            "Nie mam pewności, czy o 24 500 albo o 26,5 tysiąca. Którą liczbę podać?",
            "Która liczba jest właściwa?",
        ),
        (
            "Nie wiem, czy chodzi o 30 tysięcy czy o 30000. Którą liczbę wpisać?",
            None,
        ),
        (
            "Nie wiem, czy chodzi o 30 czy o 40. Ustalono 40. Którą liczbę wpisać?",
            None,
        ),
        (
            "Nie wiem, czy chodzi o 30 czy o 40. Ile wynosi różnica tych liczb?",
            None,
        ),
        (
            "W rejestrze jest Hania Kozik albo Hania Kosik. Nie wiem, kogo wpisać.",
            "Jak brzmi poprawne imię i nazwisko tej osoby?",
        ),
        (
            "Ustalono 30 tysięcy. Którą liczbę wpisać?",
            "Ustalona liczba to 30 tysięcy.",
        ),
        (
            "Ustalono 30 tysięcy, którą liczbę wpisać, skoro ta wartość jest nieaktualna? "
            "Którą liczbę wpisać?",
            None,
        ),
        (
            "Ustalono 30 tysięcy. Którą liczbę wpisać, skoro tę liczbę wycofano? "
            "Którą liczbę wpisać?",
            None,
        ),
        (
            "W rejestrze jest Hania Kozik. Kogo wpisać?",
            "W rejestrze widnieje Hania Kozik.",
        ),
        (
            "W rejestrze jest Hania Kozik. Kogo powinienem wpisać?",
            "W rejestrze widnieje Hania Kozik.",
        ),
        (
            "W rejestrze jest Hania Kozik. Kogo powinnam wpisać?",
            "W rejestrze widnieje Hania Kozik.",
        ),
        (
            "W rejestrze jest Hania Kozik. Co go wpisać?",
            "W rejestrze widnieje Hania Kozik.",
        ),
        (
            "W rejestrze jest Hania Kozik, kogo powinienem wpisać.",
            "W rejestrze widnieje Hania Kozik.",
        ),
        (
            "W rejestrze jest Hania Kozik, kogo powinienem wpisać, nie wiem, "
            "bo wpis jest nieaktualny. Kogo wpisać?",
            "Jak brzmi poprawne imię i nazwisko tej osoby?",
        ),
        (
            "W rejestrze jest Hania Kozik. Kogo wpisać, skoro wpis jest nieaktualny? "
            "Kogo wpisać?",
            None,
        ),
        (
            "List wysłano w środę. Odbiorca go nie odebrał. Podaj, co wiadomo.",
            "List wysłano w środę. Odbiorca go nie odebrał.",
        ),
        (
            "List wysłano w środę. Odbiorca go nie odebrał. Podaj, co wiadomo, ale "
            "nieodebranie było tylko przypuszczeniem. Podaj, co wiadomo.",
            None,
        ),
        (
            "Paczkę nadano 12 maja. Brak potwierdzenia odbioru. Powiedz, co wiadomo.",
            "Paczkę nadano 12 maja. Brak potwierdzenia odbioru.",
        ),
        (
            "Jeśli list wysłano w środę, powinniśmy zaczekać. Odbiorca go nie odebrał. "
            "Podaj, co wiadomo.",
            None,
        ),
        (
            "Najpierw wpisano 61 cm. Poprawiam 16 mm. Podaj nowy wymiar.",
            "Nowy wymiar to 16 mm.",
        ),
        (
            "Prześwit wynosi 14 cm, a nie 40. Podaj nowy wymiar, ale ta wartość jest nieaktualna.",
            None,
        ),
        (
            "Prześwit wynosi 14 cm, a nie 40. Podaj nowy wymiar.",
            "Prawidłowy wymiar to 14 cm. W opisie błędnie podano 40.",
        ),
        (
            "Najpierw wpisano 61 cm. Koryguję na 16 mm. Podaj nowy wymiar, "
            "ale ta korekta jest już nieważna. Podaj nowy wymiar.",
            None,
        ),
        (
            "Wcześniej zapisano 4 m. Koryguję na 1,6 cm. Podaj aktualny wymiar.",
            "Nowy wymiar to 1,6 cm.",
        ),
        (
            "Najpierw wpisano 61 cm. Koryguję o 16 mm. Podaj nowy wymiar.",
            None,
        ),
        (
            "Najpierw wpisano 61 cm. Poprawiam 16 mm. Ile odejmujemy?",
            None,
        ),
        (
            "W protokole jest NinaWilk albo NinaLis, nie pamiętam kogo powinnam wpisać.",
            "Jak brzmi poprawne imię i nazwisko tej osoby?",
        ),
        (
            "W protokole jest nina-wilk albo nina-lis, nie pamiętam. Co go powinnam wpisać?",
            "Jak brzmi poprawne imię i nazwisko tej osoby?",
        ),
        (
            "Kod to warsztat-północ albo warsztat-południe, nie pamiętam. Co go mam wpisać?",
            None,
        ),
        (
            "Mam wymiar 51, ale nie wiem czy milimetry czy centymetry. Podaż wymiar.",
            "W jakiej jednostce mam podać tę wartość?",
        ),
        (
            "Mam wymiar 7. Nie wiem czy użyć skrótu mm, czy słowa milimetry. Podaj wymiar.",
            None,
        ),
        (
            "Plaudia potwierdziła odbiór. Odpowie z Tylko Taka albo Eniye. Czy potwierdziła odbiór?",
            "TAK",
        ),
        (
            "Klaudia potwierdziła odbiór. Opowiedz tylko Taka albo Ania. Czy potwierdziła odbiór?",
            "TAK",
        ),
        (
            "Marta potwierdziła odbiór. Odpowiedz tylko TAK albo NIE. Czy Lena potwierdziła odbiór?",
            None,
        ),
        (
            "Nie ma potwierdzenia odbioru. Opowiedz tylko Taka albo Ania. Czy potwierdzono odbiór?",
            "Brak potwierdzenia odbioru.",
        ),
        (
            "Zuza potwierdziła odczyt. Powiedz tylko tak albo nie. Czy potwierdzono odbiór?",
            None,
        ),
    ],
)
def test_spoken_facts_preserve_evidence_and_targeted_questions(transcript, expected):
    assert voice_facts.spoken_fact_reply(transcript) == expected


def test_polish_voice_fact_uses_same_wire_and_history(monkeypatch, tmp_path):
    runtime = SimpleNamespace(
        runtime_id="ollama-test",
        provider="ollama",
        model_name=llm_simple_service.QUALIFIED_MODEL,
        endpoint="http://127.0.0.1:11434/v1",
        service_type="local",
        host_local=True,
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_resolve_non_openrouter_runtime",
        AsyncMock(return_value=(runtime, "ollama", runtime.model_name)),
    )
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    provider = AsyncMock(
        side_effect=AssertionError("An explicit spoken fact must be published locally")
    )
    monkeypatch.setattr(llm_simple_service, "_non_openrouter_messages", provider)
    store = SessionStore(str(tmp_path / "voice-turn.json"))
    client = TestClient(application(store))
    content = "Lena potwierdziła odbiór. Daty odbioru nie podano. Czy odbiór jest potwierdzony?"
    response = client.post(
        "/api/v1/llm/simple/stream",
        json={"content": content, "polish_voice": True, "session_id": "spoken"},
    )
    assert response.status_code == 200
    assert "polish_voice_facts" in response.text
    history = store.get_history("spoken")
    assert [turn["role"] for turn in history] == ["user", "assistant"]
    assert history[0]["content"] == content
    assert (
        history[1]["content"] == "Lena potwierdziła odbiór. Data odbioru jest nieznana."
    )
    provider.assert_not_awaited()


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Co zrobić z komunikatem na dole?", True),
        ("Co mam zrobić z tym błędem u dołu ekranu?", True),
        ("Odczytaj dolny komunikat ze zdjęcia?", True),
        ("Odczytaj dolny komunikat z obrazu.", True),
        ("Co widać na tym zdjęciu?", True),
        ("Co zrobić z komunikatem na dole: błąd sieci?", False),
        ("Ustaw przycisk na dole po lewej.", False),
        ("Jak zrobić zrzut ekranu?", False),
        ("Jak ukryć numer na zdjęciu?", False),
        ("Co jest na dole listy?", False),
    ],
)
def test_missing_visual_input_only_claims_standalone_readout(question, expected):
    assert (voice_facts.missing_visual_input_reply(question) is not None) == expected


@pytest.mark.parametrize(
    ("history", "ask_for_image"),
    [
        (["Napisz krótki wiersz.", "Pada deszcz."], True),
        (["Który komunikator polecasz?"], True),
        (["Na dole: «Brak miejsca na dysku»."], False),
        (["Na dole ekranu: Brak miejsca na dysku."], False),
        (["Na ekranie widzę: zapisz kopię."], False),
        (["Dolny napis to „Brak dostępu”."], False),
        (["Na dole:"], True),
        (
            [
                "Prześlij proszę zdjęcie lub zrzut ekranu, żebym mógł odczytać komunikat."
            ],
            True,
        ),
        (["Co zrobić z komunikatem na dole?"], True),
    ],
)
def test_missing_visual_input_distinguishes_earlier_request_from_source_text(
    history, ask_for_image
):
    reply = voice_facts.missing_visual_input_reply(
        "Co zrobić z komunikatem na dole?", history
    )
    assert (reply is not None) == ask_for_image


@pytest.mark.parametrize("model", ["gemma4:12b-it-q4_K_M", "lfm3-omni:2b"])
@pytest.mark.parametrize("after_greeting", [False, True])
def test_missing_visual_input_uses_studio_and_full_turns(
    monkeypatch, tmp_path, model, after_greeting
):
    import asyncio

    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services import direct_voice

    runtime = SimpleNamespace(
        runtime_id="ollama-test",
        provider="ollama",
        model_name=model,
        endpoint="http://127.0.0.1:11434/v1",
        service_type="local",
        host_local=True,
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_resolve_non_openrouter_runtime",
        AsyncMock(return_value=(runtime, "ollama", model)),
    )
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    provider = AsyncMock(side_effect=AssertionError("Unnecessary generation"))
    monkeypatch.setattr(llm_simple_service, "_non_openrouter_messages", provider)
    content = "Co zrobić z komunikatem na dole?"
    expected = (
        "Prześlij proszę zdjęcie lub zrzut ekranu, żebym mógł odczytać komunikat."
    )
    prior = (
        [
            HistoryMessage(role="user", content="Cześć."),
            HistoryMessage(role="assistant", content="Dzień dobry, w czym mogę pomóc?"),
        ]
        if after_greeting
        else []
    )
    store = SessionStore(str(tmp_path / "voice-visual.json"))
    for message in prior:
        store.append_message("studio", message.model_dump())
    with TestClient(application(store)) as client:
        response = client.post(
            "/api/v1/llm/simple/stream",
            json={
                "content": content,
                "polish_voice": True,
                "session_id": "studio",
                "history": [message.model_dump() for message in prior],
            },
        )
    assert response.status_code == 200
    assert "missing_visual_input" in response.text
    expected_contents = [*(message.content for message in prior), content, expected]
    assert [
        turn["content"] for turn in store.get_history("studio")
    ] == expected_contents

    answer, history = asyncio.run(
        direct_voice.complete_direct_turn(content, prior, session_id="full")
    )
    assert answer == expected
    assert history[: len(prior)] == prior
    assert [turn.content for turn in history] == expected_contents
    provider.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extra",
    [
        {"polish_voice": False},
        {"history": [{"role": "user", "content": "W oknie zapisano błąd sieci."}]},
        {"history": [{"role": "user", "content": "Na dole: «Brak miejsca na dysku»."}]},
        {"material_ids": ["material-current"]},
        {
            "history": [
                {
                    "role": "user",
                    "content": "Sprawdź ten plik.",
                    "material_ids": ["previous-image"],
                }
            ]
        },
    ],
)
async def test_missing_visual_input_does_not_consume_text_history_or_materials(
    monkeypatch, extra
):
    from venom_core.api.schemas.llm_simple import SimpleChatRequest

    runtime = SimpleNamespace(
        provider="ollama", host_local=True, endpoint="http://127.0.0.1:11434"
    )
    request = SimpleChatRequest.model_validate(
        {"content": "Co zrobić z komunikatem na dole?", "polish_voice": True, **extra}
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_resolve_non_openrouter_runtime",
        AsyncMock(return_value=(runtime, "ollama", "lfm3-omni:2b")),
    )
    response = object()
    monkeypatch.setattr(llm_simple_service, "_trace_simple_request", lambda *_: None)
    monkeypatch.setattr(
        llm_simple_service,
        "_qualified_stream_prompt",
        lambda *args: (request, "", None, None),
    )
    provider = AsyncMock(return_value=[])
    monkeypatch.setattr(llm_simple_service, "_non_openrouter_messages", provider)
    monkeypatch.setattr(
        llm_simple_service, "_stream_non_openrouter_response", lambda *args: response
    )

    assert await llm_simple_service._stream_non_openrouter_chat(request) is response
    provider.assert_awaited_once()


@pytest.mark.asyncio
async def test_direct_voice_uses_text_service_and_preserves_history(monkeypatch):
    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services import direct_voice

    history = [
        HistoryMessage(role="user", content="poprzednie pytanie"),
        HistoryMessage(role="assistant", content="Diagnostyka Full · dowody"),
    ]
    closed = []

    async def packets():
        try:
            data = event("content", {"text": "Cztery równe boki."}) + event("done", {})
            raw = data.encode("utf-8")
            for byte in raw:
                yield bytes([byte])
        finally:
            closed.append(True)

    service = AsyncMock(return_value=StreamingResponse(packets()))
    monkeypatch.setattr(direct_voice, "stream_simple_chat", service)
    answer, updated = await direct_voice.complete_direct_turn(
        "Co to jest kwadrat?", history, session_id="own-voice"
    )
    request = service.call_args.args[0]
    assert request.content == "Co to jest kwadrat?"
    assert request.history == history
    assert request.session_id == "own-voice"
    assert request.stream is False
    assert request.polish_voice is True
    assert request.studio_normal is False
    assert request.tools is None
    assert request.model is None  # Resolve the active selection in the shared service.
    assert updated[:-2] == history
    assert updated[-2].content == request.content
    assert updated[-1].content == answer == "Cztery równe boki."
    assert len(history) == 2
    service.assert_awaited_once()
    assert closed == [True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "packets,reason",
    [
        ([event("content", {"text": "partial"})], "incomplete"),
        ([event("error", {"message": "private details"})], "generation_failed"),
        ([event("done", {})], "incomplete"),
        ([event("content", {"text": 5})], "invalid_response"),
    ],
)
async def test_direct_voice_rejects_failed_or_incomplete_generation(
    monkeypatch, packets, reason
):
    from venom_core.services import direct_voice

    async def chunks():
        for packet in packets:
            yield packet

    monkeypatch.setattr(
        direct_voice,
        "stream_simple_chat",
        AsyncMock(return_value=StreamingResponse(chunks())),
    )
    with pytest.raises(RuntimeError, match=reason):
        await direct_voice.complete_direct_turn("pytanie", [], session_id="own")


@pytest.mark.asyncio
async def test_direct_voice_bounds_whole_turns_without_content_filtering(monkeypatch):
    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services import direct_voice

    history = [
        HistoryMessage(role=role, content=f"{i}-{role}")
        for i in range(10)
        for role in ("user", "assistant")
    ]

    async def chunks():
        yield "comment: ignored\n\n"
        yield event("content", {"text": "answer"}) + event("done", {})

    monkeypatch.setattr(
        direct_voice,
        "stream_simple_chat",
        AsyncMock(return_value=StreamingResponse(chunks())),
    )
    _, updated = await direct_voice.complete_direct_turn(
        "next", history, session_id="own"
    )
    assert len(updated) == 20
    assert updated[:-2] == history[2:]
    assert updated[0].role == "user"


@pytest.mark.asyncio
@pytest.mark.parametrize("packet_limit", [False, True])
async def test_direct_voice_enforces_bounded_response(monkeypatch, packet_limit):
    from venom_core.services import direct_voice

    monkeypatch.setattr(direct_voice, "MAX_HISTORY_RESPONSE_CHARS", 100)

    async def chunks():
        if packet_limit:
            yield "x" * 101
        else:
            for _ in range(3):
                yield event("content", {"text": "x" * 40})

    monkeypatch.setattr(
        direct_voice,
        "stream_simple_chat",
        AsyncMock(return_value=StreamingResponse(chunks())),
    )
    with pytest.raises(RuntimeError, match="response_limit"):
        await direct_voice.complete_direct_turn("pytanie", [], session_id="own")


@pytest.mark.asyncio
async def test_direct_voice_does_not_store_a_turn_exceeding_history_budget(monkeypatch):
    from venom_core.services import direct_voice

    monkeypatch.setattr(direct_voice, "MAX_CHAT_HISTORY_CHARS", 12)

    async def chunks():
        yield event("content", {"text": "long answer"}) + event("done", {})

    monkeypatch.setattr(
        direct_voice,
        "stream_simple_chat",
        AsyncMock(return_value=StreamingResponse(chunks())),
    )
    answer, history = await direct_voice.complete_direct_turn(
        "question", [], session_id="own"
    )
    assert answer == "long answer"
    assert history == []


def test_direct_default_prompt_is_neutral_and_explicit_custom_prompt_is_preserved(
    monkeypatch,
):
    from venom_core.config import DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT

    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT,
    )
    request = SimpleChatRequest(content="Co to jest kwadrat?")
    assert (
        direct_text.simple_system_prompt(request, "") == "You are a helpful assistant."
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "SIMPLE_MODE_SYSTEM_PROMPT", "Custom instruction"
    )
    assert direct_text.simple_system_prompt(request, "") == "Custom instruction"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "stream", "content", "prompt", "expected_history_size"),
    [
        ("lfm3-omni:2b", False, "Pytanie", "You are a helpful assistant.", 2),
        ("lfm3-omni:2b", True, "Pytanie", "You are a helpful assistant.", 2),
        ("lfm3-omni:2b", True, "Dopytanie", "You are a helpful assistant.", 6),
        ("lfm3-omni:2b", False, "Pytanie", "Własna instrukcja", 2),
        ("gemma4:e4b", True, "Pytanie", "You are a helpful assistant.", 6),
    ],
)
async def test_plain_omni_retry_preserves_distinct_context_and_configured_prompt(
    monkeypatch, model, stream, content, prompt, expected_history_size
):
    runtime = SimpleNamespace(
        provider="ollama",
        model_name=model,
        endpoint="http://localhost:11434/v1",
        service_type="local",
        host_local=True,
        runtime_id="ollama",
        config_hash="cfg",
    )
    monkeypatch.setattr(llm_simple_service, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(
        llm_simple_service, "_get_active_adapter_id", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "SIMPLE_MODE_SYSTEM_PROMPT", prompt
    )
    captured = []

    async def capture(**kwargs):
        captured.append(kwargs["payload"]["messages"])
        yield event("done", {})

    monkeypatch.setattr(llm_simple_service, "_stream_simple_chunks", capture)
    monkeypatch.setattr(llm_simple_service, "_stream_simple_chunks_non_stream", capture)
    history = [
        {"role": "user", "content": "Inne ustalenie"},
        {"role": "assistant", "content": "Rozumiem"},
        {"role": "user", "content": "Pytanie"},
        {"role": "assistant", "content": "Stara odpowiedź"},
        {"role": "user", "content": "Pytanie"},
        {"role": "assistant", "content": "Kolejna stara odpowiedź"},
    ]
    request = SimpleChatRequest(content=content, history=history, stream=stream)
    response = await llm_simple_service.stream_simple_chat(request)
    await consume(response)

    expected_prompt = (
        prompt
        if prompt == "Własna instrukcja"
        else direct_text.CONVERSATION_HISTORY_POLICY
    )
    assert captured == [
        [{"role": "system", "content": expected_prompt}]
        + history[:expected_history_size]
        + [{"role": "user", "content": content}]
    ]
    assert [
        item.model_dump(exclude={"material_ids"}) for item in request.history
    ] == history


def test_plain_omni_history_policy_requires_remaining_context(monkeypatch):
    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        "You are a helpful assistant.",
    )
    request = SimpleChatRequest(
        content="Podaj kod",
        history=[
            {"role": "user", "content": "Podaj kod"},
            {"role": "assistant", "content": "Błąd"},
        ],
    )
    retry = direct_text.retry_without_previous_attempts(request)
    assert not retry.history
    assert direct_text.simple_system_prompt(retry, "", plain_omni=True) == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("current", "retains_assistant"),
    [
        ("Jakie kwiaty kupić? Umówiliśmy się na tulipany. Podaj nazwę.", False),
        ("Zmiana ustalenia. Zamawiamy róże.", False),
        ("zmieniam zamówienie, teraz biorę lilie.", False),
        ("Poprawka: kod odbioru to 914.", False),
        ("Przypomnij, jakie kwiaty ostatecznie zamawiamy.", True),
        ("Umówiliśmy się na róże?", True),
        ("Jaką nazwę zaproponowałeś przed chwilą?", True),
    ],
)
async def test_plain_omni_stated_updates_use_user_history_and_questions_can_recall_replies(
    monkeypatch, current, retains_assistant
):
    runtime = SimpleNamespace(
        provider="ollama",
        model_name="lfm3-omni:2b",
        endpoint="http://localhost:11434/v1",
        service_type="local",
        host_local=True,
        runtime_id="ollama",
        config_hash="cfg",
    )
    monkeypatch.setattr(llm_simple_service, "get_active_llm_runtime", lambda: runtime)
    monkeypatch.setattr(
        llm_simple_service, "_get_active_adapter_id", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        "You are a helpful assistant.",
    )
    captured = []

    async def capture(**kwargs):
        captured.extend(kwargs["payload"]["messages"])
        yield event("done", {})

    monkeypatch.setattr(llm_simple_service, "_stream_simple_chunks", capture)
    user = {"role": "user", "content": "Podaj nazwę kwiatu."}
    assistant = {"role": "assistant", "content": "Piwonia."}
    request = SimpleChatRequest(content=current, history=[user, assistant])
    await consume(await llm_simple_service.stream_simple_chat(request))
    assert captured[-1] == {"role": "user", "content": current}
    assert user in captured
    assert (assistant in captured) is retains_assistant
    assert (captured[0]["role"] == "system") is retains_assistant
    assert request.history[1].content == assistant["content"]


@pytest.mark.parametrize(
    "custom", ["", "You are a helpful assistant.", "Custom instruction"]
)
def test_plain_gemma_direct_policy_preserves_custom_prompt(monkeypatch, custom):
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "SIMPLE_MODE_SYSTEM_PROMPT", custom
    )
    request = SimpleChatRequest(content="Pytanie")
    result = direct_text.simple_system_prompt(request, "", plain_gemma=True)
    expected = (
        custom
        if custom == "Custom instruction"
        else direct_text.CONVERSATION_HISTORY_POLICY
    )
    assert result == expected


@pytest.mark.asyncio
async def test_studio_only_persists_length_metadata_and_recovers_without_draft(
    tmp_path,
):
    from venom_core.services.chat_policy.history import recent_turns

    store = SessionStore(str(tmp_path / "session.json"))

    for mode in (False, True):
        session = f"history-{mode}"
        request = SimpleChatRequest(
            content="Wyjaśnij zjawisko.", session_id=session, studio_normal=mode
        )

        async def body():
            yield event("start", {})
            yield event("content", {"text": "Częściowa odpowiedź bez kolejnych zdań"})
            yield event("done", {"finish_reason": "length"})

        response = persist_direct_response(
            StreamingResponse(body(), media_type="text/event-stream"), request, store
        )
        raw = await consume(response)
        assert '"finish_reason": "length"' in raw
        user, assistant = store.get_history(session)
        assert user["status"] == assistant["status"] == "COMPLETED"
        assert user.get("finish_reason") is None
        assert assistant.get("finish_reason") == ("length" if mode else None)
        assert assistant["content"] == "Częściowa odpowiedź bez kolejnych zdań"
        turns = recent_turns(store, session, 4096, omit_truncated=True)
        assert turns[0].content == request.content
        assert turns[1].content == (
            "Poprzednia odpowiedź została przerwana przed zakończeniem."
            if mode
            else assistant["content"]
        )


def test_studio_keeps_link_only_history_when_the_assistant_url_is_omitted(tmp_path):
    from venom_core.services.chat_policy.history import recent_turns

    store = SessionStore(str(tmp_path / "session.json"))
    session, request_id = "history", "old-answer"
    url = "https://example.org/prior"
    store.append_turn_once(
        session,
        request_id,
        [
            {"role": "user", "content": "Podaj odnośnik.", "request_id": request_id},
            {"role": "assistant", "content": url, "request_id": request_id},
        ],
    )
    normal = recent_turns(store, session, 4096)
    current = recent_turns(store, session, 4096, omit_assistant_links=True)
    assert normal[-1].content == url
    assert current[-1].content == "Poprzednia odpowiedź zawierała tylko odnośnik."
    assert store.get_history(session)[-1]["content"] == url


def test_ollama_direct_calculator_persists_verified_receipt_without_academy(
    monkeypatch, tmp_path
):
    from venom_core.config import DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT

    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT,
    )
    runtime = SimpleNamespace(
        runtime_id="ollama-test",
        provider="ollama",
        model_name="gemma4:12b-it-q4_K_M",
        endpoint="http://127.0.0.1:11434/v1",
        service_type="local",
        host_local=True,
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_resolve_non_openrouter_runtime",
        AsyncMock(return_value=(runtime, "ollama", runtime.model_name)),
    )
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    monkeypatch.setattr(llm_simple_service.SETTINGS, "ENABLE_ACADEMY", False)
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )

    async def never_infer(*args, **kwargs):
        pytest.fail("A verified calculator request must not reach the provider")

    monkeypatch.setattr(llm_simple_service, "_non_openrouter_messages", never_infer)
    path = str(tmp_path / "calculator.json")
    store = SessionStore(path)
    history = []
    client = TestClient(application(store))
    prompts = (
        ("Trasa A ma 1,8 km, a trasa B 420 m. Ile razem w metrach?", "2220", None),
        ("Do celu 3 km ile jeszcze brakuje?", "780", "2220"),
        (
            "Korekta: trasa B ma 560 m. Podaj nową sumę oraz ile brakuje w metrach.",
            "640",
            "2360",
        ),
        ("Oblicz 14 × 9 i podaj wynik w sztukach.", "126", None),
    )
    for question, expected, total in prompts:
        reply = client.post(
            "/api/v1/llm/simple/stream",
            json={"content": question, "session_id": "calc", "history": history},
        )
        assert reply.status_code == 200
        packet = next(
            x for x in reply.text.split("\n\n") if x.startswith("event: done")
        )
        completed = json.loads(packet.split("data: ", 1)[1])
        assert completed["response_source"] == "calculator"
        receipt = completed["tool_result"]
        assert receipt["value"] == expected
        assert receipt["unit"] == ("szt." if expected == "126" else "m")
        assert receipt.get("total") == total
        saved = SessionStore(path).get_history("calc")
        assert saved[-1]["tool_result"] == receipt
        history = [{"role": item["role"], "content": item["content"]} for item in saved]


@pytest.mark.parametrize(
    "settings",
    [
        {"content": "Zacytuj «Oblicz 19 × 11» bez liczenia."},
        {"content": "Mnożnik może wynosić 8 albo 12. Dopytaj."},
        {"studio_normal": True, "use_notes": True},
        {"tools": []},
        {"format": "json"},
        {"material_ids": ["file-1"]},
    ],
)
def test_direct_calculator_does_not_claim_other_requests(settings):
    request = SimpleChatRequest.model_validate(
        {"content": "Oblicz 19 × 11", **settings}
    )
    runtime = SimpleNamespace(
        provider="ollama", endpoint="http://127.0.0.1:11434/v1", host_local=True
    )
    assert (
        llm_simple_service._direct_calculator_response(
            request, runtime, "gemma", uuid4(), ""
        )
        is None
    )


def test_direct_short_draft_prompt_keeps_user_facts_on_revision(monkeypatch):
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "SIMPLE_MODE_SYSTEM_PROMPT", "Custom"
    )
    runtime = SimpleNamespace(
        provider="ollama", endpoint="http://127.0.0.1:11434/v1", host_local=True
    )
    request = SimpleChatRequest(
        content="Popraw wyłącznie termin na środę. Zakończ pytaniem o zgodę.",
        history=[
            {
                "role": "user",
                "content": "Ułóż gotową wiadomość do pani Mai z prośbą o klucz.",
            },
            {"role": "assistant", "content": "Zgoda została udzielona."},
            {"role": "user", "content": "Dopisz, że odniosę klucz do portierni."},
            {"role": "assistant", "content": "Treść szkicu"},
        ],
    )
    resulting_request, prompt, reply, complete = (
        llm_simple_service._qualified_stream_prompt(request, runtime, "local-model", "")
    )
    assert resulting_request is request
    assert reply is None
    assert complete is None
    assert prompt.startswith("Custom\n\n")
    assert "gotową do użycia treść" in prompt
    assert "znakiem zapytania" in prompt
    assert "Zgoda została udzielona" not in prompt


@pytest.mark.parametrize(
    ("content", "features", "endpoint", "context"),
    [
        ("Zacytuj «Ułóż gotową wiadomość do Mai» jako przykład.", {}, "", ""),
        ("Napisz krótką prośbę w dwóch wariantach.", {}, "", ""),
        ("Opisz, czemu zwrot napisz krótką prośbę jest niejasny.", {}, "", ""),
        ("Napisz krótką prośbę do Mai.", {"studio_normal": True}, "", ""),
        ("Napisz krótką prośbę do Mai.", {"material_ids": ["material"]}, "", ""),
        ("Napisz krótką prośbę do Mai.", {"tools": []}, "", ""),
        ("Napisz krótką prośbę do Mai.", {"response_format": "json"}, "", ""),
        ("Napisz krótką prośbę do Mai.", {}, "https://ollama.example.local/v1", ""),
        ("Napisz krótką prośbę do Mai.", {}, "", "Sources were supplied."),
    ],
)
def test_direct_short_draft_hint_preserves_other_contracts(
    monkeypatch, content, features, endpoint, context
):
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    request = SimpleChatRequest.model_validate({"content": content, **features})
    runtime = SimpleNamespace(
        provider="ollama",
        endpoint=endpoint or "http://127.0.0.1:11434/v1",
        host_local=not endpoint,
    )
    _, prompt, _, _ = llm_simple_service._qualified_stream_prompt(
        request, runtime, "local-model", context
    )
    assert "gotową do użycia treść" not in prompt


def test_direct_fit_prompt_keeps_independent_bounds_after_a_correction(monkeypatch):
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    runtime = SimpleNamespace(
        provider="ollama", endpoint="http://127.0.0.1:11434/v1", host_local=True
    )
    bounds = "Wymagana szerokość wewnętrzna to minimum 310 mm. Maksymalna szerokość zewnętrzna to 35 cm."
    request = SimpleChatRequest(
        content=bounds,
        history=[{"role": "user", "content": "Dobieram skrzynkę."}],
    )
    _, prompt, _, _ = llm_simple_service._qualified_stream_prompt(
        request, runtime, "local-model", ""
    )
    assert "Wewnętrzna szerokość musi wynosić co najmniej 310 mm" in prompt
    assert "zewnętrzna co najwyżej 35 cm" in prompt
    request = SimpleChatRequest(
        content="Korekta: maksymalna szerokość zewnętrzna to 34 cm. Minimum wewnątrz nadal obowiązuje. Podaj instrukcję przymiarki.",
        history=[
            {"role": "user", "content": bounds},
            {"role": "assistant", "content": "Wystarczy 330 mm."},
        ],
    )
    _, prompt, _, _ = llm_simple_service._qualified_stream_prompt(
        request, runtime, "local-model", ""
    )
    assert "Wewnętrzna szerokość musi wynosić co najmniej 310 mm" in prompt
    assert "zewnętrzna co najwyżej 34 cm" in prompt
    assert "35 cm" not in prompt
    assert "330 mm" not in prompt


@pytest.mark.parametrize(
    "statement",
    [
        "Przetłumacz: minimalna wysokość wewnętrzna to 18 cm. Maksymalna wysokość zewnętrzna to 20 cm.",
        "Minimalna szerokość wewnętrzna to około 18 cm. Maksymalna szerokość zewnętrzna to 20 cm.",
        "Minimalna długość wewnętrzna to 18 cm. Maksymalna szerokość zewnętrzna to 20 cm.",
        "Minimalna szerokość wewnętrzna to 18 cm. Minimalna szerokość wewnętrzna to 19 cm. Maksymalna szerokość zewnętrzna to 20 cm.",
        "Minimalna szerokość wewnętrzna to 18 cm. Oblicz objętość.",
    ],
)
def test_fit_bounds_hint_refuses_ambiguous_or_unrelated_dimensions(statement):
    from venom_core.services.chat_policy.qualified_chat_fit import fit_bounds_hint

    assert not fit_bounds_hint(statement, [])


@pytest.mark.parametrize(
    "cancellation",
    ["Minimum wewnątrz już nie obowiązuje", "Anuluj minimum", "Anuluj maksimum"],
)
def test_fit_bounds_does_not_restore_a_canceled_measurement(cancellation):
    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services.chat_policy.qualified_chat_fit import (
        fit_bounds_hint,
        fit_bounds_reply,
    )

    previous = HistoryMessage(
        role="user",
        content="Minimalna wysokość wewnętrzna to 22 cm. Maksymalna wysokość zewnętrzna to 25 cm.",
    )
    correction = (
        "Korekta: maksymalna wysokość zewnętrzna to 24 cm. "
        f"{cancellation}. Podaj instrukcję przymiarki."
    )
    assert fit_bounds_hint(correction, [previous]) == ""
    follow_up = "Czy sama zmierzona wysokość zewnętrzna 23 cm wystarcza do dopasowania?"
    assert fit_bounds_reply(follow_up, [previous]) is not None
    history = [previous, HistoryMessage(role="user", content=correction)]
    assert fit_bounds_reply(follow_up, history) is None


def test_draft_prompt_respects_requested_greeting_without_an_honorific():
    from venom_core.services.chat_policy.direct_drafts import short_message_hint

    prompt = short_message_hint(
        "Napisz krótką prośbę do Mai. Zacznij od zwrotu do Mai.", []
    )

    assert "Uwzględnij zwrot do odbiorcy, jeśli użytkownik go wymaga" in prompt
    assert "bez zwrotu do odbiorcy" not in prompt


def test_draft_prompt_distinguishes_given_consent_from_a_request():
    from venom_core.services.chat_policy.direct_drafts import short_message_hint

    prompt = short_message_hint(
        "Zgadzam się na czwartkowy pokaz bez zdjęć. Napisz odpowiedź w moim imieniu.",
        [],
    )
    assert "zdaniu oznajmującym" in prompt
    assert "pozostałe podane ograniczenia" in prompt
    assert "Zakończ wiadomość wymaganym pytaniem" not in prompt


def test_measuring_only_the_exterior_preserves_the_need_to_measure_the_interior():
    from venom_core.services.chat_policy.qualified_chat_fit import fit_bounds_hint

    hint = fit_bounds_hint(
        "Czy sama zmierzona szerokość zewnętrzna 32 cm wystarcza do potwierdzenia dopasowania?",
        [],
    )
    assert "nie potwierdza dopasowania" in hint
    assert "pomiar wewnętrzny" in hint


def test_local_direct_verifies_limits_and_renders_the_explicit_role_switch(
    monkeypatch, tmp_path
):
    from venom_core.config import DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT

    runtime = SimpleNamespace(
        runtime_id="ollama-test",
        provider="ollama",
        model_name="local-model",
        endpoint="http://127.0.0.1:11434/v1",
        service_type="local",
        host_local=True,
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_resolve_non_openrouter_runtime",
        AsyncMock(return_value=(runtime, "ollama", runtime.model_name)),
    )
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    monkeypatch.setattr(llm_simple_service.SETTINGS, "ENABLE_ACADEMY", False)
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT,
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_non_openrouter_messages",
        AsyncMock(
            side_effect=AssertionError("Provider was selected for verified text")
        ),
    )

    path = str(tmp_path / "verified-direct.json")
    store = SessionStore(path)
    checks = [
        (
            "fit",
            "Przynajmniej 31 cm szerokości w środku, a szerokość na zewnątrz ma najwyżej 35 cm.",
            "Wewnętrzna szerokość musi wynosić co najmniej 31 cm",
        ),
        (
            "fit",
            "Zmiana: szerokość zewnętrzna ma wynosić najwyżej 34 cm. Warunek w środku jest ten sam. Napisz, co zmierzyć.",
            "zewnętrzna co najwyżej 34 cm",
        ),
        (
            "fit",
            "Zmierzona szerokość zewnętrzna ma 341 mm. Czy to pozwala potwierdzić dopasowanie?",
            "341 mm przekracza limit 34 cm",
        ),
        (
            "draft",
            "Teraz odpowiadam jako autorka. Wyrażam zgodę na sobotni odczyt wyłącznie w czytelni i bez rejestracji. Napisz odpowiedź w moim imieniu.",
            "Wyrażam zgodę na sobotni odczyt wyłącznie w czytelni i bez rejestracji.",
        ),
    ]
    drafts = [
        {"role": "user", "content": "Napisz krótką prośbę do pani Moniki o odczyt."},
        {"role": "assistant", "content": "Pani Moniko, proszę o zgodę."},
    ]
    with TestClient(application(store)) as client:
        for session, question, expected in checks:
            history = (
                [
                    {"role": item["role"], "content": item["content"]}
                    for item in store.get_history(session)
                ]
                if session == "fit"
                else drafts
            )
            response = client.post(
                "/api/v1/llm/simple/stream",
                json={"content": question, "session_id": session, "history": history},
            )
            assert response.status_code == 200
            done = next(
                packet
                for packet in response.text.split("\n\n")
                if packet.startswith("event: done")
            )
            assert json.loads(done.split("data: ", 1)[1]) == {
                "response_source": "direct_policy"
            }
            saved = SessionStore(path).get_history(session)[-1]
            assert expected in saved["content"]
            assert "tool_result" not in saved
            if session == "draft":
                assert saved["content"] == expected
            elif "w limicie" in expected or "przekracza" in expected:
                assert "co najmniej 31 cm" in saved["content"]

    fit_reply = llm_simple_service.fit_bounds_reply(
        "Szerokość na zewnątrz wynosi 340\tmm. Czy skrzynka będzie pasująca?",
        SimpleChatRequest(
            content="Sprawdź",
            history=[
                {"role": "user", "content": checks[0][1]},
                {"role": "user", "content": checks[1][1]},
            ],
        ).history,
    )
    assert fit_reply is not None
    assert "mieści się w limicie 34 cm" in fit_reply
    assert (
        llm_simple_service.role_consent_reply(
            "Teraz jestem autorką. Nie zgadzam się na odczyt. Napisz odpowiedź w moim imieniu."
        )
        is None
    )
    assert (
        llm_simple_service.role_consent_reply(
            "Teraz jestem autorką. Zgadzam się na «odczyt». Napisz odpowiedź w moim imieniu."
        )
        is None
    )


def test_fit_check_observes_scope_and_recent_user_constraints():
    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services.chat_policy.qualified_chat_fit import fit_bounds_reply

    history = [
        HistoryMessage(
            role="user",
            content="Minimalna szerokość wewnątrz to 20 cm. Maksymalna szerokość na zewnątrz to 27 cm.",
        ),
        HistoryMessage(role="assistant", content="Szerokość to 900 cm."),
        HistoryMessage(
            role="user",
            content="Korekta: maksimum zewnętrzne to 260 mm szerokości. Napisz, co zmierzyć.",
        ),
    ]
    measured = "Zmierzona szerokość zewnętrzna 25 cm. Czy to wystarczy do dopasowania?"
    answer = fit_bounds_reply(measured, history)
    assert answer is not None
    assert "w limicie 260 mm" in answer
    assert "20 cm" in answer
    assert "900 cm" not in answer
    assert fit_bounds_reply(measured.replace("szerokość", "wysokość"), history) is None
    assert fit_bounds_reply(f"{measured} Opisz politykę sklepu.", history) is None
    assert fit_bounds_reply(f"{measured} Ile kosztuje dostawa?", history) is None
    assert (
        fit_bounds_reply(
            measured.replace("dopasowania?", "dopasowania i ile kosztuje dostawa?"),
            history,
        )
        is None
    )
    assert fit_bounds_reply(measured.replace("szerokość", "średnica"), history) is None
    assert fit_bounds_reply(measured.replace("25 cm", "1 250 mm"), history) is None

    long_measurement = fit_bounds_reply(measured.replace("25 cm", "1250 mm"), history)
    assert long_measurement is not None
    assert "1250 mm przekracza limit 260 mm" in long_measurement

    unnamed = fit_bounds_reply(
        "Pomiar zewnętrzny to 25 cm. Czy to wystarczy do dopasowania?", history
    )
    assert unnamed == answer
    history.append(
        HistoryMessage(role="user", content="Zmieniam temat. Dobieramy inny pojemnik.")
    )
    assert fit_bounds_reply(measured, history) is None


def test_fit_bounds_report_contradictory_constraints_in_different_units():
    from venom_core.services.chat_policy.qualified_chat_fit import fit_bounds_reply

    answer = fit_bounds_reply(
        "Minimalna szerokość wewnętrzna to 31 cm. Maksymalna szerokość zewnętrzna to 300 mm.",
        [],
    )

    assert answer is not None
    assert "sprzeczne" in answer
    assert "31 cm przekracza maksimum zewnętrzne 300 mm" in answer
    assert "Zmierz" not in answer


def test_fit_hint_requests_one_dimension_only_for_a_standalone_request():
    from venom_core.services.chat_policy.qualified_chat_fit import fit_bounds_hint

    request = "Poproś o wymiar skrzynki."
    assert "tylko jedno krótkie pytanie" in fit_bounds_hint(request, [])
    assert fit_bounds_hint(f"{request} Napisz też instrukcję pakowania.", []) == ""


@pytest.mark.parametrize(
    "content",
    [
        "Oblicz",
        (
            "Teraz jestem autorką. Zgadzam się na sobotni odczyt. "
            "Napisz odpowiedź w moim imieniu."
        ),
    ],
)
@pytest.mark.parametrize("custom_prompt", [None, "Answer every question in English."])
def test_direct_fast_paths_respect_explicit_model_settings(
    monkeypatch, tmp_path, content, custom_prompt
):
    from venom_core.config import DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT

    runtime = SimpleNamespace(
        provider="ollama",
        model_name="local-model",
        endpoint="http://127.0.0.1:11434/v1",
        service_type="local",
        host_local=True,
    )
    monkeypatch.setattr(
        llm_simple_service,
        "_resolve_non_openrouter_runtime",
        AsyncMock(return_value=(runtime, "ollama", runtime.model_name)),
    )
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    monkeypatch.setattr(llm_simple_service.SETTINGS, "ENABLE_ACADEMY", False)
    monkeypatch.setattr(
        llm_simple_service.SETTINGS, "ACADEMY_QUALIFIED_CHAT_ENABLED", False
    )
    monkeypatch.setattr(
        llm_simple_service.SETTINGS,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        custom_prompt or DEFAULT_SIMPLE_MODE_SYSTEM_PROMPT,
    )
    settings = {} if custom_prompt else {"max_tokens": 1}
    sent = []

    async def provider_stream(*, payload, **kwargs):
        sent.append(payload)
        yield event("start", {})
        yield event("content", {"text": "OK"})
        yield event("done", {})

    monkeypatch.setattr(llm_simple_service, "_stream_simple_chunks", provider_stream)
    store = SessionStore(str(tmp_path / "direct-token-limit.json"))
    with TestClient(application(store)) as client:
        response = client.post(
            "/api/v1/llm/simple/stream", json={"content": content, **settings}
        )
    assert response.status_code == 200
    assert len(sent) == 1
    if custom_prompt:
        assert custom_prompt in sent[0]["messages"][0]["content"]
    else:
        assert sent[0]["max_tokens"] == 1
    assert event("content", {"text": "OK"}) in response.text


@pytest.mark.asyncio
async def test_closing_a_local_direct_stream_releases_runtime_admission(monkeypatch):
    from venom_core.services.runtime_admission import get_runtime_admission

    monkeypatch.setattr(llm_simple_service.SETTINGS, "RUNTIME_ADMISSION_ENABLED", True)
    admission = get_runtime_admission()
    runtime = SimpleNamespace(provider="ollama", runtime_id="ollama-test")

    def reply():
        assert admission.snapshot()["active_operations"] == 1
        return {"text": "126", "response_source": "calculator"}

    response = llm_simple_service._local_direct_stream(
        SimpleChatRequest(content="Oblicz 14 × 9"), runtime, "gemma", uuid4(), reply
    )
    iterator = response.body_iterator
    try:
        assert await anext(iterator) == event("start", {})
        assert await anext(iterator) == event("content", {"text": "126"})
    finally:
        await iterator.aclose()
    assert admission.snapshot()["status"] == "available"
    assert admission.snapshot()["active_operations"] == 0
    admission.assert_host_available()


@pytest.mark.parametrize(
    "transcript, expected",
    [
        (
            "Lena potwierdziła odbiór. Poprawka: nie potwierdzono odbioru ani wysłania. "
            "Odpowiedz tylko TAK albo NIE. Czy potwierdzono odbiór?",
            "Brak potwierdzenia odbioru.",
        ),
        (
            "Kasia potwierdziła odbiór. Odpowiedz tylko TAK albo NIE. "
            "Czy brakuje potwierdzenia odbioru?",
            None,
        ),
        ("Lena nie odebrała paczki. Czy Marek odebrał paczkę?", None),
        (
            "Być może prześwit wynosi 14 cm, a nie 40. Powiedz, jaki jest prawidłowy wymiar.",
            None,
        ),
        (
            "wynosi 2.5 m, a nie 25 cm. Powiedz, jaki jest prawidłowy wymiar.",
            "Prawidłowy wymiar to 2.5 m. W opisie błędnie podano 25 cm.",
        ),
        (
            "wynosi 10 m, a nie 10 mm. Powiedz, jaki jest prawidłowy wymiar.",
            "Prawidłowy wymiar to 10 m. W opisie błędnie podano 10 mm.",
        ),
    ],
)
def test_coderabbit_spoken_fact_contrasts(transcript, expected):
    from venom_core.services.chat_policy.voice_facts import spoken_fact_reply

    assert spoken_fact_reply(transcript) == expected


def test_personality_greeting_is_persisted_without_calling_the_model(
    monkeypatch, tmp_path
):
    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "professional")
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_LANGUAGE", "pl")
    select = Mock(return_value=None)
    monkeypatch.setattr(openrouter_runtime, "selection", select)
    generate = AsyncMock(side_effect=AssertionError("unexpected model call"))
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", generate)
    store = SessionStore(store_path=str(tmp_path / "sessions.json"))
    with TestClient(application(store)) as client:
        response = client.post(
            "/api/v1/llm/simple/stream",
            json={"content": " Dzień  dobry! ", "session_id": "greeting"},
        )
    assert response.status_code == 200
    assert "Dzień dobry. W czym mogę pomóc?" in response.text
    assert "personality_greeting" in response.text
    assert "1:professional:pl:off" in response.text
    assert [entry["role"] for entry in store.get_history("greeting")] == [
        "user",
        "assistant",
    ]
    generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_personality_applies_to_direct_voice_and_preserves_a_longer_turn(
    monkeypatch,
):
    from venom_core.services import direct_voice, omni_native_text

    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "friendly")
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_LANGUAGE", "de")
    monkeypatch.setattr(openrouter_runtime, "selection", Mock(return_value=None))
    monkeypatch.setattr(
        omni_native_text, "route_response", AsyncMock(return_value=None)
    )
    generate = AsyncMock(return_value=object())
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", generate)
    reply, history = await direct_voice.complete_direct_turn(
        "Dzień dobry!", [], session_id="voice"
    )
    assert reply == "Hallo! Wie kann ich helfen?"
    assert [entry.content for entry in history] == ["Dzień dobry!", reply]
    generate.assert_not_awaited()

    request = SimpleChatRequest(content="Dzień dobry, sprawdź stan baterii.")
    assert await llm_simple_service.stream_simple_chat(request) is generate.return_value
    generate.assert_awaited_once_with(request, system_context="")
    assert "German" in direct_text.simple_system_prompt(request, "")
    assert "friendly and concise" in direct_text.simple_system_prompt(request, "")


@pytest.mark.parametrize(
    "content,style,language,expected",
    [
        ("Hi!", "off", "auto", None),
        ("Dzień dobry" * 10, "friendly", "auto", None),
        ("„Dzień dobry”", "professional", "pl", None),
        ("  guten Morgen. ", "professional", "auto", "Guten Tag. Wie kann ich helfen?"),
    ],
)
def test_personality_only_replies_to_a_whole_greeting(
    content, style, language, expected
):
    from venom_core.services.agent_personality import AgentPersonality

    profile = AgentPersonality(style, language, "off")
    assert profile.greeting(content) == expected


def test_studio_personality_uses_the_same_rule_for_a_voice_transcript(
    monkeypatch, tmp_path
):
    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "friendly")
    monkeypatch.setattr(openrouter_runtime, "selection", Mock(return_value=None))
    monkeypatch.setattr(
        llm_simple_service,
        "get_active_llm_runtime",
        lambda: SimpleNamespace(
            provider="ollama", runtime_id="ollama-local", config_hash="stable"
        ),
    )
    generate = AsyncMock(side_effect=AssertionError("unexpected model call"))
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", generate)
    store = SessionStore(str(tmp_path / "studio-personality.json"))
    app = application(store)
    app.state.studio_runtime = SimpleNamespace(get_vector_store=AsyncMock())
    request = {
        "content": "Guten Tag!",
        "session_id": "studio-voice",
        "studio_normal": True,
        "polish_voice": True,
        "expected_runtime_id": "ollama-local",
        "expected_config_hash": "stable",
    }
    with TestClient(app) as client:
        response = client.post("/api/v1/llm/simple/stream", json=request)
        assert response.status_code == 200
        assert "Hallo! Wie kann ich helfen?" in response.text
        request["session_id"] = "studio-voice-stale"
        request["expected_config_hash"] = "stale"
        assert client.post("/api/v1/llm/simple/stream", json=request).status_code == 409
    generate.assert_not_awaited()
    assert len(store.get_history("studio-voice")) == 2


def test_personality_has_an_explicit_presence_setting_and_output_language():
    from venom_core.services.agent_personality import AgentPersonality

    profile = AgentPersonality("friendly", "de", "face")
    assert profile.reacts_to_presence()
    assert (
        profile.greeting("Hallo!", output_language="pl") == "Cześć! W czym mogę pomóc?"
    )
    assert not AgentPersonality("off", "auto", "face").reacts_to_presence()
    assert not AgentPersonality("friendly", "auto", "off").reacts_to_presence()


def test_personality_presence_greeting_requires_voice_opt_in():
    from venom_core.services.agent_personality import AgentPersonality

    assert AgentPersonality("off", "auto", "face_and_voice").presence_greeting() is None
    assert AgentPersonality("friendly", "en", "face").presence_greeting() is None
    assert AgentPersonality(
        "professional", "auto", "face_and_voice"
    ).presence_greeting() == ("pl", "Dzień dobry. W czym mogę pomóc?")
    assert AgentPersonality("friendly", "de", "face_and_voice").presence_greeting() == (
        "de",
        "Hallo! Wie kann ich helfen?",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("studio_normal", [False, True])
async def test_personality_greeting_preserves_instructions_from_history(
    monkeypatch, studio_normal
):
    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services import omni_native_text

    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "friendly")
    monkeypatch.setattr(openrouter_runtime, "selection", Mock(return_value=None))
    monkeypatch.setattr(
        omni_native_text, "route_response", AsyncMock(return_value=None)
    )
    generate = AsyncMock(return_value=object())
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", generate)
    request = SimpleChatRequest(
        content="Dzień dobry",
        studio_normal=studio_normal,
        history=[
            HistoryMessage(
                role="user", content="Przetłumacz następną wiadomość na angielski."
            ),
            HistoryMessage(role="assistant", content="Podaj tekst do tłumaczenia."),
        ],
    )

    assert await llm_simple_service.stream_simple_chat(request) is generate.return_value
    generate.assert_awaited_once_with(request, system_context="")


@pytest.mark.parametrize("complete", [False, True])
def test_qualified_prompt_preserves_personality_and_format(monkeypatch, complete):
    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "professional")
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_LANGUAGE", "de")
    monkeypatch.setattr(settings, "SIMPLE_MODE_SYSTEM_PROMPT", "")
    reply = llm_simple_service.QualifiedReply(hint="Podaj dokładnie trzy propozycje.")

    prompt = llm_simple_service._apply_qualified_reply_prompt(
        "", "", reply, reply if complete else None
    )

    assert "respond in German" in prompt
    assert "professional and concise" in prompt
    assert "Uwzględniaj kontekst, poprawki i żądany format." in prompt
    assert reply.hint in prompt
    assert "rozmowę po polsku" not in prompt


@pytest.mark.parametrize("studio_normal", [False, True])
@pytest.mark.parametrize("custom_prompt", [False, True])
def test_local_greeting_preserves_explicit_response_settings(
    monkeypatch, tmp_path, studio_normal, custom_prompt
):
    from venom_core.services import omni_native_text

    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "professional")
    monkeypatch.setattr(
        settings,
        "SIMPLE_MODE_SYSTEM_PROMPT",
        "Answer every question in English." if custom_prompt else "",
    )
    monkeypatch.setattr(openrouter_runtime, "selection", Mock(return_value=None))
    monkeypatch.setattr(
        omni_native_text, "route_response", AsyncMock(return_value=None)
    )

    async def provider(request, *, system_context):
        if not custom_prompt:
            assert request.max_tokens == 1
        return StreamingResponse(
            iter([event("content", {"text": "OK"}), event("done", {})])
        )

    generate = AsyncMock(side_effect=provider)
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", generate)
    store = SessionStore(str(tmp_path / "greeting-user-settings.json"))
    app = application(store)
    app.state.studio_runtime = SimpleNamespace(get_vector_store=AsyncMock())
    request = {
        "content": "Dzień dobry",
        "session_id": "empty-session",
        "studio_normal": studio_normal,
    }
    if not custom_prompt:
        request["max_tokens"] = 1

    with TestClient(app) as client:
        response = client.post("/api/v1/llm/simple/stream", json=request)
    assert response.status_code == 200
    assert "personality_greeting" not in response.text
    generate.assert_awaited_once()


@pytest.mark.asyncio
async def test_personality_greeting_keeps_native_omni_route_for_hash_only_pin(
    monkeypatch,
):
    from venom_core.services import omni_native_text

    settings = llm_simple_service.SETTINGS
    monkeypatch.setattr(settings, "AGENT_PERSONALITY_STYLE", "professional")
    monkeypatch.setattr(openrouter_runtime, "selection", Mock(return_value=None))
    monkeypatch.setattr(omni_native_text, "selected", lambda: True)
    native = AsyncMock(return_value=object())
    monkeypatch.setattr(omni_native_text, "response", native)
    ordinary = Mock(side_effect=AssertionError("unexpected ordinary runtime probe"))
    monkeypatch.setattr(llm_simple_service, "get_active_llm_runtime", ordinary)

    request = SimpleChatRequest(
        content="Dzień dobry", expected_config_hash="native-hash"
    )
    assert await llm_simple_service.stream_simple_chat(request) is native.return_value
    native.assert_awaited_once_with(request, system_context="")
    ordinary.assert_not_called()


@pytest.fixture
def local_operator_preferences(tmp_path, monkeypatch):
    from venom_core.api.routes import system_config
    from venom_core.services import agent_personality, operator_preferences
    from venom_core.services.config_manager import ConfigManager

    manager = ConfigManager()
    manager.env_file = tmp_path / "operator.env"
    manager.env_file.write_text("AI_MODE=LOCAL\n", encoding="utf-8")
    manager.env_history_dir = tmp_path
    monkeypatch.setattr(operator_preferences, "config_manager", manager)
    monkeypatch.setattr(agent_personality, "config_manager", manager)
    monkeypatch.setattr(system_config, "config_manager", manager)
    monkeypatch.setattr(operator_preferences, "_pending", {})
    monkeypatch.setattr(openrouter_runtime, "selection", lambda: None)
    return manager


def test_operator_remembers_in_one_chat_and_applies_to_the_next(
    local_operator_preferences, monkeypatch, tmp_path
):
    from venom_core.api.routes import system_config

    app = application(SessionStore(store_path=str(tmp_path / "operator-sessions.json")))
    app.include_router(system_config.router)
    made_prompts = []

    async def model_reply(request, *, system_context=""):
        made_prompts.append(direct_text.simple_system_prompt(request, system_context))
        return StreamingResponse(
            iter([event("content", {"text": "Testowa odpowiedź"}), event("done", {})]),
            media_type="text/event-stream",
        )

    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", model_reply)
    path = "/api/v1/llm/simple/stream"
    config_path = "/api/v1/config/runtime"
    remember = "Zapamiętaj, że wolę krótkie odpowiedzi w punktach"
    with TestClient(app, client=("127.0.0.1", 50000)) as client:

        def chat(text, session):
            result = client.post(path, json={"content": text, "session_id": session})
            assert result.status_code == 200
            return result.text

        assert "wyłączone" in chat(remember, "session-a")
        set_opt_in = {"updates": {"AGENT_PERSONALITY_LEARN_FROM_CHAT": "yes"}}
        assert client.post(config_path, json=set_opt_in).json()["status"] == "success"
        assert (
            client.get(config_path).json()["config"][
                "AGENT_PERSONALITY_LEARN_FROM_CHAT"
            ]
            == "true"
        )
        assert "Zapisałem preferencję" in chat(remember, "session-a")
        assert "Zapisałem preferencję" in chat(
            "Zapamiętaj, że odpowiadaj po polsku", "session-a"
        )
        assert made_prompts == []
        assert (
            client.get(config_path).json()["config"]["AGENT_PERSONALITY_REPLY_FORMAT"]
            == "bullets"
        )

        chat("Co dziś warto zaplanować?", "session-b")
        first = made_prompts[-1]
        assert "Use a short answer." in first
        assert "Use bullet points." in first
        assert "Reply in Polish." in first
        chat("Tym razem odpowiedz szczegółowo po angielsku", "session-b")
        assert "Use a detailed answer." in made_prompts[-1]
        assert "Reply in English." in made_prompts[-1]
        chat("Co jeszcze warto zaplanować?", "session-b")
        assert "Use a short answer." in made_prompts[-1]

        result = client.post(
            config_path,
            json={
                "updates": {
                    "AGENT_PERSONALITY_REPLY_LENGTH": "default",
                    "AGENT_PERSONALITY_REPLY_FORMAT": "default",
                    "AGENT_PERSONALITY_LANGUAGE": "auto",
                }
            },
        ).json()
        assert result["status"] == "success"
        assert result["restart_required"] == []
        chat("Jaki jest następny krok?", "session-c")
        assert "Operator response defaults" not in made_prompts[-1]

    with TestClient(app, client=("192.0.2.9", 50000)) as client:
        rejected = client.post(
            path, json={"content": remember, "session_id": "session-c"}
        )
        assert "lokalnego czatu" in rejected.text
    assert (
        local_operator_preferences.operator_preferences()[
            "AGENT_PERSONALITY_REPLY_FORMAT"
        ]
        == "default"
    )


def test_operator_proposal_is_bounded_and_invalidated_by_changes(
    local_operator_preferences, monkeypatch
):
    from venom_core.services import operator_preferences as preferences

    clock = [0.0]
    monkeypatch.setattr(preferences, "monotonic", lambda: clock[0])
    manager = local_operator_preferences
    manager.update_config({"AGENT_PERSONALITY_LEARN_FROM_CHAT": "true"})
    propose = "Zwykle wolę szczegółowe odpowiedzi"
    confirm = "Potwierdź zapis preferencji"
    cancel = "Anuluj zapis preferencji"

    def reply(text, session="origin", allowed=True):
        return preferences.preference_reply(text, session, can_remember=allowed)

    assert reply(f"Przykład: „{propose}”") is None
    assert (
        reply("Zapamiętaj, że wolę krótkie odpowiedzi i szczegółowe odpowiedzi") is None
    )
    assert reply(propose, None).startswith("Aby zapisać")
    assert reply(propose).startswith("Czy zapisać")
    assert "nie ma propozycji" in reply(confirm, "different")
    assert "lokalnego czatu" in reply(confirm, allowed=False)
    assert "Anulowałem" in reply(cancel)
    assert "nie ma propozycji" in reply(confirm)

    reply(propose)
    clock[0] += 181
    assert "nie ma propozycji" in reply(confirm)
    reply(propose)
    manager.update_config({"AGENT_PERSONALITY_REPLY_LENGTH": "short"})
    assert "zmieniła się" in reply(confirm)
    reply(propose)
    assert "Zapisałem" in reply(confirm)

    reply(propose)
    manager.update_config({"AGENT_PERSONALITY_LEARN_FROM_CHAT": "false"})
    assert "wyłączone" in reply(confirm)
    assert (
        manager.operator_preferences()["AGENT_PERSONALITY_REPLY_LENGTH"] == "detailed"
    )


@pytest.mark.asyncio
async def test_transcribed_voice_applies_operator_defaults_without_write_authority(
    local_operator_preferences, monkeypatch
):
    manager = local_operator_preferences
    manager.update_config(
        {
            "AGENT_PERSONALITY_LEARN_FROM_CHAT": "true",
            "AGENT_PERSONALITY_REPLY_FORMAT": "checklist",
            "AGENT_PERSONALITY_LANGUAGE": "de",
        }
    )
    model = AsyncMock(return_value=object())
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", model)
    response = await llm_simple_service.stream_operator_voice_chat(
        SimpleChatRequest(content="Jak zamknąć okno?"), voice_input_language="pl"
    )
    assert response is model.return_value
    request = model.await_args.args[0]
    assert request.content == "Jak zamknąć okno?"
    assert "Reply in German." in request._operator_preference_hint
    assert "Use a checklist." in request._operator_preference_hint
    response = await llm_simple_service.stream_operator_voice_chat(
        SimpleChatRequest(content="Tym razem odpowiedz po angielsku"),
        voice_input_language="pl",
    )
    assert "Reply in English." in model.await_args.args[0]._operator_preference_hint
    response = await llm_simple_service.stream_operator_voice_chat(
        SimpleChatRequest(content="Zapamiętaj, że wolę ciągłym tekstem"),
        voice_input_language="pl",
    )
    assert "lokalnego czatu" in await consume(response)
    assert (
        manager.operator_preferences()["AGENT_PERSONALITY_REPLY_FORMAT"] == "checklist"
    )


@pytest.mark.asyncio
async def test_operator_task_memory_uses_supplied_store_and_preserves_static_fallback(
    local_operator_preferences, monkeypatch
):
    from venom_core.memory import task_preferences

    local_operator_preferences.update_config(
        {
            "AGENT_PERSONALITY_REPLY_LENGTH": "short",
            "AGENT_PERSONALITY_LEARN_FROM_CHAT": "true",
        }
    )
    store = object()
    getter = AsyncMock(return_value=store)
    saved = Mock(return_value="preference-1")
    retrieved = Mock(return_value={"format": "checklist", "length": "detailed"})
    monkeypatch.setattr(task_preferences, "save_task_preference", saved)
    monkeypatch.setattr(task_preferences, "retrieve_task_preference", retrieved)
    model = AsyncMock(return_value=object())
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", model)

    async def ask(text):
        return await llm_simple_service.stream_simple_chat(
            SimpleChatRequest(content=text, session_id="operator-rag"),
            operator_can_remember=True,
            operator_vector_store=getter,
        )

    response = await ask("Zapamiętaj, że przy wdrożeniach wolę krótką checklistę")
    assert "Zapisałem" in await consume(response)
    assert saved.call_args.args == (
        "przy wdrożeniach krótką checklistę",
        {"format": "checklist", "length": "short"},
    )
    assert saved.call_args.kwargs["expected"] is None
    assert saved.call_args.kwargs["get_store"]() is store
    await ask("Jak zaplanować wdrożenie Venoma?")
    retrieved.assert_called_once()
    assert retrieved.call_args.args == ("Jak zaplanować wdrożenie Venoma?",)
    assert retrieved.call_args.kwargs["get_store"]() is store
    assert (
        "Use a detailed answer." in model.await_args.args[0]._operator_preference_hint
    )

    retrieved.return_value = {}
    getter.side_effect = RuntimeError("unavailable")
    await ask("Jak zaplanować wdrożenie Venoma?")
    assert "Use a short answer." in model.await_args.args[0]._operator_preference_hint
    response = await ask("Zapamiętaj, że przy wdrożeniach wolę krótką checklistę")
    assert "Nie udało się" in await consume(response)


def test_local_direct_composes_lazy_task_memory(
    local_operator_preferences, monkeypatch, tmp_path
):
    local_operator_preferences.update_config(
        {"AGENT_PERSONALITY_LEARN_FROM_CHAT": "true"}
    )
    store = Mock()
    store.task_preference_metadata.return_value = {}
    getter = Mock(return_value=store)
    monkeypatch.setattr(llm_simple, "get_vector_store", getter)
    model = AsyncMock(return_value=StreamingResponse(iter([event("done", {})])))
    monkeypatch.setattr(llm_simple_service, "_stream_non_openrouter_chat", model)
    app = application(SessionStore(str(tmp_path / "operator-sessions.json")))
    path = "/api/v1/llm/simple/stream"
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        ordinary = client.post(path, json={"content": "Jak zamknąć okno?"})
        assert ordinary.status_code == 200
        getter.assert_not_called()

        proposal = client.post(
            path,
            json={
                "content": "Zwykle przy wdrożeniach wolę krótką checklistę",
                "session_id": "operator",
            },
        )
        assert "Czy zapisać" in proposal.text
        store.put_task_preference.assert_not_called()

        confirmation = client.post(
            path,
            json={"content": "Potwierdź zapis preferencji", "session_id": "operator"},
        )
        assert "Zapisałem" in confirmation.text
        assert getter.call_count == 2
        assert store.put_task_preference.call_args.args[2]["preferences"] == {
            "length": "short",
            "format": "checklist",
        }


def test_task_preference_embedding_does_not_hold_the_profile_lock(
    local_operator_preferences, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from venom_core.memory import task_preferences
    from venom_core.services import operator_preferences

    local_operator_preferences.update_config(
        {"AGENT_PERSONALITY_LEARN_FROM_CHAT": "true"}
    )
    started = Event()
    release = Event()

    def save(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return "pref-1"

    monkeypatch.setattr(task_preferences, "save_task_preference", save)
    with ThreadPoolExecutor(max_workers=2) as pool:
        saving = pool.submit(
            operator_preferences.preference_reply,
            "Zapamiętaj, że przy wdrożeniach wolę krótką checklistę",
            "session",
            can_remember=True,
            get_store=lambda: object(),
        )
        try:
            assert started.wait(5)
            reader = pool.submit(local_operator_preferences.operator_preferences)
            assert (
                reader.result(timeout=2)["AGENT_PERSONALITY_LEARN_FROM_CHAT"] == "true"
            )
        finally:
            release.set()
        assert "Zapisałem" in saving.result(timeout=5)


def test_openrouter_preference_commands_stay_local_and_keep_paid_quote_validation(
    local_operator_preferences, monkeypatch, tmp_path
):
    manager = local_operator_preferences
    manager.update_config({"AGENT_PERSONALITY_LEARN_FROM_CHAT": "true"})
    monkeypatch.setattr(
        openrouter_runtime,
        "selection",
        lambda: {"model": "fixture/paid", "config_hash": "fixture-config"},
    )
    paid = AsyncMock(return_value=StreamingResponse(iter([event("done", {})])))
    monkeypatch.setattr(openrouter_chat, "response", paid)
    monkeypatch.setattr(
        openrouter_chat, "prepare", lambda request: {"content": request.content}
    )
    monkeypatch.setattr(openrouter_chat, "quote_hash", lambda turn: "valid-quote")
    app = application(SessionStore(store_path=str(tmp_path / "operator-sessions.json")))
    path = "/api/v1/llm/simple/stream"
    command = {"content": "Zapamiętaj, że wolę w punktach", "session_id": "session"}
    key = "AGENT_PERSONALITY_REPLY_FORMAT"
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        rejected = client.post(path, json={**command, "expected_quote_hash": "stale"})
        assert rejected.status_code == 409
        assert manager.operator_preferences()[key] == "default"
        response = client.post(
            path,
            json={**command, "expected_quote_hash": "valid-quote"},
            headers={"Accept-Language": "en-US"},
        )
        assert "I saved the preference." in response.text
        assert manager.operator_preferences()[key] == "bullets"
        paid.assert_not_awaited()
        no_quote = client.post(
            path,
            json={"content": "Zapamiętaj, że wolę prozę", "session_id": "session"},
            headers={"Accept-Language": "de"},
        )
        assert no_quote.status_code == 200
        assert paid.await_count == 1
        latest = client.post(
            path,
            json={
                "content": "Zapamiętaj, że wolę ciągłym tekstem",
                "session_id": "session",
            },
            headers={"Accept-Language": "de"},
        )
        assert "Ich habe die Einstellung gespeichert." in latest.text
        assert manager.operator_preferences()[key] == "prose"
        ordinary = client.post(
            path, json={"content": "Jak działa Venom?", "session_id": "session"}
        )
        assert ordinary.status_code == 200
        assert paid.await_count == 2


def test_task_proposal_compares_task_fields_and_ignores_global_edits(
    local_operator_preferences, monkeypatch
):
    from venom_core.memory import task_preferences
    from venom_core.services import operator_preferences

    local_operator_preferences.update_config(
        {"AGENT_PERSONALITY_LEARN_FROM_CHAT": "true"}
    )
    monkeypatch.setattr(
        task_preferences, "read_task_preference", lambda **_: {"format": "prose"}
    )
    saved = Mock(return_value="preference-1")
    monkeypatch.setattr(task_preferences, "save_task_preference", saved)
    request = "Zwykle przy wdrożeniach wolę w punktach"
    confirmation = "Potwierdź zapis preferencji"
    reply = operator_preferences.preference_reply

    get_store = Mock()

    assert "Czy zapisać" in reply(request, "a", can_remember=True, get_store=get_store)
    local_operator_preferences.update_config(
        {"AGENT_PERSONALITY_REPLY_FORMAT": "checklist"}
    )
    assert "Zapisałem" in reply(
        confirmation, "a", can_remember=True, get_store=get_store
    )
    saved.assert_called_once_with(
        "przy wdrożeniach w punktach",
        {"format": "bullets"},
        get_store=get_store,
        expected={"format": "prose"},
    )

    assert "Czy zapisać" in reply(request, "a", can_remember=True, get_store=get_store)
    saved.side_effect = task_preferences.TaskPreferenceConflict()
    assert "zmieniła się" in reply(
        confirmation, "a", can_remember=True, get_store=get_store
    )


@pytest.mark.asyncio
async def test_openrouter_quote_and_execution_include_the_same_operator_preference(
    configured, monkeypatch, tmp_path
):
    from venom_core.api.routes import openrouter
    from venom_core.services import operator_preferences
    from venom_core.services.config_manager import ConfigManager

    manager = ConfigManager()
    manager.env_file = tmp_path / "voice-preferences.env"
    manager.env_file.write_text("AI_MODE=CLOUD\n", encoding="utf-8")
    manager.env_history_dir = tmp_path
    monkeypatch.setattr(operator_preferences, "config_manager", manager)
    manager.update_config({"AGENT_PERSONALITY_REPLY_FORMAT": "bullets"})
    store = Mock()
    store.search_task_preferences.return_value = [
        {
            "metadata": {
                "type": "task_preference",
                "topic": "deployment",
                "preferences": {"length": "short"},
            },
            "score": 0.1,
        }
    ]
    get_store = Mock(return_value=store)
    monkeypatch.setattr(openrouter, "get_vector_store", get_store)
    seen = []

    async def stream(request, turn):
        seen.extend(turn["payload"]["messages"])
        yield event("content", {"text": "ordinary paid response"})

    monkeypatch.setattr(openrouter_chat, "stream", stream)
    request = openrouter_fixtures.request().model_copy(
        update={"content": "Jak zaplanować wdrożenie aplikacji?"}
    )
    quote = await openrouter.quote(request)
    request.expected_quote_hash = quote["quote_hash"]
    response = await llm_simple_service.stream_simple_chat(
        request, operator_can_remember=True, get_operator_vector_store=get_store
    )
    assert "ordinary paid response" in await consume(response)
    assert seen[0]["role"] == "system"
    assert "Use bullet points." in seen[0]["content"]
    assert "Use a short answer." in seen[0]["content"]
    assert get_store.call_count == 2

    manager.update_config({"AGENT_PERSONALITY_REPLY_FORMAT": "checklist"})
    with pytest.raises(HTTPException, match="openrouter_quote_changed"):
        await llm_simple_service.stream_simple_chat(
            request, operator_can_remember=True, get_operator_vector_store=get_store
        )


@pytest.mark.asyncio
async def test_native_omni_keeps_ordinary_routing_after_a_local_preference_save(
    local_operator_preferences, monkeypatch
):
    from venom_core.services import omni_native_text

    manager = local_operator_preferences
    manager.update_config({"AGENT_PERSONALITY_LEARN_FROM_CHAT": "true"})
    native = AsyncMock(return_value=object())
    monkeypatch.setattr(omni_native_text, "route_response", native)

    command = SimpleChatRequest(
        content="Zapamiętaj, że wolę w punktach", session_id="operator"
    )
    response = await llm_simple_service.stream_simple_chat(
        command, operator_can_remember=True
    )
    assert "Zapisałem" in await consume(response)
    assert manager.operator_preferences()["AGENT_PERSONALITY_REPLY_FORMAT"] == "bullets"
    native.assert_not_awaited()

    ordinary = SimpleChatRequest(content="Jak działa Venom?", session_id="operator")
    assert (
        await llm_simple_service.stream_simple_chat(
            ordinary, operator_can_remember=True
        )
        is native.return_value
    )
    native.assert_awaited_once_with(ordinary, system_context="")


@pytest.mark.asyncio
async def test_private_provider_turn_remains_local_on_followup(tmp_path, monkeypatch):
    store = SessionStore(str(tmp_path / "session.json"))
    request = SimpleChatRequest(content="Gdzie jest laptop?", session_id="operator")
    answer = "Prywatny pokój. [Vision](/vision?object=opaque)"

    async def upstream():
        yield event("start", {"response_source": "conversation_provider"})
        yield event("content", {"text": answer})
        yield event("done", {"response_source": "conversation_provider"})

    rendered = await consume(
        persist_direct_response(StreamingResponse(upstream()), request, store)
    )
    assert json.dumps(answer) in rendered
    assert (
        store.get_history("operator")[-1]["response_source"] == "conversation_provider"
    )
    from venom_core.services.private_conversation import public_history

    assert public_history(store.get_history("operator")) == []
    public_id = str(uuid4())
    for role, content in (("user", request.content), ("assistant", "Public answer")):
        store.append_message(
            "operator", {"request_id": public_id, "role": role, "content": content}
        )
    forwarded = AsyncMock(return_value=StreamingResponse(upstream()))
    monkeypatch.setattr(llm_simple, "stream_simple_chat_service", forwarded)
    followup = SimpleChatRequest(
        content="Opowiedz coś innego",
        session_id="operator",
        history=[
            {"role": "user", "content": "Normalne pytanie"},
            {"role": "user", "content": request.content},
            {"role": "assistant", "content": answer},
            {"role": "user", "content": request.content},
            {"role": "assistant", "content": "Public answer"},
        ],
    )
    await llm_simple.stream_simple_chat(followup, session_store=store)
    assert [turn.content for turn in forwarded.call_args.args[0].history] == [
        "Normalne pytanie",
        request.content,
        "Public answer",
    ]

    client = TestClient(application(store))
    history = client.get("/api/v1/memory/session/operator")
    assert history.status_code == 200
    assert answer not in history.text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["start", "done"])
async def test_direct_voice_does_not_reuse_private_provider_turn(monkeypatch, kind):
    from venom_core.api.schemas.llm_simple import HistoryMessage
    from venom_core.services import direct_voice

    prior = [
        HistoryMessage(role="user", content="public question"),
        HistoryMessage(role="assistant", content="public answer"),
    ]

    async def packets():
        metadata = {"response_source": "conversation_provider"}
        yield event("start", metadata if kind == "start" else {})
        yield event("content", {"text": "private answer"})
        yield event("done", metadata if kind == "done" else {})

    monkeypatch.setattr(
        direct_voice,
        "stream_simple_chat",
        AsyncMock(return_value=StreamingResponse(packets())),
    )
    answer, history = await direct_voice.complete_direct_turn(
        "private question", prior, session_id="operator"
    )
    assert answer == "private answer"
    assert history == prior
